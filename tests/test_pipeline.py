"""Focused tests for the synchronous OCR-to-translation pipeline.

OCR, cache, and router creation are replaced with deterministic fakes; no
RapidOCR/CTranslate2 models are loaded and no screenshots are captured.
"""

from __future__ import annotations

import gc
import unittest
import weakref
from unittest.mock import patch

from PIL import Image

from engines.base_provider import (
    TranslationConfigError,
    TranslationRequest,
    TranslationResult,
    TranslationUnavailableError,
)
from ocr import OcrError, OcrLine, OcrResult
from pipeline import (
    PipelineResult,
    PipelineStatus,
    TranslationPipeline,
)
import pipeline.translation_pipeline as pipeline_module

_BOX = ((1.0, 2.0), (11.0, 2.0), (11.0, 6.0), (1.0, 6.0))


def make_ocr_result(*texts: str) -> OcrResult:
    return OcrResult(
        lines=tuple(
            OcrLine(text=text, confidence=0.9, box=_BOX) for text in texts
        ),
        image_size=(40, 20),
    )


def make_translation_result(
    translated_text: str = "Xin chào",
) -> TranslationResult:
    return TranslationResult(
        translated_text=translated_text,
        provider_id="opus_mt",
        model_name="opus-mt-en-vi-ct2-int8",
        latency_ms=2.5,
        attempted_providers=("opus_mt",),
    )


