"""Temporary manual verification harness for CaptureController on Windows.

Uses the existing Phase 1 capture implementation without modifying it. Real
primary-monitor capture is exercised for lifecycle tests; worker exception
handling uses a controlled fake capture dependency. Images stay in memory and
nothing is saved to disk.
"""

from __future__ import annotations

import sys
import threading
import time

from PIL import Image

from capture.controller import CaptureController, CaptureState
from capture.screen_capture import ScreenCapture

CAPTURE_TIMEOUT = 5.0
STOP_TIMEOUT = 2.0
PROMPT_STOP_LIMIT = 1.0
PAUSE_OBSERVATION = 1.5
PERIODIC_INTERVAL = 0.5
MIN_PERIODIC_GAP = 0.35
MAX_PERIODIC_GAP = 1.0

_registry_lock = threading.Lock()
_capture_registry: list["TrackingScreenCapture"] = []


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


class TrackingScreenCapture(ScreenCapture):
    """Real ScreenCapture that records open/close calls for cleanup checks."""

    def __init__(self) -> None:
        super().__init__()
        self.open_count = 0
        self.close_count = 0
        self.open_thread: int | None = None
        self.close_thread: int | None = None
        self.closed_event = threading.Event()
        with _registry_lock:
            _capture_registry.append(self)

    def open(self) -> "TrackingScreenCapture":
        self.open_count += 1
        self.open_thread = threading.get_ident()
        return super().open()  # type: ignore[return-value]

    def close(self) -> None:
        if self._mss is not None:
            self.close_count += 1
            self.close_thread = threading.get_ident()
        try:
            super().close()
        finally:
            if self._mss is None and self.open_count > 0:
                self.closed_event.set()


def _real_capture_factory() -> TrackingScreenCapture:
    return TrackingScreenCapture()


def _ensure_stopped(controller: CaptureController) -> None:
    """Best-effort cleanup so one failed check does not leak a worker."""
    try:
        if controller.is_running:
            controller.stop(timeout=STOP_TIMEOUT)
    except Exception:
        pass


def test_one_shot_capture() -> list[str]:
    main_thread = threading.get_ident()
    done = threading.Event()
    errors: list[Exception] = []
    frame_info: dict[str, object] = {}
    callback_threads: list[int] = []

    def on_frame(image: Image.Image) -> None:
        callback_threads.append(threading.get_ident())
        frame_info["type"] = f"{type(image).__module__}.{type(image).__name__}"
        frame_info["is_pil"] = isinstance(image, Image.Image)
        frame_info["mode"] = getattr(image, "mode", None)
        frame_info["size"] = getattr(image, "size", None)
        frame_info["count"] = int(frame_info.get("count", 0)) + 1
        done.set()

    def on_error(exc: Exception) -> None:
        errors.append(exc)
        done.set()

    controller = CaptureController(
        on_frame=on_frame,
        on_error=on_error,
        capture_factory=_real_capture_factory,
    )
    try:
        controller.capture_once()
        require(done.wait(CAPTURE_TIMEOUT), "timed out waiting for one-shot capture")
        controller.stop(timeout=STOP_TIMEOUT)
    finally:
        _ensure_stopped(controller)

    require(not errors, f"unexpected capture errors: {errors!r}")
    require(frame_info.get("count") == 1, f"expected exactly 1 frame, got {frame_info.get('count')}")
    require(frame_info.get("is_pil") is True, f"frame is not a PIL image: {frame_info.get('type')}")
    require(frame_info.get("mode") == "RGB", f"expected RGB mode, got {frame_info.get('mode')!r}")
    size = frame_info.get("size")
    require(
        isinstance(size, tuple)
        and len(size) == 2
        and size[0] > 0
        and size[1] > 0,
        f"invalid image dimensions: {size!r}",
    )
    require(len(callback_threads) == 1, "callback count/thread mismatch")
    require(callback_threads[0] != main_thread, "callback ran on the main thread")
    require(controller.last_error is None, "last_error should be None after success")
    require(controller.state == CaptureState.STOPPED, f"unexpected state: {controller.state}")

    return [
        f"asynchronous callback ran on worker thread: {callback_threads[0] != main_thread}",
        f"frames received: {frame_info['count']}",
        f"image: {size[0]}x{size[1]}, mode={frame_info['mode']}, type={frame_info['type']}",
        f"controller state after join: {controller.state.value}",
    ]


