"""Screen capture primitives and coordinate conversion helpers.

This module is intentionally free of Qt, OCR, translation, and persistence
dependencies. Callers own the lifetime of :class:`ScreenCapture` and must use
it from the thread that opened its MSS instance.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import Any

import mss
from PIL import Image

__all__ = ["CaptureRegion", "ScreenCapture", "logical_rect_to_region"]


@dataclass(frozen=True)
class CaptureRegion:
    """Rectangle in absolute physical virtual-desktop coordinates.

    ``left`` and ``top`` may be negative so the type remains compatible with
    monitors positioned left of or above the primary monitor. Width and height
    must be positive integers.
    """

    left: int
    top: int
    width: int
    height: int

    def __post_init__(self) -> None:
        for field_name in ("left", "top", "width", "height"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{field_name} must be an integer")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("width and height must be positive integers")

    def as_mss_dict(self) -> dict[str, int]:
        """Return the monitor dictionary format expected by MSS."""
        return {
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
        }


def _validate_size(size: tuple[int, int], name: str) -> tuple[int, int]:
    try:
        width, height = size
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a (width, height) pair") from exc
    for label, value in (("width", width), ("height", height)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{name} {label} must be an integer")
        if value <= 0:
            raise ValueError(f"{name} {label} must be positive")
    return width, height


def logical_rect_to_region(
    x: float,
    y: float,
    w: float,
    h: float,
    logical_size: tuple[int, int],
    physical_size: tuple[int, int],
    monitor_left: int = 0,
    monitor_top: int = 0,
) -> CaptureRegion | None:
    """Convert a Qt logical selection into absolute physical MSS coordinates.

    ``x``, ``y``, ``w``, and ``h`` are continuous local logical coordinates in
    the selector widget. The scale is derived from the actual captured image
    size (``physical_size``) and selector logical size, never hard-coded.

    Both corners are converted with the same rounding rule and clamped to the
    captured image bounds. A zero-size, inverted, or fully out-of-bounds
    selection yields ``None``.
    """
    logical_width, logical_height = _validate_size(logical_size, "logical_size")
    physical_width, physical_height = _validate_size(physical_size, "physical_size")

    for name, value in (("x", x), ("y", y), ("w", w), ("h", h)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{name} must be a number")
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite")

    if (
        isinstance(monitor_left, bool)
        or not isinstance(monitor_left, int)
        or isinstance(monitor_top, bool)
        or not isinstance(monitor_top, int)
    ):
        raise TypeError("monitor_left and monitor_top must be integers")

    if w <= 0 or h <= 0:
        return None

    scale_x = physical_width / logical_width
    scale_y = physical_height / logical_height

    # Convert both corners rather than x/width independently so rounding does
    # not introduce avoidable off-by-one errors. QRectF widths are continuous
    # edge differences, avoiding Qt's inclusive QRect pixel semantics.
    x1 = round(x * scale_x)
    y1 = round(y * scale_y)
    x2 = round((x + w) * scale_x)
    y2 = round((y + h) * scale_y)

    x1 = max(0, min(x1, physical_width))
    x2 = max(0, min(x2, physical_width))
    y1 = max(0, min(y1, physical_height))
    y2 = max(0, min(y2, physical_height))

    if x2 <= x1 or y2 <= y1:
        return None

    return CaptureRegion(
        left=monitor_left + x1,
        top=monitor_top + y1,
        width=x2 - x1,
        height=y2 - y1,
    )


def _select_primary_monitor(sct: Any) -> dict[str, Any]:
    """Select the primary monitor without assuming ``monitors[1]``."""
    primary = getattr(sct, "primary_monitor", None)
    if isinstance(primary, dict):
        return primary

    monitors = sct.monitors
    for monitor in monitors[1:]:
        if isinstance(monitor, dict) and monitor.get("is_primary") is True:
            return monitor

    if len(monitors) <= 1:
        raise RuntimeError("No monitor is available for capture")
    return monitors[1]


def _screenshot_to_image(screenshot: Any) -> Image.Image:
    width, height = screenshot.size
    # Image.frombytes copies the pixel data into the PIL image, so the result
    # remains valid after the MSS screenshot/MSS instance is closed.
    return Image.frombytes("RGB", (int(width), int(height)), bytes(screenshot.rgb))


class ScreenCapture:
    """Low-level screen capture backed by ``mss.MSS()``.

    An instance is thread-affine: the MSS object is created, used, and closed
    in the same thread. Use it as a context manager or call :meth:`close`
    explicitly. Screenshots are returned in memory only.
    """

    def __init__(self) -> None:
        self._mss: Any | None = None
        self._owner_thread: int | None = None

    def _assert_owner_thread(self) -> None:
        if self._owner_thread is not None and self._owner_thread != threading.get_ident():
            raise RuntimeError(
                "ScreenCapture must be used in the thread that opened its MSS instance"
            )

    def open(self) -> "ScreenCapture":
        """Open the MSS instance in the current thread, if not already open."""
        if self._mss is None:
            sct = mss.MSS()
            self._mss = sct
            self._owner_thread = threading.get_ident()
        else:
            self._assert_owner_thread()
        return self

    def close(self) -> None:
        """Close the MSS instance in its owning thread. Safe to call repeatedly."""
        if self._mss is None:
            return
        self._assert_owner_thread()
        sct = self._mss
        try:
            sct.close()
        finally:
            self._mss = None
            self._owner_thread = None

    def __enter__(self) -> "ScreenCapture":
        return self.open()

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool:
        self.close()
        return False

    def _ensure_open(self) -> Any:
        if self._mss is None:
            self.open()
        else:
            self._assert_owner_thread()
        assert self._mss is not None
        return self._mss

    def capture_fullscreen(self) -> Image.Image:
        """Capture the primary monitor and return an RGB ``PIL.Image``."""
        sct = self._ensure_open()
        monitor = _select_primary_monitor(sct)
        screenshot = sct.grab(monitor)
        return _screenshot_to_image(screenshot)

    def capture_region(self, region: CaptureRegion) -> Image.Image:
        """Capture an absolute physical region and return an RGB ``PIL.Image``."""
        if not isinstance(region, CaptureRegion):
            raise TypeError("region must be a CaptureRegion")
        sct = self._ensure_open()
        screenshot = sct.grab(region.as_mss_dict())
        return _screenshot_to_image(screenshot)
