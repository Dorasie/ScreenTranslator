"""Synchronous router that selects a primary translation provider.

Fallback is opt-in and only occurs for timeout or availability errors. Config
and response errors are surfaced immediately, and all configured providers are
closed safely when the router is closed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from engines.base_provider import (
    TranslationConfigError,
    TranslationError,
    TranslationProvider,
    TranslationRequest,
    TranslationResponseError,
    TranslationResult,
    TranslationTimeoutError,
    TranslationUnavailableError,
)

__all__ = ["TranslationRouter"]


def _validate_provider(provider: Any) -> str:
    provider_id = getattr(provider, "provider_id", None)
    if not isinstance(provider_id, str) or not provider_id.strip():
        raise TranslationConfigError(
            "Each provider must define a non-empty string provider_id"
        )
    if not callable(getattr(provider, "translate", None)) or not callable(
        getattr(provider, "close", None)
    ):
        raise TranslationConfigError(
            f"Provider {provider_id!r} must implement translate() and close()"
        )
    return provider_id


def _normalize_providers(
    providers: Mapping[str, TranslationProvider]
    | Iterable[TranslationProvider],
) -> dict[str, TranslationProvider]:
    if isinstance(providers, Mapping):
        if not providers:
            raise TranslationConfigError("providers must not be empty")
        normalized: dict[str, TranslationProvider] = {}
        seen_provider_ids: set[str] = set()
        for key, provider in providers.items():
            if not isinstance(key, str) or not key.strip():
                raise TranslationConfigError(
                    "Configured provider keys must be non-empty strings"
                )
            provider_id = _validate_provider(provider)
            if provider_id in seen_provider_ids:
                raise TranslationConfigError(
                    f"Duplicate provider_id: {provider_id!r}"
                )
            seen_provider_ids.add(provider_id)
            normalized[key] = provider
        return normalized

    if isinstance(providers, (str, bytes, bytearray)) or not isinstance(
        providers, Iterable
    ):
        raise TranslationConfigError(
            "providers must be a mapping or an iterable of providers"
        )
    normalized = {}
    for provider in providers:
        provider_id = _validate_provider(provider)
        if provider_id in normalized:
            raise TranslationConfigError(f"Duplicate provider_id: {provider_id!r}")
        normalized[provider_id] = provider
    if not normalized:
        raise TranslationConfigError("providers must not be empty")
    return normalized


class TranslationRouter:
    """Route translation requests to a primary provider with optional fallback."""

    def __init__(
        self,
        providers: Mapping[str, TranslationProvider]
        | Iterable[TranslationProvider],
        primary: str | TranslationProvider,
        fallbacks: Iterable[str | TranslationProvider] = (),
        allow_fallback: bool = False,
    ) -> None:
        if not isinstance(allow_fallback, bool):
            raise TranslationConfigError("allow_fallback must be a boolean")

        normalized_providers = _normalize_providers(providers)
        providers_by_identity = {
            id(provider): provider for provider in normalized_providers.values()
        }

        def resolve(token: str | TranslationProvider, role: str) -> TranslationProvider:
            if isinstance(token, str):
                if token not in normalized_providers:
                    raise TranslationConfigError(
                        f"Unknown {role} provider id: {token!r}"
                    )
                return normalized_providers[token]
            resolved = providers_by_identity.get(id(token))
            if resolved is not token:
                raise TranslationConfigError(
                    f"{role.capitalize()} provider must be configured in providers"
                )
            return resolved

        if isinstance(fallbacks, (str, bytes, bytearray)):
            raise TranslationConfigError(
                "fallbacks must be an ordered sequence of provider ids or providers"
            )
        try:
            fallback_tokens = tuple(fallbacks)
        except TypeError as exc:
            raise TranslationConfigError(
                "fallbacks must be an ordered sequence of provider ids or providers"
            ) from exc

        primary_provider = resolve(primary, "primary")
        seen_provider_identities = {id(primary_provider)}
        fallback_providers: list[TranslationProvider] = []
        for index, token in enumerate(fallback_tokens):
            fallback_provider = resolve(token, f"fallback {index + 1}")
            if id(fallback_provider) in seen_provider_identities:
                raise TranslationConfigError(
                    "Fallback providers must be unique and distinct from the primary"
                )
            seen_provider_identities.add(id(fallback_provider))
            fallback_providers.append(fallback_provider)

        self._providers = tuple(normalized_providers.values())
        self._primary = primary_provider
        self._fallbacks = tuple(fallback_providers)
        self._allow_fallback = allow_fallback
        self._closed = False

    def translate(
        self,
        request: TranslationRequest,
        *,
        timeout: float | None = None,
    ) -> TranslationResult:
        if self._closed:
            raise TranslationError("Translation router is closed")

        attempted_providers: list[str] = []
        if self._allow_fallback:
            chain = (self._primary,) + self._fallbacks
        else:
            chain = (self._primary,)

        last_error: TranslationError | None = None
        for index, provider in enumerate(chain):
            attempted_providers.append(provider.provider_id)
            try:
                result = provider.translate(request, timeout=timeout)
            except (TranslationTimeoutError, TranslationUnavailableError) as exc:
                last_error = exc
                if not self._allow_fallback:
                    raise
                if index + 1 < len(chain):
                    continue
                break
            except (TranslationConfigError, TranslationResponseError):
                raise

            attempt_ids = tuple(attempted_providers)
            if index == 0:
                if (
                    result.fallback_used
                    or result.attempted_providers != (provider.provider_id,)
                ):
                    return replace(
                        result,
                        fallback_used=False,
                        attempted_providers=(provider.provider_id,),
                    )
                return result
            return replace(
                result,
                fallback_used=True,
                attempted_providers=attempt_ids,
            )

        if last_error is None:
            raise TranslationError("Translation failed without an error")
        attempted_text = ", ".join(attempted_providers)
        raise TranslationError(
            "All translation providers failed. "
            f"Attempted: {attempted_text}. "
            f"Final error ({type(last_error).__name__}): {last_error}"
        ) from last_error

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        first_error: Exception | None = None
        for provider in self._providers:
            try:
                provider.close()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    def __enter__(self) -> TranslationRouter:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self.close()
        return False
