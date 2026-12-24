"""Deterministic unit tests for the local OPUS-MT CTranslate2 provider.

CTranslate2 and SentencePiece are mocked; no model artifacts are loaded and
no network access is used.
"""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from engines import (
    OpusMtProvider,
    TranslationConfigError,
    TranslationError,
    TranslationRequest,
    TranslationResponseError,
    TranslationTimeoutError,
    TranslationUnavailableError,
)
from engines.mt import opus_mt_provider as mt_module

_REQUIRED_FILES = (
    "model.bin",
    "config.json",
    "shared_vocabulary.json",
    "source.spm",
    "target.spm",
)


class OpusMtProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.model_dir = Path(self._tempdir.name) / "opus-mt-en-vi-ct2-int8"
        self.model_dir.mkdir()
        for filename in _REQUIRED_FILES:
            (self.model_dir / filename).write_bytes(b"test")

    def make_provider(
        self,
        *,
        timeout: float = 5.0,
        intra_threads: int = 4,
        inter_threads: int = 1,
    ) -> tuple[OpusMtProvider, MagicMock, MagicMock, MagicMock, MagicMock, MagicMock]:
        source_sp = MagicMock(name="source_sp")
        target_sp = MagicMock(name="target_sp")
        translator = MagicMock(name="translator")
        source_sp.encode.return_value = ["▁Hello", "?"]
        target_sp.decode.return_value = "  Xin chào  "
        translator.translate_batch.return_value = [
            SimpleNamespace(hypotheses=[["▁Xin", "▁chào"]])
        ]
        with (
            patch.object(
                mt_module.spm,
                "SentencePieceProcessor",
                side_effect=[source_sp, target_sp],
            ) as sp_cls,
            patch.object(
                mt_module.ctranslate2,
                "Translator",
                return_value=translator,
            ) as translator_cls,
        ):
            provider = mt_module.OpusMtProvider(
                self.model_dir,
                timeout=timeout,
                intra_threads=intra_threads,
                inter_threads=inter_threads,
            )
        return provider, source_sp, target_sp, translator, sp_cls, translator_cls

    def test_translates_with_required_prefix_and_eos_and_decodes_target(self):
        provider, source_sp, target_sp, translator, sp_cls, translator_cls = (
            self.make_provider()
        )

        result = provider.translate(TranslationRequest("Hello?"))

        source_sp.encode.assert_called_once_with("Hello?", out_type=str)
        translator.translate_batch.assert_called_once_with(
            [[">>vie<<", "▁Hello", "?", "</s>"]]
        )
        target_sp.decode.assert_called_once_with(["▁Xin", "▁chào"])
        self.assertEqual(
            sp_cls.call_args_list,
            [
                call(model_file=str(self.model_dir / "source.spm")),
                call(model_file=str(self.model_dir / "target.spm")),
            ],
        )
        translator_cls.assert_called_once_with(
            str(self.model_dir),
            device="cpu",
            compute_type="int8",
            intra_threads=4,
            inter_threads=1,
        )
        self.assertEqual(result.translated_text, "Xin chào")
        self.assertEqual(result.provider_id, "opus_mt")
        self.assertEqual(result.model_name, self.model_dir.name)
        self.assertIsInstance(result.latency_ms, float)
        self.assertGreaterEqual(result.latency_ms, 0.0)
        self.assertFalse(result.from_cache)
        self.assertFalse(result.fallback_used)
        self.assertEqual(result.attempted_providers, ("opus_mt",))

    def test_configured_cpu_thread_counts_are_passed_to_ctranslate2(self):
        _, _, _, _, _, translator_cls = self.make_provider(
            intra_threads=2,
            inter_threads=3,
        )

        translator_cls.assert_called_once_with(
            str(self.model_dir),
            device="cpu",
            compute_type="int8",
            intra_threads=2,
            inter_threads=3,
        )

    def test_invalid_cpu_thread_counts_are_rejected_before_loading(self):
        with (
            patch.object(mt_module.spm, "SentencePieceProcessor") as sp_cls,
            patch.object(mt_module.ctranslate2, "Translator") as translator_cls,
        ):
            for name in ("intra_threads", "inter_threads"):
                for value in (0, -1, True, 1.5, "4", None):
                    kwargs = {
                        "intra_threads": 4,
                        "inter_threads": 1,
                        name: value,
                    }
                    with self.subTest(name=name, value=value):
                        with self.assertRaises(TranslationConfigError):
                            mt_module.OpusMtProvider(self.model_dir, **kwargs)

        sp_cls.assert_not_called()
        translator_cls.assert_not_called()

    def test_empty_and_invalid_requests_are_rejected_without_inference(self):
        provider, source_sp, _, translator, _, _ = self.make_provider()

        for text in ("", "   "):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    TranslationRequest(text)

        for invalid_request in (None, "Hello", 123, object()):
            with self.subTest(invalid_request=invalid_request):
                with self.assertRaises(TypeError):
                    provider.translate(invalid_request)  # type: ignore[arg-type]

        invalid_pairs = (
            TranslationRequest("Hello", source_lang="fr", target_lang="vi"),
            TranslationRequest("Hello", source_lang="en", target_lang="fr"),
        )
        for request in invalid_pairs:
            with self.subTest(pair=(request.source_lang, request.target_lang)):
                with self.assertRaises(TranslationConfigError):
                    provider.translate(request)

        for invalid_timeout in (0, -1, True, "2", float("nan"), float("inf")):
            with self.subTest(timeout=invalid_timeout):
                with self.assertRaises(TranslationConfigError):
                    provider.translate(
                        TranslationRequest("Hello"),
                        timeout=invalid_timeout,  # type: ignore[arg-type]
                    )

        source_sp.encode.assert_not_called()
        translator.translate_batch.assert_not_called()

    def test_missing_or_invalid_model_directory_raises_config_error(self):
        missing_dir = self.model_dir / "missing"
        not_a_directory = self.model_dir / "model.bin"
        with (
            patch.object(
                mt_module.spm, "SentencePieceProcessor"
            ) as sp_cls,
            patch.object(mt_module.ctranslate2, "Translator") as translator_cls,
        ):
            for invalid in (
                None,
                "",
                "   ",
                b"path",
                123,
                missing_dir,
                not_a_directory,
            ):
                with self.subTest(path=invalid):
                    with self.assertRaises(TranslationConfigError):
                        mt_module.OpusMtProvider(invalid)  # type: ignore[arg-type]

            for filename in _REQUIRED_FILES:
                missing_file = self.model_dir / filename
                contents = missing_file.read_bytes()
                missing_file.unlink()
                try:
                    with self.subTest(missing_file=filename):
                        with self.assertRaises(
                            TranslationConfigError
                        ) as caught:
                            mt_module.OpusMtProvider(self.model_dir)
                        self.assertIn(filename, str(caught.exception))
                finally:
                    missing_file.write_bytes(contents)

        sp_cls.assert_not_called()
        translator_cls.assert_not_called()

    def test_model_and_tokenizer_loader_failures_raise_config_error(self):
        with (
            patch.object(
                mt_module.spm,
                "SentencePieceProcessor",
                side_effect=RuntimeError("bad tokenizer"),
            ),
            patch.object(mt_module.ctranslate2, "Translator") as translator_cls,
        ):
            with self.assertRaises(TranslationConfigError) as caught:
                mt_module.OpusMtProvider(self.model_dir)
            self.assertIsInstance(caught.exception.__cause__, RuntimeError)
            translator_cls.assert_not_called()

        with (
            patch.object(
                mt_module.spm,
                "SentencePieceProcessor",
                side_effect=[MagicMock(), MagicMock()],
            ),
            patch.object(
                mt_module.ctranslate2,
                "Translator",
                side_effect=RuntimeError("bad model"),
            ),
        ):
            with self.assertRaises(TranslationConfigError) as caught:
                mt_module.OpusMtProvider(self.model_dir)
            self.assertIsInstance(caught.exception.__cause__, RuntimeError)

    def test_timeout_is_enforced_and_per_call_timeout_is_validated(self):
        provider, _, target_sp, translator, _, _ = self.make_provider(
            timeout=0.5
        )

        with patch.object(
            mt_module.time,
            "perf_counter",
            side_effect=[0.0, 0.0, 0.5],
        ):
            with self.assertRaises(TranslationTimeoutError):
                provider.translate(TranslationRequest("Hello?"))
        translator.translate_batch.assert_called_once()
        target_sp.decode.assert_not_called()

        translator.reset_mock()
        with patch.object(
            mt_module.time,
            "perf_counter",
            side_effect=[0.0, 0.0, 0.25, 0.45],
        ):
            result = provider.translate(
                TranslationRequest("Hello?"), timeout=0.5
            )
        self.assertEqual(result.translated_text, "Xin chào")
        self.assertEqual(result.latency_ms, 450.0)

    def test_malformed_or_empty_model_outputs_raise_response_errors(self):
        provider, _, target_sp, translator, _, _ = self.make_provider()
        request = TranslationRequest("Hello?")

        malformed_results = (
            None,
            [],
            [SimpleNamespace()],
            [SimpleNamespace(hypotheses=[])],
            [SimpleNamespace(hypotheses=[[]])],
            [SimpleNamespace(hypotheses=[["token", 123]])],
            [SimpleNamespace(hypotheses=[None])],
        )
        for malformed in malformed_results:
            with self.subTest(result=malformed):
                translator.translate_batch.return_value = malformed
                with self.assertRaises(TranslationResponseError):
                    provider.translate(request)

        for decoded in ("", "   ", None, 42):
            with self.subTest(decoded=decoded):
                translator.translate_batch.return_value = [
                    SimpleNamespace(hypotheses=[["▁Xin"]])
                ]
                target_sp.decode.return_value = decoded
                with self.assertRaises(TranslationResponseError):
                    provider.translate(request)

        translator.translate_batch.return_value = [
            SimpleNamespace(hypotheses=[["▁Xin"]])
        ]
        target_sp.decode.side_effect = RuntimeError("decode failed")
        with self.assertRaises(TranslationResponseError):
            provider.translate(request)

    def test_backend_failures_map_to_translation_errors(self):
        provider, source_sp, _, translator, _, _ = self.make_provider()

        translator.translate_batch.side_effect = RuntimeError("model failed")
        with self.assertRaises(TranslationUnavailableError) as caught:
            provider.translate(TranslationRequest("Hello?"))
        self.assertIsInstance(caught.exception.__cause__, RuntimeError)

        translator.translate_batch.side_effect = None
        translator.translate_batch.return_value = [
            SimpleNamespace(hypotheses=[["▁Xin"]])
        ]
        source_sp.encode.side_effect = RuntimeError("encode failed")
        with self.assertRaises(TranslationUnavailableError):
            provider.translate(TranslationRequest("Hello?"))

    def test_close_is_idempotent_rejects_calls_and_supports_context_manager(self):
        provider, _, _, translator, _, _ = self.make_provider()
        provider.close()
        provider.close()
        self.assertIsNone(provider._translator)
        self.assertIsNone(provider._source_sp)
        self.assertIsNone(provider._target_sp)
        with self.assertRaises(TranslationError):
            provider.translate(TranslationRequest("Hello?"))
        translator.translate_batch.assert_not_called()

        managed, _, _, managed_translator, _, _ = self.make_provider()
        with managed as entered:
            self.assertIs(entered, managed)
            result = managed.translate(TranslationRequest("Hello?"))
            self.assertEqual(result.translated_text, "Xin chào")
        self.assertEqual(managed_translator.translate_batch.call_count, 1)
        with self.assertRaises(TranslationError):
            managed.translate(TranslationRequest("Hello?"))

    def test_concurrent_calls_are_serialized_by_provider_lock(self):
        provider, _, _, translator, _, _ = self.make_provider()
        first_entered = threading.Event()
        release_first = threading.Event()
        call_lock = threading.Lock()
        state = {"active": 0, "max_active": 0, "calls": 0}

        def fake_translate_batch(tokens):
            with call_lock:
                state["calls"] += 1
                state["active"] += 1
                state["max_active"] = max(
                    state["max_active"], state["active"]
                )
                call_number = state["calls"]
            if call_number == 1:
                first_entered.set()
                release_first.wait(timeout=2.0)
            with call_lock:
                state["active"] -= 1
            return [SimpleNamespace(hypotheses=[["▁Xin"]])]

        translator.translate_batch.side_effect = fake_translate_batch
        second_finished = threading.Event()
        errors: list[BaseException] = []

        def run_translation(finished: threading.Event | None = None) -> None:
            try:
                result = provider.translate(TranslationRequest("Hello?"))
                self.assertEqual(result.translated_text, "Xin chào")
            except BaseException as exc:  # pragma: no cover - assertion aid
                errors.append(exc)
            finally:
                if finished is not None:
                    finished.set()

        first_thread = threading.Thread(target=run_translation)
        second_thread = threading.Thread(
            target=run_translation, args=(second_finished,)
        )
        first_thread.start()
        self.assertTrue(first_entered.wait(timeout=2.0))
        second_thread.start()
        time.sleep(0.05)
        self.assertEqual(state["calls"], 1)
        self.assertFalse(second_finished.is_set())

        release_first.set()
        first_thread.join(timeout=2.0)
        second_thread.join(timeout=2.0)

        self.assertFalse(first_thread.is_alive())
        self.assertFalse(second_thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(state["calls"], 2)
        self.assertEqual(state["max_active"], 1)


if __name__ == "__main__":
    unittest.main()
