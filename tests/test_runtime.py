"""Unit tests for the Milestone 3C-2 BackendRuntime and ResourceMonitor."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import unittest

from PIL import Image
from PySide6.QtWidgets import QApplication

from capture import CaptureRegion
from engines.base_provider import TranslationResult
from ocr import OcrLine, OcrResult
from pipeline import PipelineResult, PipelineStatus
from resource_manager import ResourceMonitor, ResourceSnapshot
from runtime import BackendRuntime, RuntimeConfig, RuntimeState, TranslationOutput

_BOX = ((0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0))


def _make_completed_result(text: str = "Hello", translated: str = "Xin chào") -> PipelineResult:
    return PipelineResult(
        status=PipelineStatus.COMPLETED,
        ocr_result=OcrResult(
            lines=(OcrLine(text=text, confidence=0.95, box=_BOX),),
            image_size=(20, 10),
        ),
        source_text=text,
        translation_result=TranslationResult(
            translated_text=translated,
            provider_id="opus_mt",
            model_name="opus-mt-en-vi-ct2-int8",
            latency_ms=12.5,
            from_cache=False,
            fallback_used=False,
            attempted_providers=("opus_mt",),
        ),
    )


class FakePipeline:
    def __init__(self, handler=None) -> None:
        self.handler = handler
        self.frames: list[Image.Image] = []
        self.closed = False
        self.close_count = 0
        self.active_calls = 0
        self.max_concurrent_calls = 0
        self._lock = threading.Lock()

    def process_frame(self, frame: Image.Image) -> PipelineResult:
        with self._lock:
            self.active_calls += 1
            self.max_concurrent_calls = max(self.max_concurrent_calls, self.active_calls)
            self.frames.append(frame)
        try:
            if self.handler is not None:
                return self.handler(frame)
            return _make_completed_result()
        finally:
            with self._lock:
                self.active_calls -= 1

    def close(self) -> None:
        self.closed = True
        self.close_count += 1


class FakeCaptureController:
    def __init__(self, on_frame, on_error) -> None:
        self.on_frame = on_frame
        self.on_error = on_error
        self.started_periodic: list[tuple[float, CaptureRegion | None]] = []
        self.once_calls: list[CaptureRegion | None] = []
        self.pause_count = 0
        self.resume_count = 0
        self.stop_count = 0
        self.running = False
        self.paused = False

    def start_periodic(self, interval: float, region: CaptureRegion | None = None) -> None:
        self.started_periodic.append((interval, region))
        self.running = True
        self.paused = False

    def capture_once(self, region: CaptureRegion | None = None) -> None:
        self.once_calls.append(region)
        self.running = True

    def pause(self) -> None:
        self.pause_count += 1
        self.paused = True

    def resume(self) -> None:
        self.resume_count += 1
        self.paused = False

    def stop(self) -> None:
        self.stop_count += 1
        self.running = False
        self.paused = False


class BackendRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_runtime_config_validation(self):
        with self.assertRaises(ValueError):
            RuntimeConfig(capture_interval=0)
        with self.assertRaises(TypeError):
            RuntimeConfig(capture_interval=True)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            RuntimeConfig(region="bad")  # type: ignore[arg-type]

    def test_startup_failure_cleans_up_pipeline(self):
        pipeline = FakePipeline()

        def failing_capture(_on_frame, _on_error):
            raise RuntimeError("capture init failed")

        with self.assertRaises(RuntimeError):
            BackendRuntime(
                RuntimeConfig(),
                pipeline_factory=lambda _cfg: pipeline,
                capture_controller_factory=failing_capture,
            )
        self.assertTrue(pipeline.closed)
        self.assertEqual(pipeline.close_count, 1)

    def test_lifecycle_start_pause_resume_stop_shutdown(self):
        pipeline = FakePipeline()
        controllers: list[FakeCaptureController] = []

        def make_capture(on_frame, on_error):
            ctrl = FakeCaptureController(on_frame, on_error)
            controllers.append(ctrl)
            return ctrl

        runtime = BackendRuntime(
            RuntimeConfig(capture_interval=0.25),
            pipeline_factory=lambda _cfg: pipeline,
            capture_controller_factory=make_capture,
        )
        events: list[str] = []
        runtime.capture_started.connect(lambda: events.append("started"))
        runtime.paused.connect(lambda: events.append("paused"))
        runtime.resumed.connect(lambda: events.append("resumed"))
        runtime.capture_stopped.connect(lambda: events.append("stopped"))

        runtime.start()
        self.assertEqual(runtime.state, RuntimeState.RUNNING)
        self.assertEqual(controllers[0].started_periodic, [(0.25, None)])

        with self.assertRaises(RuntimeError):
            runtime.start()

        runtime.pause()
        self.assertEqual(runtime.state, RuntimeState.PAUSED)
        self.assertEqual(controllers[0].pause_count, 1)

        runtime.resume()
        self.assertEqual(runtime.state, RuntimeState.RUNNING)
        self.assertEqual(controllers[0].resume_count, 1)

        runtime.stop()
        self.assertEqual(runtime.state, RuntimeState.STOPPED)
        self.assertEqual(controllers[0].stop_count, 1)
        self.assertFalse(pipeline.closed)

        # Restarting reuses the same pipeline & controller
        runtime.start()
        self.assertEqual(runtime.state, RuntimeState.RUNNING)
        runtime.shutdown()
        runtime.shutdown()  # idempotent
        self.assertEqual(runtime.state, RuntimeState.SHUTDOWN)
        self.assertTrue(pipeline.closed)
        self.assertEqual(pipeline.close_count, 1)
        self.assertEqual(
            events,
            ["started", "paused", "resumed", "stopped", "started", "stopped"],
        )

    def test_latest_frame_only_and_no_concurrent_pipeline_calls(self):
        first_entered = threading.Event()
        release_first = threading.Event()
        done_second = threading.Event()
        processed_colors: list[tuple[int, int, int]] = []

        def handler(frame: Image.Image) -> PipelineResult:
            color = frame.getpixel((0, 0))
            processed_colors.append(color)  # type: ignore[arg-type]
            if color == (1, 1, 1):
                first_entered.set()
                release_first.wait(2.0)
            elif color == (3, 3, 3):
                done_second.set()
            return _make_completed_result()

        pipeline = FakePipeline(handler=handler)
        controllers: list[FakeCaptureController] = []

        def make_capture(on_frame, on_error):
            ctrl = FakeCaptureController(on_frame, on_error)
            controllers.append(ctrl)
            return ctrl

        runtime = BackendRuntime(
            RuntimeConfig(),
            pipeline_factory=lambda _cfg: pipeline,
            capture_controller_factory=make_capture,
        )
        outputs: list[TranslationOutput] = []
        runtime.translation_ready.connect(outputs.append)

        runtime.start()
        try:
            ctrl = controllers[0]
            ctrl.on_frame(Image.new("RGB", (10, 10), (1, 1, 1)))
            self.assertTrue(first_entered.wait(2.0))

            # Frame 2 arrives while worker is busy, then Frame 3 overwrites Frame 2.
            ctrl.on_frame(Image.new("RGB", (10, 10), (2, 2, 2)))
            ctrl.on_frame(Image.new("RGB", (10, 10), (3, 3, 3)))

            release_first.set()
            self.assertTrue(done_second.wait(2.0))
        finally:
            runtime.shutdown()

        self.app.processEvents()
        self.assertEqual(pipeline.max_concurrent_calls, 1)
        self.assertEqual(processed_colors, [(1, 1, 1), (3, 3, 3)])
        self.assertEqual(len(outputs), 2)
        self.assertEqual(outputs[0].translated_text, "Xin chào")

    def test_status_signals_for_empty_ocr_and_errors(self):
        results = iter([
            PipelineResult(status=PipelineStatus.EMPTY_OCR),
            PipelineResult(status=PipelineStatus.OCR_ERROR, ocr_error="OcrError: bad"),
            PipelineResult(
                status=PipelineStatus.TRANSLATION_ERROR,
                source_text="Hello",
                translation_error="TranslationTimeoutError: timed out",
            ),
        ])
        done = threading.Event()
        seen: list[str] = []

        def handler(_frame):
            return next(results)

        pipeline = FakePipeline(handler=handler)
        controllers: list[FakeCaptureController] = []

        def make_capture(on_frame, on_error):
            ctrl = FakeCaptureController(on_frame, on_error)
            controllers.append(ctrl)
            return ctrl

        runtime = BackendRuntime(
            RuntimeConfig(),
            pipeline_factory=lambda _cfg: pipeline,
            capture_controller_factory=make_capture,
        )
        runtime.empty_ocr.connect(lambda: seen.append("empty"))
        runtime.ocr_error.connect(lambda msg: seen.append(f"ocr:{msg}"))
        runtime.translation_error.connect(lambda msg: seen.append(f"tr:{msg}"))
        runtime.runtime_error.connect(lambda msg: seen.append(f"rt:{msg}"))
        runtime.processing_completed.connect(
            lambda _s: done.set() if len(seen) >= 3 else None
        )

        runtime.start()
        try:
            for _ in range(3):
                controllers[0].on_frame(Image.new("RGB", (8, 8)))
                threading.Event().wait(0.02)
            deadline = threading.Event()
            for _ in range(50):
                self.app.processEvents()
                if done.is_set():
                    break
                deadline.wait(0.02)
            self.assertTrue(done.is_set())
            controllers[0].on_error(RuntimeError("boom"))
            self.app.processEvents()
            self.assertEqual(runtime.state, RuntimeState.ERROR)
        finally:
            runtime.shutdown()
            self.app.processEvents()

        self.assertIn("empty", seen)
        self.assertIn("ocr:OcrError: bad", seen)
        self.assertIn("tr:TranslationTimeoutError: timed out", seen)
        self.assertIn("rt:Capture error: boom", seen)

    def test_resource_monitor_snapshot(self):
        monitor = ResourceMonitor()
        snap = monitor.snapshot(state="running", last_translation_latency_ms=15.0)
        self.assertIsInstance(snap, ResourceSnapshot)
        self.assertEqual(snap.state, "running")
        self.assertEqual(snap.last_translation_latency_ms, 15.0)
        if snap.process_rss_mb is not None:
            self.assertGreater(snap.process_rss_mb, 0.0)


if __name__ == "__main__":
    unittest.main()
