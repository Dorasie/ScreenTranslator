"""Unit and integration tests for the independent OCR module.

Run with: python -m unittest tests.test_ocr -v
RapidOCR inference is replaced with deterministic fakes; no models are loaded
and no screenshots are captured or saved.
"""

from __future__ import annotations

import gc
import hashlib
import os
import tempfile
import threading
import time
import unittest
import weakref
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PIL import Image

import ocr.ocr_engine as ocr_engine_module
from ocr import OcrEngine, OcrError, OcrLine, OcrResult

_VALID_BOX = ((1, 2), (11, 2), (11, 6), (1, 6))
_MODEL_NAMES = {
    "Det.model_path": "PP-OCRv6_det_small.onnx",
    "Cls.model_path": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
    "Rec.model_path": "PP-OCRv6_rec_small.onnx",
}


def make_output(txts, scores, boxes):
    return SimpleNamespace(txts=txts, scores=scores, boxes=boxes)


def default_output():
    return make_output(("Hello",), (0.9,), (_VALID_BOX,))


class OcrEngineTestBase(unittest.TestCase):
    def setUp(self):
        self.model_paths = {
            "Det.model_path": "/bundled/models/PP-OCRv6_det_small.onnx",
            "Cls.model_path": "/bundled/models/ch_ppocr_mobile_v2.0_cls_mobile.onnx",
            "Rec.model_path": "/bundled/models/PP-OCRv6_rec_small.onnx",
        }
        resolver_patch = patch.object(
            ocr_engine_module,
            "_resolve_model_paths",
            return_value=self.model_paths,
        )
        resolver_patch.start()
        self.addCleanup(resolver_patch.stop)

    def patch_backend(self, output=None, error=None):
        if output is None:
            output = default_output()

        class Backend:
            instances = []

            def __init__(self, params=None):
                self.params = params
                self.calls = []
                self.output = output
                self.error = error
                self.__class__.instances.append(self)

            def __call__(self, image):
                self.calls.append(image)
                if self.error is not None:
                    raise self.error
                return self.output

        backend_patch = patch.object(ocr_engine_module, "RapidOCR", Backend)
        backend_patch.start()
        self.addCleanup(backend_patch.stop)
        return Backend


class OcrEngineInitializationTests(OcrEngineTestBase):
    def test_initializes_rapidocr_once_and_reuses_it(self):
        backend = self.patch_backend(output=default_output())
        engine = OcrEngine()
        image = Image.new("RGB", (20, 10))

        first = engine.recognize(image)
        second = engine.recognize(image)

        self.assertIsInstance(first, OcrResult)
        self.assertIsInstance(second, OcrResult)
        self.assertEqual(len(backend.instances), 1)
        instance = backend.instances[0]
        self.assertEqual(len(instance.calls), 2)
        self.assertIs(instance.calls[0], image)
        self.assertIs(instance.calls[1], image)

    def test_uses_cpu_only_settings_and_explicit_model_paths(self):
        backend = self.patch_backend()
        num_threads = min(3, os.cpu_count() or 1)

        OcrEngine(min_confidence=0.65, num_threads=num_threads)

        self.assertEqual(len(backend.instances), 1)
        params = backend.instances[0].params
        self.assertEqual(params["Global.text_score"], 0.65)
        self.assertEqual(params["Global.log_level"], "warning")
        self.assertEqual(
            params["EngineConfig.onnxruntime.intra_op_num_threads"],
            num_threads,
        )
        self.assertEqual(
            params["EngineConfig.onnxruntime.inter_op_num_threads"],
            1,
        )
        self.assertFalse(params["EngineConfig.onnxruntime.use_cuda"])
        self.assertFalse(params["EngineConfig.onnxruntime.use_dml"])
        self.assertFalse(params["EngineConfig.onnxruntime.use_cann"])
        self.assertFalse(params["EngineConfig.onnxruntime.use_coreml"])
        self.assertNotIn(
            "EngineConfig.onnxruntime.enable_cpu_mem_arena",
            params,
        )
        for key in ("Det.model_path", "Cls.model_path", "Rec.model_path"):
            self.assertEqual(params[key], self.model_paths[key])

    def test_validates_constructor_options(self):
        backend = self.patch_backend()
        cpu_count = os.cpu_count() or 1

        for value in (True, "0.5", None, [0.5]):
            with self.subTest(min_confidence=value):
                with self.assertRaises(TypeError):
                    OcrEngine(min_confidence=value)
        for value in (-0.1, 1.1, float("nan"), float("inf"), float("-inf")):
            with self.subTest(min_confidence=value):
                with self.assertRaises(ValueError):
                    OcrEngine(min_confidence=value)
        for value in (True, "4", 4.0, None):
            with self.subTest(num_threads=value):
                with self.assertRaises(TypeError):
                    OcrEngine(num_threads=value)
        for value in (0, -1, cpu_count + 1):
            with self.subTest(num_threads=value):
                with self.assertRaises(ValueError):
                    OcrEngine(num_threads=value)

        self.assertEqual(backend.instances, [])
        engine = OcrEngine(min_confidence=0.0, num_threads=1)
        self.assertIsInstance(engine, OcrEngine)
        self.assertEqual(len(backend.instances), 1)

    def test_initialization_failure_is_wrapped_with_cause(self):
        init_error = RuntimeError("rapidocr init failed")

        class FailingBackend:
            def __init__(self, params=None):
                raise init_error

        with patch.object(ocr_engine_module, "RapidOCR", FailingBackend):
            with self.assertRaises(OcrError) as caught:
                OcrEngine()

        self.assertIs(caught.exception.__cause__, init_error)