def test_periodic_capture() -> list[str]:
    timestamps: list[float] = []
    lock = threading.Lock()
    three_frames = threading.Event()
    errors: list[Exception] = []

    def on_frame(_image: Image.Image) -> None:
        with lock:
            timestamps.append(time.monotonic())
            count = len(timestamps)
        if count >= 3:
            three_frames.set()

    controller = CaptureController(
        on_frame=on_frame,
        on_error=errors.append,
        capture_factory=_real_capture_factory,
    )
    try:
        controller.start_periodic(PERIODIC_INTERVAL)
        require(three_frames.wait(CAPTURE_TIMEOUT), "timed out waiting for 3 periodic frames")
        controller.stop(timeout=STOP_TIMEOUT)
    finally:
        _ensure_stopped(controller)

    with lock:
        times = list(timestamps)
    require(not errors, f"unexpected capture errors: {errors!r}")
    require(len(times) >= 3, f"expected at least 3 frames, got {len(times)}")
    gaps = [later - earlier for earlier, later in zip(times, times[1:])]
    for index, gap in enumerate(gaps, start=1):
        require(
            MIN_PERIODIC_GAP <= gap <= MAX_PERIODIC_GAP,
            f"gap {index} was {gap:.3f}s, expected roughly {PERIODIC_INTERVAL:.2f}s",
        )
    require(controller.last_error is None, "last_error should be None after success")
    require(controller.state == CaptureState.STOPPED, f"unexpected state: {controller.state}")

    return [
        f"interval: {PERIODIC_INTERVAL:.2f}s",
        f"frames received: {len(times)}",
        "observed gaps: " + ", ".join(f"{gap:.3f}s" for gap in gaps),
        f"all gaps within [{MIN_PERIODIC_GAP:.2f}s, {MAX_PERIODIC_GAP:.2f}s]",
        f"controller state after join: {controller.state.value}",
    ]


def test_pause() -> list[str]:
    first_frame = threading.Event()
    post_pause_frame = threading.Event()
    lock = threading.Lock()
    count = 0
    monitoring_paused = False
    errors: list[Exception] = []

    def on_frame(_image: Image.Image) -> None:
        nonlocal count
        with lock:
            count += 1
            if monitoring_paused:
                post_pause_frame.set()
        first_frame.set()

    controller = CaptureController(
        on_frame=on_frame,
        on_error=errors.append,
        capture_factory=_real_capture_factory,
    )
    try:
        controller.start_periodic(PERIODIC_INTERVAL)
        require(first_frame.wait(CAPTURE_TIMEOUT), "timed out waiting for first frame")
        controller.pause()
        require(controller.state == CaptureState.PAUSED, f"expected PAUSED, got {controller.state}")

        with lock:
            baseline = count
            monitoring_paused = True
        unexpected = post_pause_frame.wait(PAUSE_OBSERVATION)
        with lock:
            final_count = count
            monitoring_paused = False

        require(
            not unexpected and final_count == baseline,
            f"frame arrived while paused: baseline={baseline}, final={final_count}",
        )
        controller.stop(timeout=STOP_TIMEOUT)
    finally:
        _ensure_stopped(controller)

    require(not errors, f"unexpected capture errors: {errors!r}")
    require(controller.state == CaptureState.STOPPED, f"unexpected state: {controller.state}")

    return [
        f"paused state confirmed: {CaptureState.PAUSED.value}",
        f"no frames arrived during {PAUSE_OBSERVATION:.2f}s observation (frames={final_count})",
        f"controller state after join: {controller.state.value}",
    ]


def test_resume() -> list[str]:
    first_frame = threading.Event()
    resumed_frame = threading.Event()
    lock = threading.Lock()
    count = 0
    phase = "initial"
    errors: list[Exception] = []

    def on_frame(_image: Image.Image) -> None:
        nonlocal count
        with lock:
            count += 1
            waiting_for_resume = phase == "waiting_for_resume"
        if waiting_for_resume:
            resumed_frame.set()
        first_frame.set()

    controller = CaptureController(
        on_frame=on_frame,
        on_error=errors.append,
        capture_factory=_real_capture_factory,
    )
    try:
        controller.start_periodic(PERIODIC_INTERVAL)
        require(first_frame.wait(CAPTURE_TIMEOUT), "timed out waiting for first frame")
        controller.pause()
        require(controller.state == CaptureState.PAUSED, f"expected PAUSED, got {controller.state}")

        with lock:
            baseline = count
            phase = "waiting_for_resume"

        controller.resume()
        require(controller.state == CaptureState.RUNNING, f"expected RUNNING, got {controller.state}")
        require(resumed_frame.wait(CAPTURE_TIMEOUT), "timed out waiting for frame after resume")
        controller.stop(timeout=STOP_TIMEOUT)

        with lock:
            final_count = count
            phase = "done"
    finally:
        _ensure_stopped(controller)

    require(not errors, f"unexpected capture errors: {errors!r}")
    require(final_count > baseline, f"no new frames after resume: before={baseline}, after={final_count}")
    require(controller.state == CaptureState.STOPPED, f"unexpected state: {controller.state}")

    return [
        f"frames before resume: {baseline}",
        f"frames after resume (through stop): {final_count}",
        "new frame arrived after resume: True",
        f"controller state after join: {controller.state.value}",
    ]


