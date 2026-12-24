"""Synchronous OpenAI-compatible Cloud API translation provider.

Only OCR text and explicitly configured translation context are sent. API keys
are stored privately, redacted from repr, and never logged or placed in errors.
"""

from __future__ import annotations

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

__all__ = ["DEFAULT_CLOUD_BASE_URL", "CloudApiProvider"]

DEFAULT_CLOUD_BASE_URL = "https://api.openai.com/v1"
DEFAULT_CLOUD_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 2
_MAX_RETRIES = 2
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_RETRY_BASE_DELAY = 0.25
_RETRY_MAX_DELAY = 1.0


def _validate_api_key(api_key: object) -> str:
    if not isinstance(api_key, str) or not api_key.strip():
        raise TranslationConfigError("api_key must be a non-empty string")
    if "\r" in api_key or "\n" in api_key:
        raise TranslationConfigError("api_key must be a single-line string")
    return api_key.strip()


def _extract_cloud_content(response: httpx.Response) -> str:
    try:
        data: Any = response.json()
    except ValueError:
        raise TranslationResponseError("Cloud API returned invalid JSON") from None
    if not isinstance(data, dict):
        raise TranslationResponseError("Cloud API returned a malformed response")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise TranslationResponseError("Cloud API response is missing choices")
    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        raise TranslationResponseError("Cloud API response is malformed")
    message = first_choice.get("message")
    if not isinstance(message, dict):
        raise TranslationResponseError("Cloud API response is missing message content")
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise TranslationResponseError("Cloud API response is missing message content")
    return content.strip()


class CloudApiProvider:
    """Synchronous Cloud API provider with bounded transient retries."""

    provider_id = "cloud_api"
    uses_glossary = True
    uses_context = True

    @property
    def model_name(self) -> str:
        return self._model

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        base_url: str = DEFAULT_CLOUD_BASE_URL,
        timeout: float = DEFAULT_CLOUD_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        client: httpx.Client | None = None,
    ) -> None:
        validated_api_key = _validate_api_key(api_key)
        validated_model = _validate_model_name(model)
        normalized_base_url = _validate_base_url(base_url)
        validated_timeout = _validate_timeout(timeout)
        if isinstance(max_retries, bool) or not isinstance(max_retries, int):
            raise TranslationConfigError(
                "max_retries must be an integer between 0 and 2"
            )
        if not 0 <= max_retries <= _MAX_RETRIES:
            raise TranslationConfigError(
                "max_retries must be an integer between 0 and 2"
            )
        _validate_injected_client(client)

        self._api_key = validated_api_key
        self._model = validated_model
        self._base_url = normalized_base_url
        self._endpoint = f"{normalized_base_url}/chat/completions"
        self._timeout = validated_timeout
        self._max_retries = max_retries
        self._owns_client = client is None
        self._client = httpx.Client() if self._owns_client else client
        self._closed = False

    def _retry_delay(self, attempt: int) -> float:
        return min(_RETRY_BASE_DELAY * (2**attempt), _RETRY_MAX_DELAY)

    def translate(
        self,
        request: TranslationRequest,
        *,
        timeout: float | None = None,
    ) -> TranslationResult:
        if not isinstance(request, TranslationRequest):
            raise TypeError("request must be a TranslationRequest")
        if self._closed:
            raise TranslationError("Cloud API provider is closed")

        request_timeout = (
            self._timeout if timeout is None else _validate_timeout(timeout)
        )
        payload = {
            "model": self._model,
            "messages": _build_translation_messages(request),
        }
        headers = {"Authorization": f"Bearer {self._api_key}"}

        started = time.perf_counter()
        response: httpx.Response | None = None
        failure: TranslationError | None = None

        for attempt in range(self._max_retries + 1):
            try:
                response = self._client.post(
                    self._endpoint,
                    json=payload,
                    headers=headers,
                    timeout=request_timeout,
                )
            except httpx.TimeoutException:
                if attempt < self._max_retries:
                    time.sleep(self._retry_delay(attempt))
                    continue
                failure = TranslationTimeoutError(
                    f"Cloud API request timed out after {attempt + 1} attempt(s)"
                )
                break
            except httpx.NetworkError:
                if attempt < self._max_retries:
                    time.sleep(self._retry_delay(attempt))
                    continue
                failure = TranslationUnavailableError(
                    f"Cloud API connection failed after {attempt + 1} attempt(s)"
                )
                break
            except httpx.TransportError:
                failure = TranslationUnavailableError(
                    "Cloud API connection failed"
                )
                break

            if response.status_code in _RETRYABLE_STATUS_CODES:
                if attempt < self._max_retries:
                    time.sleep(self._retry_delay(attempt))
                    continue
                failure = TranslationUnavailableError(
                    f"Cloud API request failed with HTTP {response.status_code} "
                    f"after {attempt + 1} attempt(s)"
                )
                break
            if not 200 <= response.status_code < 300:
                raise TranslationResponseError(
                    f"Cloud API request failed with HTTP {response.status_code}"
                )
            break

        if failure is not None:
            raise failure
        if response is None:
            raise TranslationError("Cloud API request failed without a response")

        translated_text = _extract_cloud_content(response)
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

    def __enter__(self) -> CloudApiProvider:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self.close()
        return False

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}("
            f"base_url={self._base_url!r}, "
            f"model={self._model!r}, "
            f"api_key='[REDACTED]', "
            f"timeout={self._timeout!r}, "
            f"max_retries={self._max_retries!r})"
        )