class OcrResultConversionTests(OcrEngineTestBase):
    def test_extracts_text_confidence_boxes_and_image_size(self):
        boxes = (
            ((1, 2), (10, 2), (10, 5), (1, 5)),
        )
        backend = self.patch_backend(
            output=make_output(("  Hello world  ",), (0.875,), boxes)
        )
        engine = OcrEngine()
        image = Image.new("RGB", (640, 480))

        result = engine.recognize(image)

        self.assertEqual(result.image_size, (640, 480))
        self.assertIsInstance(result.image_size, tuple)
        self.assertIsInstance(result.lines, tuple)
        self.assertEqual(len(result.lines), 1)
        line = result.lines[0]
        self.assertIsInstance(line, OcrLine)
        self.assertEqual(line.text, "Hello world")
        self.assertEqual(line.confidence, 0.875)
        self.assertIsInstance(line.confidence, float)
        self.assertEqual(
            line.box,
            ((1.0, 2.0), (10.0, 2.0), (10.0, 5.0), (1.0, 5.0)),
        )
        self.assertIsInstance(line.box, tuple)
        for point in line.box:
            self.assertIsInstance(point, tuple)
            self.assertIsInstance(point[0], float)
            self.assertIsInstance(point[1], float)
        self.assertIs(backend.instances[0].calls[0], image)

    def test_filters_whitespace_and_low_confidence_in_order(self):
        boxes = tuple(
            (((x, 1), (x + 1, 1), (x + 1, 2), (x, 2)))
            for x in range(5)
        )
        output = make_output(
            ("keep", "below", "exact threshold", "   ", "  spaced  "),
            (0.8, 0.4999, 0.5, 0.99, 0.51),
            boxes,
        )
        self.patch_backend(output=output)
        engine = OcrEngine(min_confidence=0.5)

        result = engine.recognize(Image.new("RGB", (20, 10)))

        self.assertEqual(
            [line.text for line in result.lines],
            ["keep", "exact threshold", "spaced"],
        )

    def test_preserves_backend_reading_order(self):
        boxes = tuple(
            (((x, 1), (x + 1, 1), (x + 1, 2), (x, 2)))
            for x in range(3)
        )
        output = make_output(
            ("first", "second", "third"),
            (0.51, 0.99, 0.52),
            boxes,
        )
        self.patch_backend(output=output)
        engine = OcrEngine(min_confidence=0.5)

        result = engine.recognize(Image.new("RGB", (20, 10)))

        self.assertEqual(
            [line.text for line in result.lines],
            ["first", "second", "third"],
        )
        self.assertEqual([line.box[0][0] for line in result.lines], [0.0, 1.0, 2.0])

    def test_empty_outputs_return_valid_empty_results(self):
        backend = self.patch_backend(
            output=make_output(None, None, None)
        )
        engine = OcrEngine()
        image = Image.new("RGB", (12, 7))

        result = engine.recognize(image)
        self.assertEqual(result, OcrResult(lines=(), image_size=(12, 7)))

        backend.instances[0].output = make_output((), (), ())
        empty_sequences = engine.recognize(image)
        self.assertEqual(
            empty_sequences,
            OcrResult(lines=(), image_size=(12, 7)),
        )

        backend.instances[0].output = make_output((), (), None)
        mixed_empty = engine.recognize(image)
        self.assertEqual(
            mixed_empty,
            OcrResult(lines=(), image_size=(12, 7)),
        )

    def test_results_are_immutable(self):
        self.patch_backend()
        engine = OcrEngine()
        result = engine.recognize(Image.new("RGB", (20, 10)))
        line = result.lines[0]

        with self.assertRaises(FrozenInstanceError):
            result.lines = ()
        with self.assertRaises(FrozenInstanceError):
            result.image_size = (1, 1)
        with self.assertRaises(FrozenInstanceError):
            line.text = "changed"
        with self.assertRaises(FrozenInstanceError):
            line.confidence = 0.1
        with self.assertRaises(FrozenInstanceError):
            line.box = _VALID_BOX

    def test_does_not_retain_source_image_or_backend_arrays(self):
        raw_output = make_output(
            ["  Snapshot  "],
            [0.9],
            [[[1, 2], [3, 2], [3, 4], [1, 4]]],
        )
        backend = self.patch_backend(output=raw_output)
        engine = OcrEngine()
        source = Image.new("RGB", (8, 8))
        source_ref = weakref.ref(source)

        result = engine.recognize(source)

        backend.instances[0].calls.clear()
        del source
        gc.collect()
        self.assertIsNone(source_ref())

        raw_output.txts[0] = "Changed"
        raw_output.scores[0] = 0.1
        raw_output.boxes[0][0][0] = 999.0
        line = result.lines[0]
        self.assertEqual(line.text, "Snapshot")
        self.assertEqual(line.confidence, 0.9)
        self.assertEqual(
            line.box,
            ((1.0, 2.0), (3.0, 2.0), (3.0, 4.0), (1.0, 4.0)),
        )
        self.assertIsInstance(line.box, tuple)
        self.assertIsInstance(line.box[0], tuple)

    def test_malformed_backend_output_raises_ocr_error(self):
        backend = self.patch_backend(output=default_output())
        engine = OcrEngine()
        image = Image.new("RGB", (20, 10))
        cases = {
            "missing attributes": SimpleNamespace(),
            "none output": None,
            "partial fields": make_output(("Hello",), (0.9,), None),
            "text length mismatch": make_output(
                ("one", "two"), (0.9,), (_VALID_BOX,)
            ),
            "score length mismatch": make_output(
                ("one",), (0.9, 0.8), (_VALID_BOX,)
            ),
            "box length mismatch": make_output(
                ("one",), (0.9,), (_VALID_BOX, _VALID_BOX)
            ),
            "text field is string": make_output("Hello", (0.9,), (_VALID_BOX,)),
            "text is not string": make_output((123,), (0.9,), (_VALID_BOX,)),
            "score is string": make_output(("Hello",), ("0.9",), (_VALID_BOX,)),
            "score is bool": make_output(("Hello",), (True,), (_VALID_BOX,)),
            "score is nan": make_output(("Hello",), (float("nan"),), (_VALID_BOX,)),
            "score above one": make_output(("Hello",), (1.01,), (_VALID_BOX,)),
            "score below zero": make_output(("Hello",), (-0.01,), (_VALID_BOX,)),
            "box is none": make_output(("Hello",), (0.9,), (None,)),
            "box is string": make_output(("Hello",), (0.9,), ("box",)),
            "box has three points": make_output(
                ("Hello",), (0.9,), (((1, 2), (3, 2), (3, 4)),)
            ),
            "box has five points": make_output(
                ("Hello",),
                (0.9,),
                (((1, 2), (3, 2), (3, 4), (1, 4), (0, 0)),),
            ),
            "point has three coordinates": make_output(
                ("Hello",), (0.9,), (((1, 2, 3), (3, 2), (3, 4), (1, 4)),)
            ),
            "point is not numeric": make_output(
                ("Hello",), (0.9,), ((("1", 2), (3, 2), (3, 4), (1, 4)),)
            ),
            "point coordinate is bool": make_output(
                ("Hello",), (0.9,), (((True, 2), (3, 2), (3, 4), (1, 4)),)
            ),
            "point coordinate is nan": make_output(
                ("Hello",),
                (0.9,),
                (((float("nan"), 2), (3, 2), (3, 4), (1, 4)),),
            ),
            "point coordinate is infinite": make_output(
                ("Hello",),
                (0.9,),
                (((float("inf"), 2), (3, 2), (3, 4), (1, 4)),),
            ),
        }

        for name, raw_output in cases.items():
            with self.subTest(case=name):
                backend.instances[0].output = raw_output
                with self.assertRaises(OcrError):
                    engine.recognize(image)

    def test_backend_inference_exception_is_chained(self):
        backend_error = RuntimeError("onnx session failed")
        self.patch_backend(error=backend_error)
        engine = OcrEngine()

        with self.assertRaises(OcrError) as caught:
            engine.recognize(Image.new("RGB", (20, 10)))

        self.assertIs(caught.exception.__cause__, backend_error)
        self.assertIn("inference failed", str(caught.exception))


