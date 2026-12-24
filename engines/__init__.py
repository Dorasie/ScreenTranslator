"""Shared translation contracts, results, and errors.

This package defines the provider protocol implemented by translation engines.
It does not perform translation, capture screens, or depend on OCR code.
"""

from engines.api import CloudApiProvider
from engines.base_provider import (
    GlossaryEntry,
    TranslationConfigError,
    TranslationError,
    TranslationProvider,
    TranslationRequest,
    TranslationResponseError,
    TranslationResult,
    TranslationTimeoutError,
    TranslationUnavailableError,
)
from engines.llm import OllamaProvider
from engines.mt import OpusMtProvider

__all__ = [
    "CloudApiProvider",
    "GlossaryEntry",
    "OllamaProvider",
    "OpusMtProvider",
    "TranslationConfigError",
    "TranslationError",
    "TranslationProvider",
    "TranslationRequest",
    "TranslationResponseError",
    "TranslationResult",
    "TranslationTimeoutError",
    "TranslationUnavailableError",
]
