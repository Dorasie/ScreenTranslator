"""Temporary manual verification harness for RegionSelector.

Uses the existing Phase 1 capture module without modifying it. All images
stay in memory; nothing is saved to disk.
"""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from capture.region_selector import RegionSelector
from capture.screen_capture import CaptureRegion, ScreenCapture


def _capture_primary() -> object:
    with ScreenCapture() as capture:
        return capture.capture_fullscreen()


def _capture_region(region: CaptureRegion) -> object:
    with ScreenCapture() as capture:
        return capture.capture_region(region)


def main() -> int:
    app = QApplication(sys.argv)

    screen = app.primaryScreen()
    if screen is None:
        print("No primary Qt screen available.")
        print("RESULT: FAIL")
        return 1

    logical_geometry = screen.geometry()
    print(f"Qt primary screen logical geometry: {logical_geometry.width()}x{logical_geometry.height()}")
    print(f"Qt device pixel ratio: {screen.devicePixelRatio():.3f}")

    try:
        screenshot = _capture_primary()
    except Exception as exc:
        print(f"Primary-monitor capture failed: {type(exc).__name__}: {exc}")
        print("RESULT: FAIL")
        return 1

    print(f"Captured screenshot: {screenshot.width}x{screenshot.height}, mode={screenshot.mode}")

    selector = RegionSelector(
        screenshot,
        logical_geometry,
        monitor_left=0,
        monitor_top=0,
    )

    result: dict[str, object] = {"region": None, "cancelled": False}

    def on_completed(region: CaptureRegion) -> None:
        result["region"] = region
        app.quit()

    def on_cancelled() -> None:
        result["cancelled"] = True
        app.quit()

    selector.selection_completed.connect(on_completed)
    selector.selection_cancelled.connect(on_cancelled)

    print("\nSelector is open.")
    print("- Drag with the left mouse button to select a region.")
    print("- Release the left mouse button to confirm the selection.")
    print("- Press Esc to cancel.")
    print("- A single click without dragging is ignored; try again.")
    print("- A selection smaller than 5x5 physical pixels is rejected; try again.\n")

    selector.show()
    app.exec()

    selector.close()
    app.processEvents()
    del selector

    region = result["region"]
    if not isinstance(region, CaptureRegion):
        print("Selection cancelled or window closed without a selection.")
        print("RESULT: CANCELLED")
        return 0

    print("Selection succeeded:")
    print(f"  Physical left/top: {region.left}, {region.top}")
    print(f"  Physical width/height: {region.width} x {region.height}")

    try:
        cropped = _capture_region(region)
    except Exception as exc:
        print(f"Region capture failed: {type(exc).__name__}: {exc}")
        print("RESULT: FAIL")
        return 1

    print(f"  Captured crop dimensions: {cropped.size[0]} x {cropped.size[1]}")
    print(f"  Captured crop mode: {cropped.mode}")

    expected_size = (region.width, region.height)
    dimensions_match = cropped.size == expected_size
    mode_ok = cropped.mode == "RGB"
    print(f"  Crop size matches CaptureRegion ({expected_size}): {'PASS' if dimensions_match else 'FAIL'}")
    print(f"  Crop mode is RGB: {'PASS' if mode_ok else 'FAIL'}")

    passed = dimensions_match and mode_ok
    print(f"RESULT: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