class OcrInputValidationTests(OcrEngineTestBase):
    def setUp(self):
        super().setUp()
        self.backend = self.patch_backend()
        self.engine = OcrEngine()

    def test_rejects_non_pil_input_before_backend(self):
        for invalid in (None, b"bytes", [[1, 2]], object(), "image.png"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(TypeError):
                    self.engine.recognize(invalid)
        self.assertEqual(self.backend.instances[0].calls, [])

    def test_rejects_unsupported_image_modes_before_backend(self):
        for mode in ("1", "L", "P", "RGBA", "CMYK"):
            with self.subTest(mode=mode):
                with self.assertRaises(ValueError):
                    self.engine.recognize(Image.new(mode, (4, 4)))
        self.assertEqual(self.backend.instances[0].calls, [])

    def test_rejects_closed_image_before_backend(self):
        image = Image.new("RGB", (4, 4))
        image.close()

        with self.assertRaises(ValueError):
            self.engine.recognize(image)
        self.assertEqual(self.backend.instances[0].calls, [])

    def test_rejects_invalid_dimensions_before_backend(self):
        for size in ((0, 5), (5, 0), (-1, 5), (5, -1)):
            with self.subTest(size=size):
                image = MagicMock(spec=Image.Image)
                image.mode = "RGB"
                image.size = size
                with self.assertRaises(ValueError):
                    self.engine.recognize(image)
        self.assertEqual(self.backend.instances[0].calls, [])


class OcrConcurrencyTests(OcrEngineTestBase):
    def test_concurrent_calls_are_serialized(self):
        first_started = threading.Event()
        release_first = threading.Event()
        second_ready = threading.Event()

        class ProbeBackend:
            instances = []

            def __init__(self, params=None):
                self.params = params
                self.call_count = 0
                self.active = 0
                self.max_active = 0
                self.state_lock = threading.Lock()
                self.__class__.instances.append(self)

            def __call__(self, image):
                with self.state_lock:
                    self.call_count += 1
                    call_number = self.call_count
                    self.active += 1
                    self.max_active = max(self.max_active, self.active)
                try:
                    if call_number == 1:
                        first_started.set()
                        if not release_first.wait(5.0):
                            raise RuntimeError("test gate timed out")
                    else:
                        time.sleep(0.02)
                    return default_output()
                finally:
                    with self.state_lock:
                        self.active -= 1

        backend_patch = patch.object(
            ocr_engine_module, "RapidOCR", ProbeBackend
        )
        backend_patch.start()
        self.addCleanup(backend_patch.stop)

        engine = OcrEngine()
        probe = ProbeBackend.instances[0]
        image = Image.new("RGB", (16, 16))
        results = []
        errors = []

        def worker(ready_event=None):
            if ready_event is not None:
                ready_event.set()
            try:
                results.append(engine.recognize(image))
            except Exception as exc:  # pragma: no cover - asserted below
                errors.append(exc)

        first = threading.Thread(target=worker)
        second = threading.Thread(target=worker, args=(second_ready,))
        first.start()
        self.assertTrue(first_started.wait(2.0))
        second.start()
        self.assertTrue(second_ready.wait(2.0))
        time.sleep(0.1)
        calls_while_first_was_blocked = probe.call_count

        release_first.set()
        first.join(2.0)
        second.join(2.0)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(calls_while_first_was_blocked, 1)
        self.assertEqual(probe.call_count, 2)
        self.assertEqual(probe.max_active, 1)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)


