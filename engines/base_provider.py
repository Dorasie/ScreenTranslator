"""Shared translation provider contract and immutable value types."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

__all__ = [
    "GlossaryEntry",
    "TranslationConfigError",
    "TranslationError",
    "TranslationProvider",
    "TranslationRequest",
    "TranslationResponseError",
    "TranslationResult",
    "TranslationTimeoutError",
    "TranslationUnavailableError",
]


class TranslationError(RuntimeError):
    """Base error for translation failures."""


class TranslationConfigError(TranslationError):
    """Raised when a provider or router is configured incorrectly."""


class TranslationTimeoutError(TranslationError):
    """Raised when a translation request times out."""


class TranslationUnavailableError(TranslationError):
    """Raised when a provider cannot be reached or is temporarily unavailable."""


class TranslationResponseError(TranslationError):
    """Raised when a provider returns an HTTP or payload error."""


@dataclass(frozen=True)
class GlossaryEntry:
    """One preferred source-to-target terminology mapping."""

    source: str
    target: str
    note: str | None = None


@dataclass(frozen=True)
class TranslationRequest:
    """Immutable translation input with optional explicit context."""

    text: str
    source_lang: str = "en"
    target_lang: str = "vi"
    glossary: tuple[GlossaryEntry, ...] = ()
    context_summary: str | None = None
    recent_turns: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("TranslationRequest.text must be a non-empty string")


@dataclass(frozen=True)
class TranslationResult:
    """Immutable result returned by a provider or the router."""

    translated_text: str
    provider_id: str
    model_name: str
    latency_ms: float
    from_cache: bool = False
    fallback_used: bool = False
    attempted_providers: tuple[str, ...] = ()


class TranslationProvider(Protocol):
    """Common synchronous contract for all translation providers."""

    provider_id: str
    model_name: str
    uses_glossary: bool
    uses_context: bool

    def translate(
        self,
        request: TranslationRequest,
        *,
        timeout: float | None = None,
    ) -> TranslationResult:
        """Translate one request or raise a TranslationError subclass."""
        ...

    def close(self) -> None:
        """Release resources owned by the provider."""
        ...


def _validate_model_name(model: object) -> str:
    if not isinstance(model, str) or not model.strip():
        raise TranslationConfigError("model must be a non-empty string")
    return model.strip()


def _validate_base_url(base_url: object) -> str:
    if not isinstance(base_url, str) or not base_url:
        raise TranslationConfigError("base_url must be a valid HTTP(S) URL")
    if any(character.isspace() for character in base_url):
        raise TranslationConfigError("base_url must not contain whitespace")
    try:
        parsed = urlsplit(base_url)
        _ = parsed.port
    except ValueError as exc:
        raise TranslationConfigError("base_url must be a valid HTTP(S) URL") from exc
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise TranslationConfigError("base_url must be a valid HTTP(S) URL")
    if parsed.username is not None or parsed.password is not None:
        raise TranslationConfigError("base_url must not include credentials")
    if parsed.query or parsed.fragment:
        raise TranslationConfigError("base_url must not include a query or fragment")
    return base_url.rstrip("/")


def _validate_timeout(value: object, *, name: str = "timeout") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TranslationConfigError(f"{name} must be a positive finite number")
    timeout = float(value)
    if not math.isfinite(timeout) or timeout <= 0:
        raise TranslationConfigError(f"{name} must be a positive finite number")
    return timeout


def _validate_injected_client(client: object) -> None:
    if client is None:
        return
    if not callable(getattr(client, "post", None)) or not callable(
        getattr(client, "close", None)
    ):
        raise TranslationConfigError(
            "client must be an httpx.Client or compatible client"
        )


def _build_translation_messages(
    request: TranslationRequest,
) -> list[dict[str, str]]:
    system_content = (
        f"Translate the text from {request.source_lang} to {request.target_lang}. "
        "Return only the translation, without explanations, notes, or quotes."
    )

    context_lines: list[str] = []
    if request.glossary:
        context_lines.append("Glossary (preferred translations):")
        for entry in request.glossary:
            line = f"- {entry.source} => {entry.target}"
            if entry.note:
                line += f" ({entry.note})"
            context_lines.append(line)
    if request.context_summary and request.context_summary.strip():
        context_lines.append(f"Context summary: {request.context_summary.strip()}")
    if request.recent_turns:
        context_lines.append("Recent turns:")
        context_lines.extend(f"- {turn}" for turn in request.recent_turns)

    user_sections: list[str] = []
    if context_lines:
        user_sections.append("\n".join(context_lines))
    user_sections.append(f"Text to translate:\n{request.text}")

    return [
        {"role": "system", "content": system_content},
        {"role": "user", "content": "\n\n".join(user_sections)},
    ]