class FakeOcrEngine:
    def __init__(
        self,
        *,
        min_confidence: float = 0.5,
        num_threads: int = 4,
        result: OcrResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self.min_confidence = min_confidence
        self.num_threads = num_threads
        self.result = result if result is not None else make_ocr_result("Hello")
        self.error = error
        self.calls: list[weakref.ReferenceType[Image.Image]] = []
        self.input_sizes: list[tuple[int, int]] = []
        self.__class__.instances.append(self)

    instances: list[FakeOcrEngine] = []

    def recognize(self, image: Image.Image) -> OcrResult:
        self.calls.append(weakref.ref(image))
        self.input_sizes.append(image.size)
        if self.error is not None:
            raise self.error
        return self.result


class FakeCache:
    instances: list[FakeCache] = []

    def __init__(
        self,
        db_path: str,
        *,
        enabled: bool = True,
        max_entries: int = 1000,
    ) -> None:
        self.db_path = db_path
        self.enabled = enabled
        self.max_entries = max_entries
        self.close_count = 0
        self.__class__.instances.append(self)

    def close(self) -> None:
        self.close_count += 1
        self.enabled = False


class FakeRouter:
    def __init__(
        self,
        *,
        result: TranslationResult | None = None,
        error: Exception | None = None,
        close_error: Exception | None = None,
    ) -> None:
        self.result = (
            result if result is not None else make_translation_result()
        )
        self.error = error
        self.close_error = close_error
        self.requests: list[tuple[TranslationRequest, float | None]] = []
        self.close_count = 0

    def translate(
        self,
        request: TranslationRequest,
        *,
        timeout: float | None = None,
    ) -> TranslationResult:
        self.requests.append((request, timeout))
        if self.error is not None:
            raise self.error
        return self.result

    def close(self) -> None:
        self.close_count += 1
        if self.close_error is not None:
            raise self.close_error


class PipelineTestBase(unittest.TestCase):
    def setUp(self):
        FakeOcrEngine.instances = []
        FakeCache.instances = []
        self.router = FakeRouter()
        self.factory_calls: list[dict[str, object]] = []

        def fake_factory(**kwargs: object) -> FakeRouter:
            self.factory_calls.append(kwargs)
            return self.router

        self.ocr_patch = patch.object(
            pipeline_module,
            "OcrEngine",
            FakeOcrEngine,
        )
        self.cache_patch = patch.object(
            pipeline_module,
            "TranslationCache",
            FakeCache,
        )
        self.factory_patch = patch.object(
            pipeline_module,
            "create_translation_router",
            fake_factory,
        )
        for active_patch in (
            self.ocr_patch,
            self.cache_patch,
            self.factory_patch,
        ):
            active_patch.start()
            self.addCleanup(active_patch.stop)


class PipelineSuccessTests(PipelineTestBase):
    def test_successful_ocr_to_translation_flow_extracts_text_and_translates(self):
        ocr_result = make_ocr_result("  Hello  ", " world ")
        translation_result = make_translation_result("Xin chào thế giới")
        self.router.result = translation_result
        FakeOcrEngine.instances = []

        # Rebuild the fake OCR class with deterministic output for this test.
        class ConfiguredOcrEngine(FakeOcrEngine):
            def __init__(self, **kwargs: object) -> None:
                super().__init__(result=ocr_result, **kwargs)

        with patch.object(pipeline_module, "OcrEngine", ConfiguredOcrEngine):
            pipeline = TranslationPipeline(
                ocr_min_confidence=0.65,
                ocr_num_threads=2,
                cache_db_path="test.sqlite3",
                cache_max_entries=25,
                cache_enabled=True,
            )
            frame = Image.new("RGB", (40, 20))
            frame_ref = weakref.ref(frame)
            result = pipeline.process_frame(frame)
            del frame
            gc.collect()

        self.assertIsInstance(result, PipelineResult)
        self.assertEqual(result.status, PipelineStatus.COMPLETED)
        self.assertIs(result.ocr_result, ocr_result)
        self.assertEqual(result.source_text, "Hello world")
        self.assertIs(result.translation_result, translation_result)
        self.assertIsNone(result.ocr_error)
        self.assertIsNone(result.translation_error)
        self.assertIsNone(frame_ref())

        ocr_engine = ConfiguredOcrEngine.instances[0]
        self.assertEqual(ocr_engine.min_confidence, 0.65)
        self.assertEqual(ocr_engine.num_threads, 2)
        self.assertEqual(len(ocr_engine.calls), 1)
        self.assertEqual(ocr_engine.input_sizes, [(40, 20)])
        request, timeout = self.router.requests[0]
        self.assertEqual(request.text, "Hello world")
        self.assertEqual(request.source_lang, "en")
        self.assertEqual(request.target_lang, "vi")
        self.assertEqual(request.glossary, ())
        self.assertIsNone(request.context_summary)
        self.assertEqual(request.recent_turns, ())
        self.assertIsNone(timeout)

        cache = FakeCache.instances[0]
        self.assertEqual(cache.db_path, "test.sqlite3")
        self.assertEqual(cache.max_entries, 25)
        self.assertTrue(cache.enabled)
        self.assertEqual(len(self.factory_calls), 1)
        self.assertIs(self.factory_calls[0]["cache"], cache)
        self.assertEqual(self.factory_calls[0]["primary"], "opus_mt")
        self.assertEqual(self.factory_calls[0]["fallbacks"], ())
        self.assertFalse(self.factory_calls[0]["allow_fallback"])

    def test_one_ocr_cache_and_router_are_reused_for_all_requests(self):
        ocr_result = make_ocr_result("Hello")
        FakeOcrEngine.instances = []

        class ConfiguredOcrEngine(FakeOcrEngine):
            def __init__(self, **kwargs: object) -> None:
                super().__init__(result=ocr_result, **kwargs)

        with patch.object(pipeline_module, "OcrEngine", ConfiguredOcrEngine):
            pipeline = TranslationPipeline()
            first = pipeline.process_frame(Image.new("RGB", (10, 10)))
            second = pipeline.process_frame(Image.new("RGB", (12, 12)))

        self.assertEqual(first.status, PipelineStatus.COMPLETED)
        self.assertEqual(second.status, PipelineStatus.COMPLETED)
        self.assertFalse(first.unchanged)
        self.assertTrue(second.unchanged)
        self.assertEqual(len(ConfiguredOcrEngine.instances), 1)
        self.assertEqual(len(ConfiguredOcrEngine.instances[0].calls), 2)
        self.assertEqual(
            ConfiguredOcrEngine.instances[0].input_sizes,
            [(10, 10), (12, 12)],
        )
        self.assertEqual(len(FakeCache.instances), 1)
        self.assertEqual(len(self.factory_calls), 1)
        self.assertEqual(len(self.router.requests), 1)

    def test_configuration_is_forwarded_to_cache_and_provider_factory(self):
        fallback = object()

        pipeline = TranslationPipeline(
            ocr_min_confidence=0.7,
            ocr_num_threads=1,
            model_dir="custom/opus-model",
            timeout=9.5,
            intra_threads=2,
            inter_threads=3,
            additional_providers=("existing",),
            primary="opus_mt",
            fallbacks=(fallback,),
            allow_fallback=True,
            cache_db_path="cache.db",
            cache_enabled=False,
            cache_max_entries=7,
        )

        cache = FakeCache.instances[0]
        self.assertEqual(cache.db_path, "cache.db")
        self.assertFalse(cache.enabled)
        self.assertEqual(cache.max_entries, 7)
        self.assertEqual(len(self.factory_calls), 1)
        self.assertEqual(
            self.factory_calls[0],
            {
                "model_dir": "custom/opus-model",
                "timeout": 9.5,
                "intra_threads": 2,
                "inter_threads": 3,
                "additional_providers": ("existing",),
                "primary": "opus_mt",
                "fallbacks": (fallback,),
                "allow_fallback": True,
                "cache": cache,
            },
        )
        self.assertEqual(FakeOcrEngine.instances[0].min_confidence, 0.7)
        self.assertEqual(FakeOcrEngine.instances[0].num_threads, 1)
        pipeline.close()


class PipelineErrorStatusTests(PipelineTestBase):
    def _make_pipeline(self, **ocr_kwargs: object) -> TranslationPipeline:
        FakeOcrEngine.instances = []

        class ConfiguredOcrEngine(FakeOcrEngine):
            def __init__(self, **kwargs: object) -> None:
                super().__init__(**ocr_kwargs, **kwargs)

        with patch.object(pipeline_module, "OcrEngine", ConfiguredOcrEngine):
            return TranslationPipeline()

    def test_empty_ocr_result_does_not_call_translation(self):
        ocr_result = make_ocr_result()
        pipeline = self._make_pipeline(result=ocr_result)

        result = pipeline.process_frame(Image.new("RGB", (40, 20)))

        self.assertEqual(result.status, PipelineStatus.EMPTY_OCR)
        self.assertIs(result.ocr_result, ocr_result)
        self.assertEqual(result.source_text, "")
        self.assertIsNone(result.translation_result)
        self.assertIsNone(result.ocr_error)
        self.assertIsNone(result.translation_error)
        self.assertEqual(self.router.requests, [])

    def test_ocr_failure_is_reported_separately_and_skips_translation(self):
        error = OcrError("OCR inference failed")
        pipeline = self._make_pipeline(error=error)

        result = pipeline.process_frame(Image.new("RGB", (40, 20)))

        self.assertEqual(result.status, PipelineStatus.OCR_ERROR)
        self.assertIsNone(result.ocr_result)
        self.assertEqual(result.source_text, "")
        self.assertIsNone(result.translation_result)
        self.assertEqual(result.ocr_error, "OcrError: OCR inference failed")
        self.assertIsNone(result.translation_error)
        self.assertEqual(self.router.requests, [])

    def test_translation_failure_keeps_ocr_output_and_reports_error(self):
        ocr_result = make_ocr_result("Hello")
        self.router = FakeRouter(
            error=TranslationUnavailableError("provider unavailable")
        )
        pipeline = self._make_pipeline(result=ocr_result)

        result = pipeline.process_frame(Image.new("RGB", (40, 20)))

        self.assertEqual(result.status, PipelineStatus.TRANSLATION_ERROR)
        self.assertIs(result.ocr_result, ocr_result)
        self.assertEqual(result.source_text, "Hello")
        self.assertIsNone(result.translation_result)
        self.assertIsNone(result.ocr_error)
        self.assertEqual(
            result.translation_error,
            "TranslationUnavailableError: provider unavailable",
        )
        self.assertEqual(len(self.router.requests), 1)
        self.assertEqual(self.router.requests[0][0].text, "Hello")


class PipelineLifecycleTests(PipelineTestBase):
    def test_close_and_context_manager_release_owned_resources(self):
        pipeline = TranslationPipeline()
        cache = FakeCache.instances[0]

        self.assertFalse(pipeline.closed)
        pipeline.close()
        pipeline.close()

        self.assertTrue(pipeline.closed)
        self.assertEqual(self.router.close_count, 1)
        self.assertEqual(cache.close_count, 1)
        with self.assertRaises(RuntimeError):
            pipeline.process_frame(Image.new("RGB", (10, 10)))
        self.assertEqual(len(FakeOcrEngine.instances[0].calls), 0)

        with TranslationPipeline() as managed:
            pass
        self.assertTrue(managed.closed)
        self.assertEqual(self.router.close_count, 2)

    def test_close_still_closes_cache_when_router_close_fails(self):
        self.router.close_error = RuntimeError("provider close failed")
        pipeline = TranslationPipeline()
        cache = FakeCache.instances[0]

        with self.assertRaisesRegex(RuntimeError, "provider close failed"):
            pipeline.close()

        self.assertTrue(pipeline.closed)
        self.assertEqual(cache.close_count, 1)
        pipeline.close()
        self.assertEqual(cache.close_count, 1)

    def test_ocr_initialization_failure_closes_cache_and_skips_router(self):
        class FailingOcrEngine:
            def __init__(self, **kwargs: object) -> None:
                raise OcrError("OCR model unavailable")

        with patch.object(pipeline_module, "OcrEngine", FailingOcrEngine):
            with self.assertRaisesRegex(OcrError, "OCR model unavailable"):
                TranslationPipeline()

        self.assertEqual(len(FakeCache.instances), 1)
        self.assertEqual(FakeCache.instances[0].close_count, 1)
        self.assertEqual(self.factory_calls, [])

    def test_router_initialization_failure_closes_cache(self):
        def failing_factory(**kwargs: object) -> FakeRouter:
            self.factory_calls.append(kwargs)
            raise TranslationConfigError("bad provider configuration")

        with patch.object(
            pipeline_module,
            "create_translation_router",
            failing_factory,
        ):
            with self.assertRaisesRegex(
                TranslationConfigError,
                "bad provider configuration",
            ):
                TranslationPipeline()

        self.assertEqual(len(FakeCache.instances), 1)
        self.assertEqual(FakeCache.instances[0].close_count, 1)
        self.assertEqual(len(FakeOcrEngine.instances), 1)
        self.assertEqual(len(self.factory_calls), 1)


if __name__ == "__main__":
    unittest.main()