def test_stop_while_running() -> list[str]:
    interval = 10.0
    first_frame = threading.Event()
    errors: list[Exception] = []

    def on_frame(_image: Image.Image) -> None:
        first_frame.set()

    controller = CaptureController(
        on_frame=on_frame,
        on_error=errors.append,
        capture_factory=_real_capture_factory,
    )
    try:
        controller.start_periodic(interval)
        require(first_frame.wait(CAPTURE_TIMEOUT), "timed out waiting for first frame")
        require(controller.is_running, "worker should be running before stop")
        require(controller.state == CaptureState.RUNNING, f"expected RUNNING, got {controller.state}")

        started = time.monotonic()
        controller.stop(timeout=STOP_TIMEOUT)
        elapsed = time.monotonic() - started
    finally:
        _ensure_stopped(controller)

    require(not errors, f"unexpected capture errors: {errors!r}")
    require(not controller.is_running, "worker is still running after stop")
    require(controller.state == CaptureState.STOPPED, f"unexpected state: {controller.state}")
    require(
        elapsed < PROMPT_STOP_LIMIT,
        f"stop took {elapsed:.3f}s (limit {PROMPT_STOP_LIMIT:.2f}s)",
    )

    return [
        f"stopped while running with interval={interval:.1f}s",
        f"stop elapsed: {elapsed:.4f}s (prompt limit {PROMPT_STOP_LIMIT:.2f}s)",
        "worker active after stop: False",
        f"controller state after join: {controller.state.value}",
    ]


def test_stop_while_paused() -> list[str]:
    interval = 10.0
    first_frame = threading.Event()
    errors: list[Exception] = []

    def on_frame(_image: Image.Image) -> None:
        first_frame.set()

    controller = CaptureController(
        on_frame=on_frame,
        on_error=errors.append,
        capture_factory=_real_capture_factory,
    )
    try:
        controller.start_periodic(interval)
        require(first_frame.wait(CAPTURE_TIMEOUT), "timed out waiting for first frame")
        controller.pause()
        require(controller.state == CaptureState.PAUSED, f"expected PAUSED, got {controller.state}")

        started = time.monotonic()
        controller.stop(timeout=STOP_TIMEOUT)
        elapsed = time.monotonic() - started
    finally:
        _ensure_stopped(controller)

    require(not errors, f"unexpected capture errors: {errors!r}")
    require(not controller.is_running, "worker is still running after stop")
    require(controller.state == CaptureState.STOPPED, f"unexpected state: {controller.state}")
    require(
        elapsed < PROMPT_STOP_LIMIT,
        f"stop took {elapsed:.3f}s (limit {PROMPT_STOP_LIMIT:.2f}s)",
    )

    return [
        f"stopped while paused with interval={interval:.1f}s",
        f"stop elapsed: {elapsed:.4f}s (prompt limit {PROMPT_STOP_LIMIT:.2f}s)",
        "worker active after stop: False",
        f"controller state after join: {controller.state.value}",
    ]


class FakeCaptureError(RuntimeError):
    """Controlled exception used only by the fake capture dependency."""


class FailingFakeCapture:
    def __init__(self) -> None:
        self.entered = False
        self.closed = False
        self.capture_called = False

    def __enter__(self) -> "FailingFakeCapture":
        self.entered = True
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.closed = True
        return False

    def capture_fullscreen(self) -> Image.Image:
        self.capture_called = True
        raise FakeCaptureError("controlled fake capture failure")


