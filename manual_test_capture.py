"""Temporary manual verification for real primary-monitor capture on Windows.

This script does not save screenshots and does not test GUI region selection.
Run with the project virtual environment Python from the project root.
"""

from __future__ import annotations

import sys

from capture.screen_capture import ScreenCapture

EXPECTED_SIZE = (1920, 1200)
EXPECTED_MODE = "RGB"


def main() -> int:
    try:
        with ScreenCapture() as capture:
            image = capture.capture_fullscreen()
    except Exception as exc:
        print(f"Capture failed: {type(exc).__name__}: {exc}")
        print("RESULT: FAIL")
        return 1

    size_ok = image.size == EXPECTED_SIZE
    mode_ok = image.mode == EXPECTED_MODE
    passed = size_ok and mode_ok

    print(f"Image dimensions: {image.size}")
    print(f"Image mode: {image.mode}")
    print(f"Image type: {type(image).__module__}.{type(image).__name__}")
    print(f"Dimensions match {EXPECTED_SIZE[0]}x{EXPECTED_SIZE[1]}: {'PASS' if size_ok else 'FAIL'}")
    print(f"Mode is {EXPECTED_MODE}: {'PASS' if mode_ok else 'FAIL'}")
    print(f"RESULT: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
