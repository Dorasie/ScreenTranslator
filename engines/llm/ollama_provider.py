"""Synchronous Ollama translation provider.

The provider only calls an explicitly configured Ollama HTTP endpoint. It does
not start Ollama, pull models, or store screenshots.
"""

from __future__ import annotations

import math
import time
from typing import Any

import httpx

from engines.base_provider import (
    TranslationConfigError,
    TranslationError,
    TranslationRequest,
    TranslationResponseError,
    TranslationResult,
    TranslationTimeoutError,
    TranslationUnavailableError,
    _build_translation_messages,
    _validate_base_url,
    _validate_injected_client,
    _validate_model_name,
    _validate_timeout,
)

__all__ = ["DEFAULT_OLLAMA_BASE_URL", "OllamaProvider"]

DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_OLLAMA_TIMEOUT = 30.0
DEFAULT_KEEP_ALIVE: str | int | float = "5m"


def _validate_keep_alive(value: object) -> str | int | float:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise TranslationConfigError(
            "keep_alive must be a non-empty string or a non-negative finite number"
        )
    if isinstance(value, str):
        if not value.strip():
            raise TranslationConfigError(
                "keep_alive must be a non-empty string or a non-negative finite number"
            )
        return value.strip()
    try:
        numeric = float(value)
    except (OverflowError, ValueError) as exc:
        raise TranslationConfigError(
            "keep_alive must be a non-empty string or a non-negative finite number"
        ) from exc
    if not math.isfinite(numeric) or numeric < 0:
        raise TranslationConfigError(
            "keep_alive must be a non-empty string or a non-negative finite number"
        )
    return value


def _extract_ollama_content(data: Any) -> str:
    if not isinstance(data, dict):
        raise TranslationResponseError("Ollama returned a malformed response")
    message = data.get("message")
    if not isinstance(message, dict):
        raise TranslationResponseError("Ollama response is missing message content")
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise TranslationResponseError("Ollama response is missing message content")
    return content.strip()


class OllamaProvider:
    """Synchronous Ollama provider using the /api/chat endpoint."""

    provider_id = "ollama"
    uses_glossary = True
    uses_context = True

    @property
    def model_name(self) -> str:
        return self._model

    def __init__(
        self,
        model: str,
        *,
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
        timeout: float = DEFAULT_OLLAMA_TIMEOUT,
        keep_alive: str | int | float = DEFAULT_KEEP_ALIVE,
        client: httpx.Client | None = None,
    ) -> None:
        self._model = _validate_model_name(model)
        normalized_base_url = _validate_base_url(base_url)
        self._endpoint = f"{normalized_base_url}/api/chat"
        self._timeout = _validate_timeout(timeout)
        self._keep_alive = _validate_keep_alive(keep_alive)
        _validate_injected_client(client)
        self._owns_client = client is None
        self._client = httpx.Client() if self._owns_client else client
        self._closed = False

    def translate(
        self,
        request: TranslationRequest,
        *,
        timeout: float | None = None,
    ) -> TranslationResult:
        if not isinstance(request, TranslationRequest):
            raise TypeError("request must be a TranslationRequest")
        if self._closed:
            raise TranslationError("Ollama provider is closed")

        request_timeout = (
            self._timeout if timeout is None else _validate_timeout(timeout)
        )
        payload = {
            "model": self._model,
            "messages": _build_translation_messages(request),
            "stream": False,
            "keep_alive": self._keep_alive,
        }

        started = time.perf_counter()
        try:
            response = self._client.post(
                self._endpoint,
                json=payload,
                timeout=request_timeout,
            )
        except httpx.TimeoutException as exc:
            raise TranslationTimeoutError(
                f"Ollama request timed out after {request_timeout:g} seconds"
            ) from exc
        except httpx.TransportError as exc:
            raise TranslationUnavailableError(
                "Could not connect to the Ollama service"
            ) from exc

        status_code = response.status_code
        if status_code == 429 or 500 <= status_code <= 599:
            raise TranslationUnavailableError(
                f"Ollama service unavailable (HTTP {status_code})"
            )
        if not 200 <= status_code < 300:
            raise TranslationResponseError(
                f"Ollama request failed with HTTP {status_code}"
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise TranslationResponseError("Ollama returned invalid JSON") from exc
        translated_text = _extract_ollama_content(data)
        latency_ms = (time.perf_counter() - started) * 1000.0
        return TranslationResult(
            translated_text=translated_text,
            provider_id=self.provider_id,
            model_name=self._model,
            latency_ms=latency_ms,
            attempted_providers=(self.provider_id,),
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> OllamaProvider:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self.close()
        return False
