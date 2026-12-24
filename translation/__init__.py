"""Translation routing and fallback utilities."""

from engines.base_provider import (
    GlossaryEntry,
    TranslationRequest,
    TranslationResult,
)
from translation.provider_setup import create_translation_router
from translation.router import TranslationRouter
from translation.translation_cache import (
    DEFAULT_MAX_ENTRIES,
    TranslationCache,
    build_cache_key,
)

__all__ = [
    "DEFAULT_MAX_ENTRIES",
    "GlossaryEntry",
    "TranslationCache",
    "TranslationRequest",
    "TranslationResult",
    "TranslationRouter",
    "build_cache_key",
    "create_translation_router",
]
