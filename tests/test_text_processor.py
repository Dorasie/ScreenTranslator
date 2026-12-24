"""Focused tests for dialogue segmentation and stabilization."""

from __future__ import annotations

import unittest

from ocr import OcrLine, OcrResult
from ocr.text_processor import (
    DialogueStabilizer,
    preprocess_for_translation,
    segment_dialogue,
    split_sentences,
)


def _line(text: str, y1: float, y2: float, x1: float = 10.0, x2: float = 200.0) -> OcrLine:
    return OcrLine(
        text=text,
        confidence=0.95,
        box=((x1, y1), (x2, y1), (x2, y2), (x1, y2)),
    )


class TextProcessorTests(unittest.TestCase):
    def test_separates_speaker_name_from_dialogue_body(self):
        result = OcrResult(
            lines=(
                _line("Alice", 10, 30, 10, 80),
                _line("Good morning, how are you today?", 50, 75, 10, 420),
            ),
            image_size=(640, 200),
        )
        seg = segment_dialogue(result)
        self.assertEqual(seg.speaker, "Alice")
        self.assertEqual(seg.dialogue_text, "Good morning, how are you today?")

    def test_single_line_has_no_speaker(self):
        result = OcrResult(
            lines=(_line("Wait a second!", 50, 75),),
            image_size=(640, 200),
        )
        seg = segment_dialogue(result)
        self.assertIsNone(seg.speaker)
        self.assertEqual(seg.dialogue_text, "Wait a second!")

    def test_stabilizer_suppresses_flicker_and_partial_prefix(self):
        stab = DialogueStabilizer()
        self.assertFalse(stab.should_skip("Good morning, how are you?"))
        stab.commit("Good morning, how are you?")

        # Punctuation flicker
        self.assertTrue(stab.should_skip("Good morning, how are you"))
        # Partial truncated OCR read
        self.assertTrue(stab.should_skip("Good morning"))
        # Minor 1-char OCR glitch
        self.assertTrue(stab.should_skip("Good m0rning, how are you?"))

    def test_stabilizer_allows_new_dialogue_sharing_words(self):
        stab = DialogueStabilizer()
        stab.commit("Good morning, how are you today?")
        self.assertFalse(stab.should_skip("Good morning, we have a mission!"))

    def test_stabilizer_allows_typewriter_growth(self):
        stab = DialogueStabilizer()
        stab.commit("Hello")
        self.assertFalse(stab.should_skip("Hello, welcome back!"))

    def test_preprocess_removes_emphasis_markers_and_preserves_punctuation(self):
        raw = "Alright then, what *is* your type? Don't sell yourself short\u2014 I'll help."
        cleaned = preprocess_for_translation(raw)
        self.assertEqual(
            cleaned,
            "Alright then, what is your type? Don't sell yourself short - I'll help.",
        )

    def test_multiline_dialogue_without_speaker_gap_stays_together(self):
        result = OcrResult(
            lines=(
                _line("Well", 10, 30, 10, 60),
                _line("I think we should go now.", 34, 54, 10, 320),
            ),
            image_size=(640, 200),
        )
        seg = segment_dialogue(result)
        self.assertIsNone(seg.speaker)
        self.assertEqual(seg.dialogue_text, "Well I think we should go now.")

    def test_preprocess_normalizes_smart_quotes_and_dashes(self):
        raw = "Don\u2019t go\u2014it\u2019s a well-known trap from 10\u201320!"
        cleaned = preprocess_for_translation(raw)
        self.assertEqual(
            cleaned,
            "Don't go - it's a well-known trap from 10-20!",
        )

    def test_split_sentences_preserves_all_sentences(self):
        cleaned = "Alright then, what is your type? Don't sell yourself short - I'll help."
        parts = split_sentences(cleaned)
        self.assertEqual(
            parts,
            [
                "Alright then, what is your type?",
                "Don't sell yourself short - I'll help.",
            ],
        )


if __name__ == "__main__":
    unittest.main()