def test_worker_exception_reported() -> list[str]:
    main_thread = threading.get_ident()
    fake = FailingFakeCapture()
    error_event = threading.Event()
    errors: list[Exception] = []
    frames: list[object] = []
    factory_threads: list[int] = []

    def factory() -> FailingFakeCapture:
        factory_threads.append(threading.get_ident())
        return fake

    def on_error(exc: Exception) -> None:
        errors.append(exc)
        error_event.set()

    controller = CaptureController(
        on_frame=frames.append,
        on_error=on_error,
        capture_factory=factory,  # type: ignore[arg-type]
    )
    try:
        controller.capture_once()
        require(error_event.wait(CAPTURE_TIMEOUT), "timed out waiting for error callback")
        controller.stop(timeout=STOP_TIMEOUT)
    finally:
        _ensure_stopped(controller)

    require(not controller.is_running, "worker is still running after error stop")
    require(len(errors) == 1, f"expected 1 error callback, got {len(errors)}")
    require(isinstance(errors[0], FakeCaptureError), f"unexpected error type: {type(errors[0])}")
    require(str(errors[0]) == "controlled fake capture failure", f"unexpected message: {errors[0]}")
    require(controller.last_error is errors[0], "last_error does not reference reported exception")
    require(controller.state == CaptureState.ERROR, f"expected ERROR, got {controller.state}")
    require(not frames, f"unexpected frame callbacks: {len(frames)}")
    require(fake.entered and fake.capture_called and fake.closed, "fake capture lifecycle incomplete")
    require(len(factory_threads) == 1 and factory_threads[0] != main_thread, "fake did not run on worker thread")

    return [
        "real screen capture was not used for this test",
        f"error callback received {type(errors[0]).__name__}: {errors[0]}",
        "last_error matches reported exception: True",
        f"controller state: {controller.state.value}",
        "fake capture context exited/closed: True",
        "frames emitted before failure: 0",
    ]


def test_resource_cleanup() -> list[str]:
    main_thread = threading.get_ident()
    with _registry_lock:
        captures = list(_capture_registry)

    require(captures, "no real ScreenCapture instances were recorded")
    problems: list[str] = []
    for index, capture in enumerate(captures, start=1):
        if capture.open_count != 1:
            problems.append(f"capture {index}: open_count={capture.open_count}")
        if capture.close_count != 1:
            problems.append(f"capture {index}: close_count={capture.close_count}")
        if not capture.closed_event.is_set():
            problems.append(f"capture {index}: close was not completed")
        if capture._mss is not None:
            problems.append(f"capture {index}: underlying MSS still open")
        if capture.open_thread is None or capture.close_thread != capture.open_thread:
            problems.append(
                f"capture {index}: open/close thread mismatch "
                f"({capture.open_thread} vs {capture.close_thread})"
            )
        if capture.open_thread == main_thread:
            problems.append(f"capture {index}: opened on main thread")
    require(not problems, "; ".join(problems))

    active_workers = [
        thread.name
        for thread in threading.enumerate()
        if thread.name == "ScreenCaptureWorker" and thread.is_alive()
    ]
    require(not active_workers, f"worker threads still active: {active_workers}")

    return [
        f"real ScreenCapture resources checked: {len(captures)}",
        "each opened once and closed once in its worker thread: True",
        "each underlying MSS object released (_mss is None): True",
        "active ScreenCaptureWorker threads remaining: 0",
    ]


TESTS = [
    ("1. One-shot async capture (real primary monitor)", test_one_shot_capture),
    ("2. Periodic capture at explicit 0.5s interval (real primary monitor)", test_periodic_capture),
    ("3. Pause prevents additional frames (real primary monitor)", test_pause),
    ("4. Resume continues frames (real primary monitor)", test_resume),
    ("5. Stop promptly while running", test_stop_while_running),
    ("6. Stop promptly while paused", test_stop_while_paused),
    ("7. Worker exception reported via controlled fake", test_worker_exception_reported),
    ("8. Resource cleanup and no remaining worker threads", test_resource_cleanup),
]


def main() -> int:
    print("CaptureController manual verification on Windows")
    print("Real primary-monitor capture; images in memory only; no files saved.\n")

    all_passed = True
    for name, test in TESTS:
        try:
            details = test()
        except Exception as exc:
            all_passed = False
            print(f"[FAIL] {name}")
            print(f"       {type(exc).__name__}: {exc}")
        else:
            print(f"[PASS] {name}")
            for detail in details:
                print(f"       {detail}")

    print()
    print(f"OVERALL RESULT: {'PASS' if all_passed else 'FAIL'}")
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
