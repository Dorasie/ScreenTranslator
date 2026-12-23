"""Unit tests for the Phase 1 screen capture module.

Run with: python -m unittest tests.test_capture -v
Windows display is not required; Qt widget tests use the offscreen platform.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import time
import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import patch

from PIL import Image
from mss.exception import ScreenShotError

from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from capture.controller import CaptureController, CaptureState
from capture.region_selector import (
    MIN_SELECTION_SIZE,
    RegionSelector,
    is_valid_selection,
)
from capture.screen_capture import (
    CaptureRegion,
    ScreenCapture,
    logical_rect_to_region,
)


class FakeScreenShot:
    def __init__(self, size: tuple[int, int], color: tuple[int, int, int] = (10, 20, 30)):
        self.size = size
        self.width, self.height = size
        self.rgb = bytes(color) * (size[0] * size[1])


class FakeMSS:
    def __init__(
        self,
        monitors: list[dict] | None = None,
        primary: dict | None = None,
        grab_error: Exception | None = None,
        color: tuple[int, int, int] = (10, 20, 30),
    ) -> None:
        self.monitors = monitors if monitors is not None else [
            {"left": -1920, "top": 0, "width": 3840, "height": 1200},
            {"left": -1920, "top": 0, "width": 1920, "height": 1200, "is_primary": False},
            {"left": 0, "top": 0, "width": 1920, "height": 1200, "is_primary": True},
        ]
        if primary is not None:
            self.primary_monitor = primary
        self.grab_error = grab_error
        self.screenshot_color = color
        self.grab_calls: list[dict] = []
        self.closed = False
        self.close_count = 0
        self.init_thread = threading.get_ident()
        self.grab_thread: int | None = None
        self.close_thread: int | None = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def close(self) -> None:
        self.close_thread = threading.get_ident()
        self.closed = True
        self.close_count += 1

    def grab(self, monitor: dict) -> FakeScreenShot:
        self.grab_thread = threading.get_ident()
        self.grab_calls.append(dict(monitor))
        if self.grab_error is not None:
            raise self.grab_error
        return FakeScreenShot(
            (monitor["width"], monitor["height"]), color=self.screenshot_color
        )


class CaptureRegionTests(unittest.TestCase):
    def test_valid_region(self):
        region = CaptureRegion(10, 20, 300, 400)
        self.assertEqual((region.left, region.top, region.width, region.height), (10, 20, 300, 400))
        self.assertEqual(
            region.as_mss_dict(),
            {"left": 10, "top": 20, "width": 300, "height": 400},
        )

    def test_zero_and_negative_dimensions_rejected(self):
        for width, height in ((0, 10), (10, 0), (-1, 10), (10, -5), (0, 0)):
            with self.subTest(width=width, height=height):
                with self.assertRaises(ValueError):
                    CaptureRegion(0, 0, width, height)

    def test_negative_left_and_top_accepted(self):
        region = CaptureRegion(-1920, -1080, 100, 50)
        self.assertEqual(region.left, -1920)
        self.assertEqual(region.top, -1080)

    def test_non_integer_coordinates_rejected(self):
        for args in ((1.5, 0, 10, 10), (0, "1", 10, 10), (0, 0, True, 10)):
            with self.subTest(args=args):
                with self.assertRaises(TypeError):
                    CaptureRegion(*args)

    def test_frozen(self):
        region = CaptureRegion(0, 0, 10, 10)
        with self.assertRaises(FrozenInstanceError):
            region.left = 5  # type: ignore[misc]


class CoordinateConversionTests(unittest.TestCase):
    LOGICAL_125 = (1536, 960)
    PHYSICAL_125 = (1920, 1200)

    def test_125_percent_mapping(self):
        region = logical_rect_to_region(
            0, 0, 1536, 960, self.LOGICAL_125, self.PHYSICAL_125
        )
        self.assertEqual(region, CaptureRegion(0, 0, 1920, 1200))

    def test_100_percent_identity_mapping(self):
        region = logical_rect_to_region(
            10, 20, 100, 50, (1920, 1200), (1920, 1200)
        )
        self.assertEqual(region, CaptureRegion(10, 20, 100, 50))

    def test_fractional_boundary_rounding_uses_corners(self):
        # x=1 -> 1.25 -> 1; x+w=3 -> 3.75 -> 4, so width is 3 (not
        # round(width * scale) == round(2.5) == 2).
        region = logical_rect_to_region(
            1, 1, 2, 2, self.LOGICAL_125, self.PHYSICAL_125
        )
        self.assertEqual(region, CaptureRegion(1, 1, 3, 3))

    def test_full_screen_selection_125(self):
        region = logical_rect_to_region(
            0, 0, 1536, 960, self.LOGICAL_125, self.PHYSICAL_125
        )
        self.assertEqual(region.width, 1920)
        self.assertEqual(region.height, 1200)

    def test_bottom_right_boundary_clamping(self):
        region = logical_rect_to_region(
            1500, 900, 300, 400, self.LOGICAL_125, self.PHYSICAL_125
        )
        self.assertEqual(region, CaptureRegion(1875, 1125, 45, 75))

    def test_selection_fully_outside_bounds_rejected(self):
        self.assertIsNone(
            logical_rect_to_region(
                2000, 2000, 10, 10, self.LOGICAL_125, self.PHYSICAL_125
            )
        )
        self.assertIsNone(
            logical_rect_to_region(
                -100, -100, 10, 10, self.LOGICAL_125, self.PHYSICAL_125
            )
        )

    def test_zero_and_negative_size_selection_rejected(self):
        for x, y, w, h in (
            (10, 10, 0, 10),
            (10, 10, 10, 0),
            (10, 10, -5, 10),
            (10, 10, 10, -5),
        ):
            with self.subTest(x=x, y=y, w=w, h=h):
                self.assertIsNone(
                    logical_rect_to_region(
                        x, y, w, h, self.LOGICAL_125, self.PHYSICAL_125
                    )
                )

    def test_positive_monitor_offsets(self):
        region = logical_rect_to_region(
            100,
            40,
            100,
            40,
            self.LOGICAL_125,
            self.PHYSICAL_125,
            monitor_left=1920,
            monitor_top=100,
        )
        self.assertEqual(region, CaptureRegion(2045, 150, 125, 50))

    def test_negative_monitor_offsets(self):
        region = logical_rect_to_region(
            100,
            40,
            100,
            40,
            self.LOGICAL_125,
            self.PHYSICAL_125,
            monitor_left=-1920,
            monitor_top=-1080,
        )
        self.assertEqual(region, CaptureRegion(-1795, -1030, 125, 50))

    def test_invalid_sizes_raise(self):
        for logical, physical in (
            ((0, 960), (1920, 1200)),
            ((1536, 960), (0, 1200)),
            ((1536, -1), (1920, 1200)),
        ):
            with self.subTest(logical=logical, physical=physical):
                with self.assertRaises(ValueError):
                    logical_rect_to_region(0, 0, 10, 10, logical, physical)

    def test_non_finite_selection_raises(self):
        with self.assertRaises(ValueError):
            logical_rect_to_region(
                float("nan"), 0, 10, 10, self.LOGICAL_125, self.PHYSICAL_125
            )


class ScreenCaptureTests(unittest.TestCase):
    def test_uses_mss_MSS_and_primary_monitor(self):
        primary = {"left": 0, "top": 0, "width": 1920, "height": 1200, "is_primary": True}
        fake = FakeMSS(primary=primary)
        with patch("capture.screen_capture.mss.MSS", return_value=fake) as mss_cls:
            with patch(
                "capture.screen_capture.mss.mss",
                side_effect=AssertionError("deprecated mss.mss() must not be used"),
            ) as deprecated:
                with ScreenCapture() as capture:
                    image = capture.capture_fullscreen()

        mss_cls.assert_called_once_with()
        deprecated.assert_not_called()
        self.assertEqual(fake.grab_calls, [primary])
        self.assertEqual(image.mode, "RGB")
        self.assertEqual(image.size, (1920, 1200))
        self.assertTrue(fake.closed)
        self.assertEqual(fake.close_count, 1)
        # Copied image data remains valid after MSS is closed.
        self.assertEqual(image.getpixel((0, 0)), (10, 20, 30))

    def test_primary_monitor_selected_by_is_primary_not_index_one(self):
        secondary = {
            "left": -1920,
            "top": 0,
            "width": 1920,
            "height": 1200,
            "is_primary": False,
        }
        primary = {
            "left": 0,
            "top": 0,
            "width": 1920,
            "height": 1200,
            "is_primary": True,
        }
        fake = FakeMSS(
            monitors=[
                {"left": -1920, "top": 0, "width": 3840, "height": 1200},
                secondary,
                primary,
            ]
        )
        self.assertFalse(hasattr(fake, "primary_monitor"))
        with patch("capture.screen_capture.mss.MSS", return_value=fake):
            with ScreenCapture() as capture:
                capture.capture_fullscreen()
        self.assertEqual(fake.grab_calls, [primary])

    def test_absolute_region_passed_to_mss(self):
        fake = FakeMSS()
        region = CaptureRegion(-1920, 100, 300, 200)
        with patch("capture.screen_capture.mss.MSS", return_value=fake):
            with ScreenCapture() as capture:
                image = capture.capture_region(region)
        self.assertEqual(
            fake.grab_calls,
            [{"left": -1920, "top": 100, "width": 300, "height": 200}],
        )
        self.assertEqual(image.mode, "RGB")
        self.assertEqual(image.size, (300, 200))

    def test_invalid_region_type_rejected(self):
        fake = FakeMSS()
        with patch("capture.screen_capture.mss.MSS", return_value=fake):
            with ScreenCapture() as capture:
                with self.assertRaises(TypeError):
                    capture.capture_region({"left": 0})  # type: ignore[arg-type]

    def test_cleanup_on_grab_exception_and_error_propagates(self):
        fake = FakeMSS(grab_error=ScreenShotError("grab failed"))
        with patch("capture.screen_capture.mss.MSS", return_value=fake):
            with self.assertRaises(ScreenShotError) as caught:
                with ScreenCapture() as capture:
                    capture.capture_fullscreen()
        self.assertEqual(str(caught.exception), "grab failed")
        self.assertTrue(fake.closed)
        self.assertEqual(fake.close_count, 1)

    def test_cross_thread_use_rejected(self):
        fake = FakeMSS()
        errors: list[Exception] = []
        with patch("capture.screen_capture.mss.MSS", return_value=fake):
            capture = ScreenCapture()
            capture.open()
            try:
                def worker() -> None:
                    try:
                        capture.capture_fullscreen()
                    except Exception as exc:  # noqa: BLE001 - captured for assertion
                        errors.append(exc)

                thread = threading.Thread(target=worker)
                thread.start()
                thread.join(2.0)
                self.assertFalse(thread.is_alive())
                self.assertEqual(len(errors), 1)
                self.assertIsInstance(errors[0], RuntimeError)
            finally:
                capture.close()
        self.assertTrue(fake.closed)


class _FakeMouseEvent:
    def __init__(self, x: float, y: float, button=Qt.MouseButton.LeftButton):
        self._position = QPointF(x, y)
        self._button = button

    def position(self) -> QPointF:
        return self._position

    def button(self):
        return self._button

    def accept(self) -> None:
        pass


class RegionSelectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _make_selector(
        self,
        physical: tuple[int, int] = (1920, 1200),
        logical: tuple[int, int] = (1536, 960),
        monitor_left: int = 0,
        monitor_top: int = 0,
    ):
        screenshot = Image.new("RGB", physical, (30, 40, 50))
        selector = RegionSelector(
            screenshot,
            QRect(0, 0, logical[0], logical[1]),
            monitor_left=monitor_left,
            monitor_top=monitor_top,
        )
        completed: list[CaptureRegion] = []
        cancelled: list[bool] = []
        selector.selection_completed.connect(completed.append)
        selector.selection_cancelled.connect(lambda: cancelled.append(True))
        return selector, completed, cancelled

    def test_selection_at_125_percent_scaling(self):
        selector, completed, cancelled = self._make_selector()
        selector.mousePressEvent(_FakeMouseEvent(100, 40))
        selector.mouseMoveEvent(_FakeMouseEvent(150, 60))
        selector.mouseReleaseEvent(_FakeMouseEvent(200, 80))

        expected = CaptureRegion(125, 50, 125, 50)
        self.assertEqual(completed, [expected])
        self.assertEqual(selector.selected_region, expected)
        self.assertEqual(cancelled, [])
        selector.deleteLater()

    def test_selection_with_monitor_offset(self):
        selector, completed, _ = self._make_selector(
            monitor_left=-1920, monitor_top=100
        )
        selector.mousePressEvent(_FakeMouseEvent(100, 40))
        selector.mouseReleaseEvent(_FakeMouseEvent(200, 80))
        self.assertEqual(completed, [CaptureRegion(-1795, 150, 125, 50)])
        selector.deleteLater()

    def test_single_click_does_not_produce_region(self):
        selector, completed, cancelled = self._make_selector()
        selector.mousePressEvent(_FakeMouseEvent(300, 300))
        selector.mouseReleaseEvent(_FakeMouseEvent(300, 300))
        self.assertEqual(completed, [])
        self.assertEqual(cancelled, [])
        self.assertIsNone(selector.selected_region)
        selector.deleteLater()

    def test_selection_below_minimum_rejected_and_retry_allowed(self):
        selector, completed, cancelled = self._make_selector(
            physical=(100, 100), logical=(100, 100)
        )
        selector.mousePressEvent(_FakeMouseEvent(10, 10))
        selector.mouseReleaseEvent(_FakeMouseEvent(14, 14))  # 4x4 physical
        self.assertEqual(completed, [])
        self.assertEqual(cancelled, [])
        self.assertIsNone(selector.selected_region)

        selector.mousePressEvent(_FakeMouseEvent(10, 10))
        selector.mouseReleaseEvent(_FakeMouseEvent(15, 15))  # 5x5 physical
        self.assertEqual(completed, [CaptureRegion(10, 10, 5, 5)])
        selector.deleteLater()

    def test_escape_cancels(self):
        selector, completed, cancelled = self._make_selector()
        event = QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        )
        selector.keyPressEvent(event)
        self.assertEqual(cancelled, [True])
        self.assertEqual(completed, [])
        self.assertIsNone(selector.selected_region)
        selector.deleteLater()

    def test_minimum_selection_helper(self):
        self.assertEqual(MIN_SELECTION_SIZE, 5)
        self.assertFalse(is_valid_selection(None))
        self.assertFalse(is_valid_selection(CaptureRegion(0, 0, 4, 5)))
        self.assertFalse(is_valid_selection(CaptureRegion(0, 0, 5, 4)))
        self.assertTrue(is_valid_selection(CaptureRegion(0, 0, 5, 5)))
        self.assertTrue(is_valid_selection(CaptureRegion(-10, -10, 6, 6)))


class FakeControllerCapture:
    def __init__(self, hook=None) -> None:
        self.hook = hook
        self.calls: list[object] = []
        self.region_calls: list[CaptureRegion] = []
        self.entered_thread: int | None = None
        self.exit_thread: int | None = None
        self.closed = False

    def __enter__(self):
        self.entered_thread = threading.get_ident()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.exit_thread = threading.get_ident()
        self.closed = True
        return False

    def capture_fullscreen(self) -> Image.Image:
        self.calls.append("fullscreen")
        if self.hook is not None:
            self.hook(self)
        return Image.new("RGB", (4, 4), (1, 2, 3))

    def capture_region(self, region: CaptureRegion) -> Image.Image:
        self.calls.append("region")
        self.region_calls.append(region)
        if self.hook is not None:
            self.hook(self)
        return Image.new("RGB", (region.width, region.height), (4, 5, 6))


def make_capture_factory(hook=None):
    instances: list[FakeControllerCapture] = []
    factory_threads: list[int] = []

    def factory() -> FakeControllerCapture:
        factory_threads.append(threading.get_ident())
        capture = FakeControllerCapture(hook=hook)
        instances.append(capture)
        return capture

    return factory, instances, factory_threads


class CaptureControllerTests(unittest.TestCase):
    def test_one_shot_runs_async_and_cleans_up_in_worker_thread(self):
        entered = threading.Event()
        release = threading.Event()

        def hook(cap: FakeControllerCapture) -> None:
            entered.set()
            release.wait(2.0)

        factory, instances, factory_threads = make_capture_factory(hook)
        frames: list[Image.Image] = []
        errors: list[Exception] = []
        frame_event = threading.Event()

        def on_frame(image: Image.Image) -> None:
            frames.append(image)
            frame_event.set()

        controller = CaptureController(
            on_frame=on_frame, on_error=errors.append, capture_factory=factory
        )
        main_thread = threading.get_ident()
        controller.capture_once()
        self.assertTrue(entered.wait(2.0))  # capture_once returned while worker blocked
        release.set()
        self.assertTrue(frame_event.wait(2.0))
        controller.stop()

        self.assertEqual(errors, [])
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].mode, "RGB")
        self.assertEqual(len(instances), 1)
        capture = instances[0]
        self.assertEqual(capture.calls, ["fullscreen"])
        self.assertTrue(capture.closed)
        self.assertNotEqual(capture.entered_thread, main_thread)
        self.assertEqual(capture.entered_thread, capture.exit_thread)
        self.assertEqual(factory_threads, [capture.entered_thread])
        self.assertEqual(controller.state, CaptureState.STOPPED)

    def test_one_shot_region_capture(self):
        factory, instances, _ = make_capture_factory()
        frame_event = threading.Event()
        controller = CaptureController(
            on_frame=lambda image: frame_event.set(), capture_factory=factory
        )
        region = CaptureRegion(-10, 20, 30, 40)
        controller.capture_once(region)
        self.assertTrue(frame_event.wait(2.0))
        controller.stop()
        self.assertEqual(instances[0].region_calls, [region])
        self.assertEqual(instances[0].calls, ["region"])

    def test_periodic_capture_respects_interval(self):
        interval = 0.05
        lock = threading.Lock()
        times: list[float] = []
        reached_three = threading.Event()

        def on_frame(_image: Image.Image) -> None:
            with lock:
                times.append(time.monotonic())
                count = len(times)
            if count >= 3:
                reached_three.set()

        factory, instances, _ = make_capture_factory()
        controller = CaptureController(on_frame=on_frame, capture_factory=factory)
        controller.start_periodic(interval)
        try:
            self.assertTrue(reached_three.wait(2.0))
        finally:
            controller.stop()

        self.assertGreaterEqual(len(times), 3)
        for earlier, later in zip(times[:2], times[1:3]):
            self.assertGreaterEqual(later - earlier, interval * 0.8)
        self.assertTrue(instances[0].closed)

    def test_pause_stops_captures_and_resume_continues(self):
        interval = 0.02
        holder: dict[str, CaptureController] = {}
        count = 0
        count_lock = threading.Lock()
        first_frame = threading.Event()
        second_frame = threading.Event()

        def on_frame(_image: Image.Image) -> None:
            nonlocal count
            with count_lock:
                count += 1
                current = count
            if current == 1:
                holder["controller"].pause()
                first_frame.set()
            elif current >= 2:
                second_frame.set()

        factory, instances, _ = make_capture_factory()
        controller = CaptureController(on_frame=on_frame, capture_factory=factory)
        holder["controller"] = controller
        controller.start_periodic(interval)
        try:
            self.assertTrue(first_frame.wait(2.0))
            self.assertEqual(controller.state, CaptureState.PAUSED)
            with count_lock:
                paused_count = count

            # Several intervals must pass without another capture while paused.
            time.sleep(0.08)
            with count_lock:
                self.assertEqual(count, paused_count)

            controller.resume()
            self.assertTrue(second_frame.wait(2.0))
            with count_lock:
                self.assertGreater(count, paused_count)
        finally:
            controller.stop()

        self.assertTrue(instances[0].closed)

    def test_stop_exits_promptly_while_paused(self):
        interval = 10.0
        first_frame = threading.Event()
        holder: dict[str, CaptureController] = {}

        def on_frame(_image: Image.Image) -> None:
            holder["controller"].pause()
            first_frame.set()

        factory, instances, _ = make_capture_factory()
        controller = CaptureController(on_frame=on_frame, capture_factory=factory)
        holder["controller"] = controller
        controller.start_periodic(interval)
        self.assertTrue(first_frame.wait(2.0))
        self.assertEqual(controller.state, CaptureState.PAUSED)
        started = time.monotonic()
        controller.stop()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 2.0)
        self.assertFalse(controller.is_running)
        self.assertTrue(instances[0].closed)
        self.assertEqual(instances[0].entered_thread, instances[0].exit_thread)

    def test_stop_exits_promptly_during_long_interval(self):
        interval = 10.0
        first_frame = threading.Event()
        factory, instances, _ = make_capture_factory()
        controller = CaptureController(
            on_frame=lambda image: first_frame.set(), capture_factory=factory
        )
        controller.start_periodic(interval)
        self.assertTrue(first_frame.wait(2.0))
        started = time.monotonic()
        controller.stop()
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertFalse(controller.is_running)
        self.assertTrue(instances[0].closed)

    def test_invalid_intervals_rejected(self):
        factory, instances, _ = make_capture_factory()
        controller = CaptureController(capture_factory=factory)
        for bad in (0, -1, -0.01, float("nan"), float("inf"), float("-inf")):
            with self.subTest(interval=bad):
                with self.assertRaises(ValueError):
                    controller.start_periodic(bad)
        for bad_type in ("0.1", None, True):
            with self.subTest(interval=bad_type):
                with self.assertRaises(TypeError):
                    controller.start_periodic(bad_type)  # type: ignore[arg-type]
        self.assertEqual(instances, [])
        self.assertEqual(controller.state, CaptureState.IDLE)

    def test_worker_exception_is_reported_and_resources_closed(self):
        def hook(_cap: FakeControllerCapture) -> None:
            raise ScreenShotError("capture failed")

        factory, instances, _ = make_capture_factory(hook)
        errors: list[Exception] = []
        error_event = threading.Event()
        frames: list[Image.Image] = []

        def on_error(exc: Exception) -> None:
            errors.append(exc)
            error_event.set()

        controller = CaptureController(
            on_frame=frames.append,
            on_error=on_error,
            capture_factory=factory,
        )
        controller.capture_once()
        self.assertTrue(error_event.wait(2.0))
        controller.stop()

        self.assertEqual(frames, [])
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ScreenShotError)
        self.assertEqual(str(errors[0]), "capture failed")
        self.assertIs(controller.last_error, errors[0])
        self.assertEqual(controller.state, CaptureState.ERROR)
        self.assertTrue(instances[0].closed)
        self.assertEqual(instances[0].entered_thread, instances[0].exit_thread)

    def test_periodic_worker_exception_stops_loop(self):
        def hook(cap: FakeControllerCapture) -> None:
            if len(cap.calls) >= 2:
                raise ScreenShotError("second capture failed")

        factory, instances, _ = make_capture_factory(hook)
        first_frame = threading.Event()
        error_event = threading.Event()
        errors: list[Exception] = []

        def on_frame(_image: Image.Image) -> None:
            first_frame.set()

        def on_error(exc: Exception) -> None:
            errors.append(exc)
            error_event.set()

        controller = CaptureController(
            on_frame=on_frame,
            on_error=on_error,
            capture_factory=factory,
        )
        controller.start_periodic(0.02)
        self.assertTrue(first_frame.wait(2.0))
        self.assertTrue(error_event.wait(2.0))
        controller.stop()

        self.assertEqual(len(errors), 1)
        self.assertEqual(controller.state, CaptureState.ERROR)
        self.assertTrue(instances[0].closed)
        self.assertEqual(len(instances[0].calls), 2)

    def test_slow_capture_does_not_accumulate_backlog(self):
        interval = 0.02
        entered = threading.Event()
        release = threading.Event()
        second_frame = threading.Event()
        count = 0
        lock = threading.Lock()

        def hook(cap: FakeControllerCapture) -> None:
            if len(cap.calls) == 1:
                entered.set()
                release.wait(2.0)

        def on_frame(_image: Image.Image) -> None:
            nonlocal count
            with lock:
                count += 1
                if count >= 2:
                    second_frame.set()

        factory, instances, _ = make_capture_factory(hook)
        controller = CaptureController(on_frame=on_frame, capture_factory=factory)
        controller.start_periodic(interval)
        try:
            self.assertTrue(entered.wait(2.0))
            # While the first capture is slow, no extra captures pile up.
            time.sleep(0.06)
            self.assertEqual(len(instances[0].calls), 1)

            release.set()
            self.assertTrue(second_frame.wait(2.0))
        finally:
            controller.stop()

        with lock:
            self.assertGreaterEqual(count, 2)
        self.assertLessEqual(len(instances[0].calls), 3)
        self.assertTrue(instances[0].closed)

    def test_default_screen_capture_runs_in_worker_thread(self):
        created: list[FakeMSS] = []

        def make_mss() -> FakeMSS:
            fake = FakeMSS()
            created.append(fake)
            return fake

        frame_event = threading.Event()
        main_thread = threading.get_ident()
        with patch("capture.screen_capture.mss.MSS", side_effect=make_mss):
            controller = CaptureController(on_frame=lambda image: frame_event.set())
            controller.capture_once()
            self.assertTrue(frame_event.wait(2.0))
            controller.stop()

        self.assertEqual(len(created), 1)
        fake = created[0]
        self.assertTrue(fake.closed)
        self.assertNotEqual(fake.init_thread, main_thread)
        self.assertEqual(fake.init_thread, fake.grab_thread)
        self.assertEqual(fake.init_thread, fake.close_thread)

    def test_cannot_start_while_running(self):
        entered = threading.Event()
        release = threading.Event()

        def hook(_cap: FakeControllerCapture) -> None:
            entered.set()
            release.wait(2.0)

        factory, _, _ = make_capture_factory(hook)
        controller = CaptureController(capture_factory=factory)
        controller.capture_once()
        try:
            self.assertTrue(entered.wait(2.0))
            with self.assertRaises(RuntimeError):
                controller.start_periodic(0.1)
        finally:
            release.set()
            controller.stop()


if __name__ == "__main__":
    unittest.main()
