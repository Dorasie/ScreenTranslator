"""Backend initialization for configured translation providers.

The project has no application settings layer yet, so callers pass provider
configuration directly. This module builds one OPUS-MT provider, optionally
combines it with already configured providers, and connects everything to the
existing TranslationRouter.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping

from engines.base_provider import TranslationConfigError, TranslationProvider
from engines.mt import (
    DEFAULT_INTRA_THREADS,
    DEFAULT_INTER_THREADS,
    DEFAULT_MODEL_DIR,
    DEFAULT_TIMEOUT,
    OpusMtProvider,
)
from translation.router import TranslationRouter
from translation.translation_cache import TranslationCache

__all__ = ["create_translation_router"]

_AdditionalProviders = (
    Mapping[str, TranslationProvider] | Iterable[TranslationProvider]
)


def _prepare_additional_providers(
    additional_providers: _AdditionalProviders,
) -> dict[str, TranslationProvider] | tuple[TranslationProvider, ...]:
    if isinstance(additional_providers, Mapping):
        normalized = dict(additional_providers)
        if "opus_mt" in normalized:
            raise TranslationConfigError(
                "additional_providers must not use the reserved 'opus_mt' key"
            )
        return normalized
    if isinstance(additional_providers, (str, bytes, bytearray)) or not isinstance(
        additional_providers, Iterable
    ):
        raise TranslationConfigError(
            "additional_providers must be a mapping or an iterable of providers"
        )
    return tuple(additional_providers)


def create_translation_router(
    *,
    model_dir: str | os.PathLike[str] = DEFAULT_MODEL_DIR,
    timeout: float = DEFAULT_TIMEOUT,
    intra_threads: int = DEFAULT_INTRA_THREADS,
    inter_threads: int = DEFAULT_INTER_THREADS,
    additional_providers: _AdditionalProviders = (),
    primary: str | TranslationProvider = "opus_mt",
    fallbacks: Iterable[str | TranslationProvider] = (),
    allow_fallback: bool = False,
    cache: TranslationCache | None = None,
) -> TranslationRouter:
    """Create one OPUS-MT provider and connect it to the translation router.

    ``additional_providers`` may contain already configured providers such as
    Ollama or Cloud API; they are passed to the router unchanged. ``cache`` is
    optional; on success the returned router owns and closes all providers and
    the cache.
    """
    prepared_additional = _prepare_additional_providers(additional_providers)

    try:
        opus_mt = OpusMtProvider(
            model_dir,
            timeout=timeout,
            intra_threads=intra_threads,
            inter_threads=inter_threads,
        )
    except TranslationConfigError as exc:
        raise TranslationConfigError(
            f"Failed to initialize OPUS-MT provider: {exc}"
        ) from exc

    try:
        if isinstance(prepared_additional, dict):
            providers: (
                Mapping[str, TranslationProvider]
                | Iterable[TranslationProvider]
            ) = {**prepared_additional, "opus_mt": opus_mt}
        else:
            providers = (opus_mt, *prepared_additional)
        return TranslationRouter(
            providers,
            primary=primary,
            fallbacks=fallbacks,
            allow_fallback=allow_fallback,
            cache=cache,
        )
    except Exception:
        opus_mt.close()
        raise
