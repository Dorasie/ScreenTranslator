"""Screen capture core exports.

RegionSelector is intentionally not imported here so the core capture module
stays usable without pulling in Qt.
"""

from .controller import CaptureController, CaptureState
from .screen_capture import CaptureRegion, ScreenCapture, logical_rect_to_region

__all__ = [
    "CaptureController",
    "CaptureRegion",
    "CaptureState",
    "ScreenCapture",
    "logical_rect_to_region",
]
