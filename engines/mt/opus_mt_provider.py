"""Dedicated English-to-Vietnamese OPUS-MT provider using CTranslate2.

The provider loads a locally converted CPU INT8 model and SentencePiece
tokenizers. It does not download, convert, or modify models, and it does not
use the network.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import ctranslate2
import sentencepiece as spm

from engines.base_provider import (
    TranslationConfigError,
    TranslationError,
    TranslationRequest,
    TranslationResponseError,
    TranslationResult,
    TranslationTimeoutError,
    TranslationUnavailableError,
    _validate_timeout,
)

__all__ = [
    "DEFAULT_INTRA_THREADS",
    "DEFAULT_INTER_THREADS",
    "DEFAULT_MODEL_DIR",
    "DEFAULT_TIMEOUT",
    "OpusMtProvider",
]

_REQUIRED_MODEL_FILES = (
    "model.bin",
    "config.json",
    "shared_vocabulary.json",
    "source.spm",
    "target.spm",
)
_SOURCE_PREFIX = ">>vie<<"
_EOS_TOKEN = "</s>"
DEFAULT_INTRA_THREADS = 4
DEFAULT_INTER_THREADS = 1

DEFAULT_TIMEOUT = 30.0
DEFAULT_MODEL_DIR = (
    Path(__file__).resolve().parents[2]
    / "models"
    / "opus-mt-en-vi-ct2-int8"
)


def _validate_model_dir(model_dir: object) -> Path:
    if model_dir is None or isinstance(model_dir, (bytes, bytearray)):
        raise TranslationConfigError("model_dir must be a non-empty path")
    try:
        raw_path = os.fspath(model_dir)  # type: ignore[arg-type]
    except TypeError as exc:
        raise TranslationConfigError("model_dir must be a non-empty path") from exc
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise TranslationConfigError("model_dir must be a non-empty path")

    path = Path(raw_path).expanduser()
    if not path.exists():
        raise TranslationConfigError(
            f"OPUS-MT model directory does not exist: {path}"
        )
    if not path.is_dir():
        raise TranslationConfigError(
            f"OPUS-MT model path is not a directory: {path}"
        )

    for filename in _REQUIRED_MODEL_FILES:
        required_path = path / filename
        if not required_path.is_file():
            raise TranslationConfigError(
                f"Missing required OPUS-MT model file: {required_path}"
            )
    return path


def _validate_thread_count(value: object, *, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise TranslationConfigError(f"{name} must be a positive integer")
    return value


class OpusMtProvider:
    """Synchronous CPU INT8 OPUS-MT English-to-Vietnamese provider."""

    provider_id = "opus_mt"
    uses_glossary = False
    uses_context = False

    @property
    def model_name(self) -> str:
        return self._model_name

    def __init__(
        self,
        model_dir: str | os.PathLike[str] = DEFAULT_MODEL_DIR,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        intra_threads: int = DEFAULT_INTRA_THREADS,
        inter_threads: int = DEFAULT_INTER_THREADS,
    ) -> None:
        validated_path = _validate_model_dir(model_dir)
        validated_timeout = _validate_timeout(timeout)
        validated_intra_threads = _validate_thread_count(
            intra_threads, name="intra_threads"
        )
        validated_inter_threads = _validate_thread_count(
            inter_threads, name="inter_threads"
        )

        try:
            source_sp = spm.SentencePieceProcessor(
                model_file=str(validated_path / "source.spm")
            )
            target_sp = spm.SentencePieceProcessor(
                model_file=str(validated_path / "target.spm")
            )
        except Exception as exc:
            raise TranslationConfigError(
                "Failed to load OPUS-MT SentencePiece tokenizers"
            ) from exc

        try:
            translator = ctranslate2.Translator(
                str(validated_path),
                device="cpu",
                compute_type="int8",
                intra_threads=validated_intra_threads,
                inter_threads=validated_inter_threads,
            )
        except Exception as exc:
            raise TranslationConfigError(
                "Failed to load OPUS-MT CTranslate2 model"
            ) from exc

        self._model_dir = validated_path
        self._model_name = validated_path.name
        self._timeout = validated_timeout
        self._source_sp = source_sp
        self._target_sp = target_sp
        self._translator = translator
        self._lock = threading.Lock()
        self._closed = False

    @staticmethod
    def _extract_hypothesis(results: Any) -> list[str]:
        try:
            first_result = results[0]
            hypothesis = first_result.hypotheses[0]
        except (AttributeError, IndexError, KeyError, TypeError) as exc:
            raise TranslationResponseError(
                "OPUS-MT returned no translation hypothesis"
            ) from exc
        if (
            not isinstance(hypothesis, (list, tuple))
            or not hypothesis
            or not all(isinstance(token, str) for token in hypothesis)
        ):
            raise TranslationResponseError(
                "OPUS-MT returned an invalid translation hypothesis"
            )
        return list(hypothesis)

    def translate(
        self,
        request: TranslationRequest,
        *,
        timeout: float | None = None,
    ) -> TranslationResult:
        if not isinstance(request, TranslationRequest):
            raise TypeError("request must be a TranslationRequest")

        started = time.perf_counter()
        with self._lock:
            if self._closed:
                raise TranslationError("OPUS-MT provider is closed")
            request_timeout = (
                self._timeout if timeout is None else _validate_timeout(timeout)
            )
            if request.source_lang != "en" or request.target_lang != "vi":
                raise TranslationConfigError(
                    "OpusMtProvider only supports English (en) to "
                    "Vietnamese (vi)"
                )
            if time.perf_counter() - started >= request_timeout:
                raise TranslationTimeoutError(
                    f"OPUS-MT translation timed out after "
                    f"{request_timeout:g} seconds"
                )

            translator = self._translator
            source_sp = self._source_sp
            target_sp = self._target_sp
            if translator is None or source_sp is None or target_sp is None:
                raise TranslationError("OPUS-MT provider is not initialized")

            try:
                source_tokens = [
                    _SOURCE_PREFIX,
                    *source_sp.encode(request.text, out_type=str),
                    _EOS_TOKEN,
                ]
            except Exception as exc:
                raise TranslationUnavailableError(
                    "Failed to tokenize OPUS-MT source text"
                ) from exc

            try:
                results = translator.translate_batch([source_tokens])
            except Exception as exc:
                if time.perf_counter() - started >= request_timeout:
                    raise TranslationTimeoutError(
                        f"OPUS-MT translation timed out after "
                        f"{request_timeout:g} seconds"
                    ) from exc
                raise TranslationUnavailableError(
                    "OPUS-MT translation failed"
                ) from exc

            if time.perf_counter() - started >= request_timeout:
                raise TranslationTimeoutError(
                    f"OPUS-MT translation timed out after "
                    f"{request_timeout:g} seconds"
                )

            target_tokens = self._extract_hypothesis(results)
            try:
                decoded_text = target_sp.decode(target_tokens)
            except Exception as exc:
                raise TranslationResponseError(
                    "Failed to decode OPUS-MT output"
                ) from exc
            if not isinstance(decoded_text, str):
                raise TranslationResponseError(
                    "OPUS-MT returned a non-string translation"
                )
            translated_text = decoded_text.strip()
            if not translated_text:
                raise TranslationResponseError(
                    "OPUS-MT returned an empty translation"
                )

            elapsed = time.perf_counter() - started
            if elapsed >= request_timeout:
                raise TranslationTimeoutError(
                    f"OPUS-MT translation timed out after "
                    f"{request_timeout:g} seconds"
                )
            return TranslationResult(
                translated_text=translated_text,
                provider_id=self.provider_id,
                model_name=self._model_name,
                latency_ms=elapsed * 1000.0,
                attempted_providers=(self.provider_id,),
            )

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._translator = None
            self._source_sp = None
            self._target_sp = None

    def __enter__(self) -> OpusMtProvider:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self.close()
        return False
