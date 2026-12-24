"""Dedicated OPUS-MT CTranslate2 translation provider."""

from engines.mt.opus_mt_provider import (
    DEFAULT_INTRA_THREADS,
    DEFAULT_INTER_THREADS,
    DEFAULT_MODEL_DIR,
    DEFAULT_TIMEOUT,
    OpusMtProvider,
)

__all__ = [
    "DEFAULT_INTRA_THREADS",
    "DEFAULT_INTER_THREADS",
    "DEFAULT_MODEL_DIR",
    "DEFAULT_TIMEOUT",
    "OpusMtProvider",
]
