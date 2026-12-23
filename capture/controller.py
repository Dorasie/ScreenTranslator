"""Minimal Qt-free capture controller for one-shot and periodic capture."""

from __future__ import annotations

import math
import threading
import time
from enum import Enum
from typing import Callable

from PIL import Image

from .screen_capture import CaptureRegion, ScreenCapture

__all__ = ["CaptureController", "CaptureState"]


class CaptureState(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    ERROR = "error"
    STOPPED = "stopped"


FrameCallback = Callable[[Image.Image], None]
ErrorCallback = Callable[[Exception], None]
CaptureFactory = Callable[[], ScreenCapture]


class CaptureController:
    """Own a background capture worker with pause/resume/stop lifecycle.

    Callbacks (``on_frame`` and ``on_error``) are invoked from the worker
    thread. One-shot and periodic captures both run asynchronously; no
    screenshots are queued, so a slow capture never accumulates a backlog.
    """

    def __init__(
        self,
        on_frame: FrameCallback | None = None,
        on_error: ErrorCallback | None = None,
        capture_factory: CaptureFactory | None = None,
    ) -> None:
        if on_frame is not None and not callable(on_frame):
            raise TypeError("on_frame must be callable or None")
        if on_error is not None and not callable(on_error):
            raise TypeError("on_error must be callable or None")
        if capture_factory is not None and not callable(capture_factory):
            raise TypeError("capture_factory must be callable or None")

        self._on_frame = on_frame
        self._on_error = on_error
        self._capture_factory: CaptureFactory = (
            capture_factory if capture_factory is not None else ScreenCapture
        )

        self._condition = threading.Condition()
        self._thread: threading.Thread | None = None
        self._state = CaptureState.IDLE
        self._stop_requested = False
        self._paused = False
        self._last_error: Exception | None = None

    @property
    def state(self) -> CaptureState:
        with self._condition:
            return self._state

    @property
    def last_error(self) -> Exception | None:
        with self._condition:
            return self._last_error

    @property
    def is_running(self) -> bool:
        with self._condition:
            return self._thread is not None and self._thread.is_alive()

    @staticmethod
    def _validate_interval(interval: float) -> float:
        if isinstance(interval, bool) or not isinstance(interval, (int, float)):
            raise TypeError("interval must be a number")
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("interval must be greater than 0")
        return float(interval)

    @staticmethod
    def _validate_region(region: CaptureRegion | None) -> None:
        if region is not None and not isinstance(region, CaptureRegion):
            raise TypeError("region must be a CaptureRegion or None")

    def capture_once(self, region: CaptureRegion | None = None) -> None:
        """Start one asynchronous full/primary or region capture."""
        self._validate_region(region)
        self._start(periodic=False, interval=None, region=region)

    def start_periodic(
        self, interval: float, region: CaptureRegion | None = None
    ) -> None:
        """Start asynchronous periodic capture with an explicit interval."""
        validated_interval = self._validate_interval(interval)
        self._validate_region(region)
        self._start(periodic=True, interval=validated_interval, region=region)

    def _start(
        self,
        periodic: bool,
        interval: float | None,
        region: CaptureRegion | None,
    ) -> None:
        with self._condition:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("A capture worker is already running")
            if self._thread is not None:
                self._thread.join(timeout=0.0)

            self._stop_requested = False
            self._paused = False
            self._last_error = None
            self._state = CaptureState.RUNNING

            thread = threading.Thread(
                target=self._run_worker,
                args=(periodic, interval, region),
                name="ScreenCaptureWorker",
                daemon=True,
            )
            self._thread = thread
            thread.start()

    def pause(self) -> None:
        """Pause periodic capture. No-op if no worker is active."""
        with self._condition:
            if self._thread is None or not self._thread.is_alive():
                return
            if self._state == CaptureState.RUNNING:
                self._paused = True
                self._state = CaptureState.PAUSED
                self._condition.notify_all()

    def resume(self) -> None:
        """Resume a paused worker."""
        with self._condition:
            if self._paused:
                self._paused = False
                if self._state == CaptureState.PAUSED:
                    self._state = CaptureState.RUNNING
                self._condition.notify_all()

    def stop(self, timeout: float | None = 5.0) -> None:
        """Request stop and wait for the worker to finish.

        Works while running or paused. Raises ``RuntimeError`` if the worker
        does not stop within ``timeout`` seconds (or if called from the worker
        thread itself).
        """
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must be non-negative or None")

        with self._condition:
            thread = self._thread
            self._stop_requested = True
            self._paused = False
            self._condition.notify_all()

        if thread is None:
            return
        if thread is threading.current_thread():
            raise RuntimeError("stop() cannot be called from the capture worker thread")

        thread.join(timeout)
        if thread.is_alive():
            raise RuntimeError("Capture worker did not stop within timeout")

        # A subsequent start() may replace _thread while join() runs; do not
        # discard a newer worker. Only clear the worker this call joined.
        with self._condition:
            if self._thread is thread:
                self._thread = None

    def _wait_until_ready(self, next_tick: float) -> tuple[bool, float]:
        """Wait for pause/stop/next tick; return (should_capture, next_tick)."""
        with self._condition:
            while True:
                if self._stop_requested:
                    return False, next_tick
                if self._paused:
                    self._condition.wait_for(
                        lambda: not self._paused or self._stop_requested
                    )
                    if self._stop_requested:
                        return False, next_tick
                    # Do not burst-catch-up ticks missed while paused.
                    next_tick = time.monotonic()
                    continue

                remaining = next_tick - time.monotonic()
                if remaining <= 0:
                    return True, next_tick
                self._condition.wait(timeout=remaining)

    def _capture_image(
        self, capture: ScreenCapture, region: CaptureRegion | None
    ) -> Image.Image:
        if region is None:
            return capture.capture_fullscreen()
        return capture.capture_region(region)

    def _periodic_loop(
        self,
        capture: ScreenCapture,
        interval: float,
        region: CaptureRegion | None,
    ) -> None:
        next_tick = time.monotonic()
        while True:
            should_capture, next_tick = self._wait_until_ready(next_tick)
            if not should_capture:
                return

            image = self._capture_image(capture, region)
            if self._on_frame is not None:
                self._on_frame(image)

            completed = time.monotonic()
            next_tick += interval
            if next_tick < completed:
                # Skip missed ticks instead of accumulating or bursting.
                missed = math.floor((completed - next_tick) / interval) + 1
                next_tick += missed * interval

    def _run_worker(
        self,
        periodic: bool,
        interval: float | None,
        region: CaptureRegion | None,
    ) -> None:
        error: Exception | None = None
        try:
            with self._capture_factory() as capture:
                if periodic:
                    assert interval is not None
                    self._periodic_loop(capture, interval, region)
                else:
                    image = self._capture_image(capture, region)
                    if self._on_frame is not None:
                        self._on_frame(image)
        except Exception as exc:
            error = exc
        finally:
            with self._condition:
                self._last_error = error
                self._paused = False
                self._state = (
                    CaptureState.ERROR if error is not None else CaptureState.STOPPED
                )
                self._condition.notify_all()
            if error is not None and self._on_error is not None:
                self._on_error(error)