class ModelPathValidationTests(unittest.TestCase):
    @staticmethod
    def _write_models(root: Path):
        specs = []
        for key, filename in _MODEL_NAMES.items():
            data = f"test model bytes for {filename}".encode("utf-8")
            (root / filename).write_bytes(data)
            specs.append((key, filename, hashlib.sha256(data).hexdigest()))
        return tuple(specs)

    def _patch_models(self, root: Path, specs):
        models_patch = patch.object(ocr_engine_module, "_MODELS_DIR", root)
        specs_patch = patch.object(ocr_engine_module, "_MODEL_SPECS", specs)
        return models_patch, specs_patch

    def test_resolves_explicit_paths_from_validated_model_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            specs = self._write_models(root)
            models_patch, specs_patch = self._patch_models(root, specs)
            with models_patch, specs_patch:
                paths = ocr_engine_module._resolve_model_paths()
                engine_backend = patch.object(
                    ocr_engine_module, "RapidOCR", return_value=object()
                )
                with engine_backend as rapidocr_cls:
                    OcrEngine()

            self.assertEqual(set(paths), set(_MODEL_NAMES))
            for model_path in paths.values():
                self.assertTrue(Path(model_path).is_file())
            rapidocr_cls.assert_called_once()
            params = rapidocr_cls.call_args.kwargs["params"]
            self.assertEqual(
                params["Det.model_path"],
                str(root / _MODEL_NAMES["Det.model_path"]),
            )
            self.assertEqual(
                params["Cls.model_path"],
                str(root / _MODEL_NAMES["Cls.model_path"]),
            )
            self.assertEqual(
                params["Rec.model_path"],
                str(root / _MODEL_NAMES["Rec.model_path"]),
            )

    def test_missing_model_stops_before_rapidocr_initialization(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            specs = self._write_models(root)
            (root / _MODEL_NAMES["Rec.model_path"]).unlink()
            models_patch, specs_patch = self._patch_models(root, specs)
            with models_patch, specs_patch:
                with patch.object(ocr_engine_module, "RapidOCR") as rapidocr_cls:
                    with self.assertRaises(OcrError):
                        OcrEngine()
            rapidocr_cls.assert_not_called()

    def test_corrupt_model_stops_before_rapidocr_initialization(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            specs = self._write_models(root)
            (root / _MODEL_NAMES["Det.model_path"]).write_bytes(b"corrupt")
            models_patch, specs_patch = self._patch_models(root, specs)
            with models_patch, specs_patch:
                with patch.object(ocr_engine_module, "RapidOCR") as rapidocr_cls:
                    with self.assertRaises(OcrError):
                        OcrEngine()
            rapidocr_cls.assert_not_called()

    def test_model_path_that_is_a_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            specs = self._write_models(root)
            cls_path = root / _MODEL_NAMES["Cls.model_path"]
            cls_path.unlink()
            cls_path.mkdir()
            models_patch, specs_patch = self._patch_models(root, specs)
            with models_patch, specs_patch:
                with patch.object(ocr_engine_module, "RapidOCR") as rapidocr_cls:
                    with self.assertRaises(OcrError):
                        OcrEngine()
            rapidocr_cls.assert_not_called()

    def test_installed_bundled_models_pass_integrity_check(self):
        paths = ocr_engine_module._resolve_model_paths()
        self.assertEqual(set(paths), set(_MODEL_NAMES))
        for key, model_path in paths.items():
            with self.subTest(key=key):
                self.assertEqual(Path(model_path).name, _MODEL_NAMES[key])
                self.assertTrue(Path(model_path).is_file())


class CaptureIntegrationTests(OcrEngineTestBase):
    def test_capture_frame_reaches_ocr_in_worker_thread(self):
        from capture.controller import CaptureController, CaptureState
        from capture.screen_capture import CaptureRegion
        from tests.test_capture import FakeControllerCapture

        backend = self.patch_backend(
            output=make_output(
                ("  Press Start  ",),
                (0.91,),
                ([[2, 3], [28, 3], [28, 10], [2, 10]],),
            )
        )
        engine = OcrEngine()
        capture = FakeControllerCapture()
        region = CaptureRegion(-5, 10, 30, 20)
        results = []
        errors = []
        callback_threads = []

        def on_frame(image):
            callback_threads.append(threading.get_ident())
            results.append(engine.recognize(image))

        controller = CaptureController(
            on_frame=on_frame,
            on_error=errors.append,
            capture_factory=lambda: capture,
        )
        controller.capture_once(region)
        controller.stop(timeout=2.0)

        self.assertEqual(errors, [])
        self.assertTrue(capture.closed)
        self.assertEqual(capture.calls, ["region"])
        self.assertEqual(capture.region_calls, [region])
        self.assertEqual(len(results), 1)
        self.assertEqual(callback_threads, [capture.entered_thread])
        self.assertNotEqual(callback_threads[0], threading.get_ident())
        self.assertEqual(controller.state, CaptureState.STOPPED)

        result = results[0]
        self.assertEqual(result.image_size, (30, 20))
        self.assertEqual(len(result.lines), 1)
        line = result.lines[0]
        self.assertEqual(line.text, "Press Start")
        self.assertEqual(line.confidence, 0.91)
        self.assertEqual(
            line.box,
            ((2.0, 3.0), (28.0, 3.0), (28.0, 10.0), (2.0, 10.0)),
        )
        self.assertEqual(len(backend.instances), 1)
        self.assertEqual(backend.instances[0].calls[0].size, (30, 20))


if __name__ == "__main__":
    unittest.main()
