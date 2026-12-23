"""Translation routing and fallback utilities."""

from engines.base_provider import (
    GlossaryEntry,
    TranslationRequest,
    TranslationResult,
)
from translation.router import TranslationRouter

__all__ = [
    "GlossaryEntry",
    "TranslationRequest",
    "TranslationResult",
    "TranslationRouter",
]
