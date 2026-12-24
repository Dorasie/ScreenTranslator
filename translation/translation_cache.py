"""Lightweight SQLite cache for successful translation results.

Only result metadata and translated text are stored; source text, glossary,
context, API keys, and provider configuration are not persisted. Database
errors are logged and treated as cache misses/no-ops so translation can proceed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import unicodedata

from engines.base_provider import (
    TranslationConfigError,
    TranslationRequest,
    TranslationResult,
)

__all__ = [
    "DEFAULT_MAX_ENTRIES",
    "TranslationCache",
    "build_cache_key",
]

logger = logging.getLogger(__name__)

DEFAULT_MAX_ENTRIES = 1000
_CACHE_KEY_VERSION = 1

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS translation_cache (
    cache_key TEXT PRIMARY KEY,
    translated_text TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    model_name TEXT NOT NULL,
    latency_ms REAL NOT NULL,
    fallback_used INTEGER NOT NULL,
    attempted_providers TEXT NOT NULL
)
"""


def _normalize_source_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def _validate_key_component(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TranslationConfigError(f"{name} must be a non-empty string")
    return value


def build_cache_key(
    request: TranslationRequest,
    *,
    provider_id: str,
    model_name: str,
    include_glossary: bool = True,
    include_context: bool = True,
) -> str:
    """Return a deterministic SHA-256 key for provider-specific caching."""
    if not isinstance(request, TranslationRequest):
        raise TypeError("request must be a TranslationRequest")
    validated_provider_id = _validate_key_component(provider_id, "provider_id")
    validated_model_name = _validate_key_component(model_name, "model_name")
    if not isinstance(include_glossary, bool):
        raise TranslationConfigError("include_glossary must be a boolean")
    if not isinstance(include_context, bool):
        raise TranslationConfigError("include_context must be a boolean")

    payload: dict[str, object] = {
        "version": _CACHE_KEY_VERSION,
        "source_text": _normalize_source_text(request.text),
        "source_lang": request.source_lang,
        "target_lang": request.target_lang,
        "provider_id": validated_provider_id,
        "model_name": validated_model_name,
    }
    if include_glossary:
        payload["glossary"] = [
            {
                "source": entry.source,
                "target": entry.target,
                "note": entry.note,
            }
            for entry in request.glossary
        ]
    if include_context:
        summary = request.context_summary
        payload["context_summary"] = (
            summary.strip() if summary and summary.strip() else None
        )
        payload["recent_turns"] = list(request.recent_turns)

    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class TranslationCache:
    """Thread-safe bounded SQLite cache for successful translations."""

    def __init__(
        self,
        db_path: str | os.PathLike[str] = ":memory:",
        *,
        enabled: bool = True,
        max_entries: int = DEFAULT_MAX_ENTRIES,
    ) -> None:
        if not isinstance(enabled, bool):
            raise TranslationConfigError("enabled must be a boolean")
        if (
            isinstance(max_entries, bool)
            or not isinstance(max_entries, int)
            or max_entries <= 0
        ):
            raise TranslationConfigError(
                "max_entries must be a positive integer"
            )
        if db_path is None or isinstance(db_path, (bytes, bytearray)):
            raise TranslationConfigError("db_path must be a non-empty path")
        try:
            raw_path = os.fspath(db_path)
        except TypeError as exc:
            raise TranslationConfigError(
                "db_path must be a non-empty path"
            ) from exc
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise TranslationConfigError("db_path must be a non-empty path")

        self._db_path = raw_path
        self._enabled = enabled
        self._max_entries = max_entries
        self._lock = threading.RLock()
        self._connection: sqlite3.Connection | None = None
        self._closed = False

        if self._enabled:
            self._open_connection()

    def _open_connection(self) -> None:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                self._db_path,
                timeout=5.0,
                check_same_thread=False,
            )
            connection.execute(_CREATE_TABLE_SQL)
            connection.commit()
        except (sqlite3.Error, OSError) as exc:
            logger.warning(
                "Translation cache is unavailable after database error: %s", exc
            )
            if connection is not None:
                try:
                    connection.close()
                except sqlite3.Error:
                    pass
            self._connection = None
            return
        self._connection = connection

    @property
    def enabled(self) -> bool:
        return self._enabled and not self._closed

    @property
    def max_entries(self) -> int:
        return self._max_entries

    def _active_connection(self) -> sqlite3.Connection | None:
        if not self.enabled:
            return None
        return self._connection

    def get(self, cache_key: str) -> TranslationResult | None:
        if not isinstance(cache_key, str) or not cache_key:
            return None

        with self._lock:
            connection = self._active_connection()
            if connection is None:
                return None
            try:
                row = connection.execute(
                    "SELECT translated_text, provider_id, model_name, "
                    "latency_ms, fallback_used, attempted_providers "
                    "FROM translation_cache WHERE cache_key = ?",
                    (cache_key,),
                ).fetchone()
            except sqlite3.Error as exc:
                logger.warning("Translation cache read failed: %s", exc)
                return None

        if row is None:
            return None

        try:
            (
                translated_text,
                provider_id,
                model_name,
                latency_ms,
                fallback_used,
                attempted_json,
            ) = row
            attempted = json.loads(attempted_json)
            if (
                not isinstance(translated_text, str)
                or not translated_text
                or not isinstance(provider_id, str)
                or not provider_id
                or not isinstance(model_name, str)
                or not model_name
                or isinstance(latency_ms, bool)
                or not isinstance(latency_ms, (int, float))
                or fallback_used not in (0, 1)
                or not isinstance(attempted, list)
                or not all(isinstance(item, str) for item in attempted)
            ):
                raise ValueError("invalid cached translation metadata")
            return TranslationResult(
                translated_text=translated_text,
                provider_id=provider_id,
                model_name=model_name,
                latency_ms=float(latency_ms),
                from_cache=True,
                fallback_used=bool(fallback_used),
                attempted_providers=tuple(attempted),
            )
        except (TypeError, ValueError) as exc:
            logger.warning("Translation cache entry is invalid: %s", exc)
            return None

    def set(self, cache_key: str, result: TranslationResult) -> None:
        if not isinstance(cache_key, str) or not cache_key:
            raise ValueError("cache_key must be a non-empty string")
        if not isinstance(result, TranslationResult):
            raise TypeError("result must be a TranslationResult")

        with self._lock:
            connection = self._active_connection()
            if connection is None:
                return
            try:
                attempted_json = json.dumps(
                    list(result.attempted_providers),
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                with connection:
                    connection.execute(
                        "INSERT INTO translation_cache ("
                        "cache_key, translated_text, provider_id, model_name, "
                        "latency_ms, fallback_used, attempted_providers"
                        ") VALUES (?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(cache_key) DO UPDATE SET "
                        "translated_text = excluded.translated_text, "
                        "provider_id = excluded.provider_id, "
                        "model_name = excluded.model_name, "
                        "latency_ms = excluded.latency_ms, "
                        "fallback_used = excluded.fallback_used, "
                        "attempted_providers = excluded.attempted_providers",
                        (
                            cache_key,
                            result.translated_text,
                            result.provider_id,
                            result.model_name,
                            float(result.latency_ms),
                            int(result.fallback_used),
                            attempted_json,
                        ),
                    )
                    row = connection.execute(
                        "SELECT COUNT(*) FROM translation_cache"
                    ).fetchone()
                    count = int(row[0]) if row is not None else 0
                    if count > self._max_entries:
                        connection.execute(
                            "DELETE FROM translation_cache WHERE cache_key IN ("
                            "SELECT cache_key FROM translation_cache "
                            "ORDER BY rowid ASC LIMIT ?)",
                            (count - self._max_entries,),
                        )
            except (sqlite3.Error, TypeError, ValueError) as exc:
                logger.warning("Translation cache write failed: %s", exc)

    def clear(self) -> None:
        with self._lock:
            connection = self._active_connection()
            if connection is None:
                return
            try:
                with connection:
                    connection.execute("DELETE FROM translation_cache")
            except sqlite3.Error as exc:
                logger.warning("Translation cache clear failed: %s", exc)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            connection = self._connection
            self._connection = None
            if connection is not None:
                try:
                    connection.close()
                except sqlite3.Error as exc:
                    logger.warning("Translation cache close failed: %s", exc)

    def __enter__(self) -> TranslationCache:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self.close()
        return False
