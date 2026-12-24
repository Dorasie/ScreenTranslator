"""Lightweight dialogue segmentation and OCR text stabilization."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from difflib import SequenceMatcher

from .ocr_engine import OcrLine, OcrResult

__all__ = [
    "DialogueStabilizer",
    "SegmentedDialogue",
    "normalize_for_compare",
    "preprocess_for_translation",
    "segment_dialogue",
    "split_sentences",
]

_PUNCT_EDGE_RE = re.compile(r"^[\s.,!?;:\"'`~()\[\]{}\-—…]+|[\s.,!?;:\"'`~()\[\]{}\-—…]+$")
_WS_RE = re.compile(r"\s+")
_SENTENCE_END_CHARS = (".", "!", "?", "…")
_EMPHASIS_ASTERISK_RE = re.compile(r"\*([^*\s](?:[^*]*[^*\s])?)\*")
_EMPHASIS_UNDERSCORE_RE = re.compile(r"(?<!\w)_([^_\s](?:[^_]*[^_\s])?)_(?!\w)")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


@dataclass(frozen=True)
class SegmentedDialogue:
    """Separated speaker label (if detected) and dialogue body text."""

    speaker: str | None
    dialogue_text: str


def _line_top_y(line: OcrLine) -> float:
    return min(point[1] for point in line.box)


def _line_bottom_y(line: OcrLine) -> float:
    return max(point[1] for point in line.box)


def _line_left_x(line: OcrLine) -> float:
    return min(point[0] for point in line.box)


def _line_height(line: OcrLine) -> float:
    return max(1.0, _line_bottom_y(line) - _line_top_y(line))


def _is_likely_speaker_line(first: OcrLine, rest: list[OcrLine]) -> bool:
    text = first.text.strip()
    if not text or not rest:
        return False
    if text.endswith(_SENTENCE_END_CHARS):
        return False
    words = text.split()
    if len(words) > 3 or len(text) > 28:
        return False

    second = rest[0]
    vertical_gap = _line_top_y(second) - _line_bottom_y(first)
    first_height = _line_height(first)

    # Separate only when there is a noticeable spatial gap between header and body.
    return vertical_gap > first_height * 0.35


def segment_dialogue(ocr_result: OcrResult) -> SegmentedDialogue:
    """Group OCR lines in reading order and separate a likely speaker name."""
    valid_lines = [line for line in ocr_result.lines if line.text.strip()]
    if not valid_lines:
        return SegmentedDialogue(speaker=None, dialogue_text="")

    # Sort top-to-bottom, with left-to-right tie-breaking.
    ordered = sorted(
        valid_lines,
        key=lambda line: (round(_line_top_y(line), 1), _line_left_x(line)),
    )
    if len(ordered) == 1:
        return SegmentedDialogue(
            speaker=None,
            dialogue_text=_WS_RE.sub(" ", ordered[0].text.strip()),
        )

    first, rest = ordered[0], ordered[1:]
    if _is_likely_speaker_line(first, rest):
        body = " ".join(line.text.strip() for line in rest)
        return SegmentedDialogue(
            speaker=_WS_RE.sub(" ", first.text.strip()),
            dialogue_text=_WS_RE.sub(" ", body).strip(),
        )

    full = " ".join(line.text.strip() for line in ordered)
    return SegmentedDialogue(speaker=None, dialogue_text=_WS_RE.sub(" ", full).strip())


def normalize_for_compare(text: str) -> str:
    """Normalize text for flicker/duplicate comparison without altering display text."""
    collapsed = _WS_RE.sub(" ", text.strip()).lower()
    return _PUNCT_EDGE_RE.sub("", collapsed)


def preprocess_for_translation(text: str) -> str:
    """Clean formatting markers while preserving linguistic punctuation."""
    cleaned = (
        text.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )
    cleaned = _EMPHASIS_ASTERISK_RE.sub(r"\1", cleaned)
    cleaned = _EMPHASIS_UNDERSCORE_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("\u2014", " - ").replace("\u2013", "-")
    return _WS_RE.sub(" ", cleaned).strip()


def split_sentences(text: str) -> list[str]:
    """Split dialogue into sentences so single-sentence MT models do not truncate."""
    stripped = text.strip()
    if not stripped:
        return []
    parts = [part.strip() for part in _SENTENCE_SPLIT_RE.split(stripped) if part.strip()]
    return parts if parts else [stripped]


class DialogueStabilizer:
    """Bounded-memory stabilizer suppressing OCR flicker and partial overwrites."""

    def __init__(self, *, max_history: int = 5, similarity_threshold: float = 0.92) -> None:
        self._current_text: str | None = None
        self._current_norm: str = ""
        self._recent_norms: deque[str] = deque(maxlen=max(1, max_history))
        self._similarity_threshold = similarity_threshold

    def should_skip(self, candidate: str) -> bool:
        """Return True when candidate is flicker/duplicate/truncated vs current."""
        norm = normalize_for_compare(candidate)
        if not norm:
            return True
        if self._current_norm is None or not self._current_norm:
            return False

        # Exact normalized match (ignores case / trailing punctuation flicker).
        if norm == self._current_norm:
            return True

        # Prevent shorter partial/truncated OCR read from replacing complete text.
        if len(norm) < len(self._current_norm) and self._current_norm.startswith(norm):
            return True

        # Suppress minor 1-2 char OCR noise when length did not grow.
        if len(norm) <= len(self._current_norm):
            ratio = SequenceMatcher(None, norm, self._current_norm).ratio()
            if ratio >= self._similarity_threshold:
                return True

        # Suppress sudden revert to a very recent older line.
        if norm in self._recent_norms and len(norm) < len(self._current_norm):
            return True

        return False

    def commit(self, text: str) -> None:
        """Record a finalized source dialogue string."""
        norm = normalize_for_compare(text)
        if self._current_norm:
            self._recent_norms.append(self._current_norm)
        self._current_text = text
        self._current_norm = norm

    def reset(self) -> None:
        self._current_text = None
        self._current_norm = ""
        self._recent_norms.clear()
