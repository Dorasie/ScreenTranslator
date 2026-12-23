"""Independent English OCR module with no capture, Qt, or translation imports."""

from .ocr_engine import OcrEngine, OcrError, OcrLine, OcrResult

__all__ = [
    "OcrEngine",
    "OcrError",
    "OcrLine",
    "OcrResult",
]
