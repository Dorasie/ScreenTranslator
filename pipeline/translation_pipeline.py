"""Synchronous backend pipeline connecting capture frames, OCR, and translation.

The pipeline owns one OCR engine, one SQLite translation cache, and one
translation router. Callers supply frames in memory (for example a PIL image
returned by ``ScreenCapture``); the pipeline does not capture screens and does
not retain image data in its results.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum

from PIL import Image

from engines.base_provider import (
    TranslationError,
    TranslationProvider,
    TranslationRequest,
    TranslationResult,
)
from engines.mt import (
    DEFAULT_INTER_THREADS,
    DEFAULT_INTRA_THREADS,
    DEFAULT_MODEL_DIR,
    DEFAULT_TIMEOUT,
)
from ocr import OcrEngine, OcrError, OcrResult
from ocr.text_processor import (
    DialogueStabilizer,
    preprocess_for_translation,
    segment_dialogue,
    split_sentences,
)
from translation import (
    DEFAULT_MAX_ENTRIES,
    TranslationCache,
    TranslationRouter,
    create_translation_router,
)

__all__ = [
    "DEFAULT_CACHE_DB_PATH",
    "PipelineResult",
    "PipelineStatus",
    "TranslationPipeline",
]

DEFAULT_CACHE_DB_PATH = "translations.sqlite3"
DEFAULT_OCR_MIN_CONFIDENCE = 0.5
DEFAULT_OCR_NUM_THREADS = min(4, os.cpu_count() or 1)


class PipelineStatus(str, Enum):
    """Outcome of one OCR-to-translation processing attempt."""

    COMPLETED = "completed"
    EMPTY_OCR = "empty_ocr"
    OCR_ERROR = "ocr_error"
    TRANSLATION_ERROR = "translation_error"


@dataclass(frozen=True)
class PipelineResult:
    """Immutable pipeline result with stage-specific status and errors."""

    status: PipelineStatus
    ocr_result: OcrResult | None = None
    source_text: str = ""
    translation_result: TranslationResult | None = None
    ocr_error: str | None = None
    translation_error: str | None = None
    ocr_latency_ms: float | None = None
    unchanged: bool = False
    speaker: str | None = None
    sequence_id: int = 0


def _describe_error(error: Exception) -> str:
    message = str(error).strip()
    if message:
        return f"{type(error).__name__}: {message}"
    return type(error).__name__


def _extract_source_text(ocr_result: OcrResult) -> str:
    return " ".join(
        line.text.strip() for line in ocr_result.lines if line.text.strip()
    )


class TranslationPipeline:
    """Synchronous frame -> OCR -> translation service with owned resources."""

    def __init__(
        self,
        *,
        ocr_min_confidence: float = DEFAULT_OCR_MIN_CONFIDENCE,
        ocr_num_threads: int = DEFAULT_OCR_NUM_THREADS,
        model_dir: str | os.PathLike[str] = DEFAULT_MODEL_DIR,
        timeout: float = DEFAULT_TIMEOUT,
        intra_threads: int = DEFAULT_INTRA_THREADS,
        inter_threads: int = DEFAULT_INTER_THREADS,
        additional_providers: Mapping[str, TranslationProvider]
        | Iterable[TranslationProvider] = (),
        primary: str | TranslationProvider = "opus_mt",
        fallbacks: Iterable[str | TranslationProvider] = (),
        allow_fallback: bool = False,
        cache_db_path: str | os.PathLike[str] = DEFAULT_CACHE_DB_PATH,
        cache_enabled: bool = True,
        cache_max_entries: int = DEFAULT_MAX_ENTRIES,
    ) -> None:
        cache = TranslationCache(
            cache_db_path,
            enabled=cache_enabled,
            max_entries=cache_max_entries,
        )
        try:
            ocr_engine = OcrEngine(
                min_confidence=ocr_min_confidence,
                num_threads=ocr_num_threads,
            )
        except Exception:
            cache.close()
            raise

        try:
            router = create_translation_router(
                model_dir=model_dir,
                timeout=timeout,
                intra_threads=intra_threads,
                inter_threads=inter_threads,
                additional_providers=additional_providers,
                primary=primary,
                fallbacks=fallbacks,
                allow_fallback=allow_fallback,
                cache=cache,
            )
        except Exception:
            cache.close()
            raise

        self._lock = threading.RLock()
        self._closed = False
        self._ocr_engine: OcrEngine | None = ocr_engine
        self._cache: TranslationCache | None = cache
        self._router: TranslationRouter | None = router
        self._last_source_text: str | None = None
        self._last_translation_result: TranslationResult | None = None
        self._stabilizer = DialogueStabilizer()
        self._sequence_id = 0

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def process_frame(self, frame: Image.Image) -> PipelineResult:
        """Run OCR on one supplied RGB frame and translate recognized text."""
        with self._lock:
            if self._closed:
                raise RuntimeError("Translation pipeline is closed")
            assert self._ocr_engine is not None
            assert self._router is not None

            ocr_start = time.perf_counter()
            try:
                ocr_result = self._ocr_engine.recognize(frame)
            except OcrError as exc:
                ocr_latency_ms = (time.perf_counter() - ocr_start) * 1000.0
                return PipelineResult(
                    status=PipelineStatus.OCR_ERROR,
                    ocr_error=_describe_error(exc),
                    ocr_latency_ms=ocr_latency_ms,
                )
            ocr_latency_ms = (time.perf_counter() - ocr_start) * 1000.0

            segmented = segment_dialogue(ocr_result)
            source_text = segmented.dialogue_text
            if not source_text:
                return PipelineResult(
                    status=PipelineStatus.EMPTY_OCR,
                    ocr_result=ocr_result,
                    ocr_latency_ms=ocr_latency_ms,
                )

            if (
                self._last_translation_result is not None
                and self._stabilizer.should_skip(source_text)
            ):
                return PipelineResult(
                    status=PipelineStatus.COMPLETED,
                    ocr_result=ocr_result,
                    source_text=self._last_source_text or source_text,
                    translation_result=self._last_translation_result,
                    ocr_latency_ms=ocr_latency_ms,
                    unchanged=True,
                    speaker=segmented.speaker,
                )

            cleaned_text = preprocess_for_translation(source_text)
            sentences = split_sentences(cleaned_text) or [source_text]
            try:
                if len(sentences) == 1:
                    translation_result = self._router.translate(
                        TranslationRequest(
                            text=sentences[0],
                            source_lang="en",
                            target_lang="vi",
                        )
                    )
                else:
                    translated_parts: list[str] = []
                    total_latency = 0.0
                    last_res: TranslationResult | None = None
                    all_cached = True
                    any_fallback = False
                    for sentence in sentences:
                        res = self._router.translate(
                            TranslationRequest(
                                text=sentence,
                                source_lang="en",
                                target_lang="vi",
                            )
                        )
                        translated_parts.append(res.translated_text.strip())
                        total_latency += res.latency_ms
                        all_cached = all_cached and res.from_cache
                        any_fallback = any_fallback or res.fallback_used
                        last_res = res
                    assert last_res is not None
                    translation_result = TranslationResult(
                        translated_text=" ".join(p for p in translated_parts if p),
                        provider_id=last_res.provider_id,
                        model_name=last_res.model_name,
                        latency_ms=total_latency,
                        from_cache=all_cached,
                        fallback_used=any_fallback,
                        attempted_providers=last_res.attempted_providers,
                    )
            except TranslationError as exc:
                return PipelineResult(
                    status=PipelineStatus.TRANSLATION_ERROR,
                    ocr_result=ocr_result,
                    source_text=source_text,
                    translation_error=_describe_error(exc),
                    ocr_latency_ms=ocr_latency_ms,
                )

            self._last_source_text = source_text
            self._last_translation_result = translation_result
            self._stabilizer.commit(source_text)
            self._sequence_id += 1
            return PipelineResult(
                status=PipelineStatus.COMPLETED,
                ocr_result=ocr_result,
                source_text=source_text,
                translation_result=translation_result,
                ocr_latency_ms=ocr_latency_ms,
                speaker=segmented.speaker,
                sequence_id=self._sequence_id,
            )

    def close(self) -> None:
        """Close owned router/providers and cache. Safe to call repeatedly."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            router = self._router
            cache = self._cache
            self._router = None
            self._cache = None
            self._ocr_engine = None
            self._last_source_text = None
            self._last_translation_result = None
            self._stabilizer.reset()
            try:
                if router is not None:
                    router.close()
            finally:
                if cache is not None:
                    cache.close()

    def __enter__(self) -> TranslationPipeline:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self.close()
        return False
