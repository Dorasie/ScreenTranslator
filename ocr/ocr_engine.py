"""English OCR engine backed by the installed RapidOCR package.

The module accepts RGB Pillow images and returns immutable Python results. It
does not capture screens, save images, or depend on translation providers.
"""

from __future__ import annotations

import hashlib
import math
import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from numbers import Real
from pathlib import Path
from typing import Any, TypeAlias

import rapidocr
from PIL import Image
from rapidocr import RapidOCR

__all__ = [
    "OcrEngine",
    "OcrError",
    "OcrLine",
    "OcrResult",
]

Point: TypeAlias = tuple[float, float]
Box: TypeAlias = tuple[Point, Point, Point, Point]

_MODELS_DIR = Path(rapidocr.__file__).resolve().parent / "models"
_MODEL_SPECS = (
    (
        "Det.model_path",
        "PP-OCRv6_det_small.onnx",
        "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    ),
    (
        "Cls.model_path",
        "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    ),
    (
        "Rec.model_path",
        "PP-OCRv6_rec_small.onnx",
        "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    ),
)


class OcrError(RuntimeError):
    """Raised when OCR initialization, inference, or output parsing fails."""


@dataclass(frozen=True)
class OcrLine:
    """One recognized text line in input-image pixel coordinates."""

    text: str
    confidence: float
    box: Box


@dataclass(frozen=True)
class OcrResult:
    """Immutable OCR result for one input image."""

    lines: tuple[OcrLine, ...]
    image_size: tuple[int, int]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_model_paths() -> dict[str, str]:
    """Validate bundled RapidOCR models and return explicit parameter paths.

    Passing explicit model paths prevents RapidOCR from selecting its
    model-directory branch, which attempts to download missing models.
    """
    paths: dict[str, str] = {}
    for param_name, filename, expected_sha256 in _MODEL_SPECS:
        path = _MODELS_DIR / filename
        if not path.is_file():
            raise OcrError(f"Required OCR model file is missing: {path}")
        try:
            actual_sha256 = _sha256_file(path)
        except OSError as exc:
            raise OcrError(f"Could not read OCR model file: {path}") from exc
        if actual_sha256 != expected_sha256:
            raise OcrError(f"OCR model file failed integrity check: {path}")
        paths[param_name] = str(path)
    return paths


def _validate_image(image: Any) -> tuple[int, int]:
    if not isinstance(image, Image.Image):
        raise TypeError("image must be a PIL.Image.Image")
    if image.mode != "RGB":
        raise ValueError("image must be an RGB PIL.Image.Image")

    size = image.size
    if not isinstance(size, tuple) or len(size) != 2:
        raise ValueError("image size must be a (width, height) pair")
    width, height = size
    if (
        isinstance(width, bool)
        or not isinstance(width, int)
        or isinstance(height, bool)
        or not isinstance(height, int)
    ):
        raise ValueError("image dimensions must be integers")
    if width <= 0 or height <= 0:
        raise ValueError("image dimensions must be positive")

    try:
        image.load()
    except (OSError, ValueError) as exc:
        raise ValueError("image is closed or cannot be loaded") from exc
    return width, height


def _as_tuple(value: Any, name: str) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes, bytearray, Mapping)):
        raise OcrError(f"OCR output {name} must be a sequence")
    try:
        return tuple(value)
    except TypeError as exc:
        raise OcrError(f"OCR output {name} must be a sequence") from exc


def _coerce_confidence(value: Any, index: int) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise OcrError(f"OCR confidence at index {index} must be a real number")
    confidence = float(value)
    if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
        raise OcrError(
            f"OCR confidence at index {index} must be finite and between 0 and 1"
        )
    return confidence


def _coerce_box(value: Any, index: int) -> Box:
    if isinstance(value, (str, bytes, bytearray, Mapping)):
        raise OcrError(f"OCR box at index {index} must contain four points")
    try:
        raw_points = tuple(value)
    except TypeError as exc:
        raise OcrError(f"OCR box at index {index} must contain four points") from exc
    if len(raw_points) != 4:
        raise OcrError(f"OCR box at index {index} must contain four points")

    points: list[Point] = []
    for raw_point in raw_points:
        if isinstance(raw_point, (str, bytes, bytearray, Mapping)):
            raise OcrError(f"OCR box point at index {index} must contain two values")
        try:
            coordinates = tuple(raw_point)
        except TypeError as exc:
            raise OcrError(
                f"OCR box point at index {index} must contain two values"
            ) from exc
        if len(coordinates) != 2:
            raise OcrError(f"OCR box point at index {index} must contain two values")

        x, y = coordinates
        if (
            isinstance(x, bool)
            or not isinstance(x, Real)
            or isinstance(y, bool)
            or not isinstance(y, Real)
        ):
            raise OcrError(
                f"OCR box coordinates at index {index} must be real numbers"
            )
        point_x, point_y = float(x), float(y)
        if not (math.isfinite(point_x) and math.isfinite(point_y)):
            raise OcrError(f"OCR box coordinates at index {index} must be finite")
        points.append((point_x, point_y))

    return (points[0], points[1], points[2], points[3])


def _convert_output(
    raw: Any, image_size: tuple[int, int], min_confidence: float
) -> OcrResult:
    try:
        raw_txts = raw.txts
        raw_scores = raw.scores
        raw_boxes = raw.boxes
    except AttributeError as exc:
        raise OcrError("OCR backend returned malformed output") from exc

    sequences: list[tuple[Any, ...]] = []
    for name, value in (
        ("txts", raw_txts),
        ("scores", raw_scores),
        ("boxes", raw_boxes),
    ):
        sequences.append(() if value is None else _as_tuple(value, name))
    txts, scores, boxes = sequences
    count = len(txts)
    if len(scores) != count or len(boxes) != count:
        raise OcrError("OCR output fields must have matching lengths")
    if count == 0:
        return OcrResult(lines=(), image_size=image_size)

    lines: list[OcrLine] = []
    for index in range(count):
        text = txts[index]
        if not isinstance(text, str):
            raise OcrError(f"OCR text at index {index} must be a string")
        confidence = _coerce_confidence(scores[index], index)
        box = _coerce_box(boxes[index], index)

        cleaned_text = text.strip()
        if not cleaned_text or confidence < min_confidence:
            continue
        lines.append(OcrLine(text=cleaned_text, confidence=confidence, box=box))

    return OcrResult(lines=tuple(lines), image_size=image_size)


class OcrEngine:
    """Reusable, serialized OCR engine for RGB Pillow images."""

    def __init__(
        self, min_confidence: float = 0.5, num_threads: int = 4
    ) -> None:
        if isinstance(min_confidence, bool) or not isinstance(
            min_confidence, (int, float)
        ):
            raise TypeError("min_confidence must be a real number")
        confidence = float(min_confidence)
        if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
            raise ValueError("min_confidence must be finite and between 0 and 1")

        if isinstance(num_threads, bool) or not isinstance(num_threads, int):
            raise TypeError("num_threads must be an integer")
        cpu_count = os.cpu_count() or 1
        if not 1 <= num_threads <= cpu_count:
            raise ValueError(f"num_threads must be between 1 and {cpu_count}")

        model_paths = _resolve_model_paths()
        params = {
            "Global.text_score": confidence,
            "Global.log_level": "warning",
            "EngineConfig.onnxruntime.intra_op_num_threads": num_threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "EngineConfig.onnxruntime.use_cuda": False,
            "EngineConfig.onnxruntime.use_dml": False,
            "EngineConfig.onnxruntime.use_cann": False,
            "EngineConfig.onnxruntime.use_coreml": False,
            "Det.model_path": model_paths["Det.model_path"],
            "Cls.model_path": model_paths["Cls.model_path"],
            "Rec.model_path": model_paths["Rec.model_path"],
        }
        self._min_confidence = confidence
        self._num_threads = num_threads
        self._lock = threading.Lock()
        try:
            self._rapidocr = RapidOCR(params=params)
        except Exception as exc:
            raise OcrError("Failed to initialize RapidOCR") from exc

    def recognize(self, image: Image.Image) -> OcrResult:
        """Recognize English text in an RGB Pillow image.

        The source image is passed directly to RapidOCR, which converts RGB to
        BGR internally for PIL inputs. Results contain only immutable Python
        values and do not retain the image or backend output objects.
        """
        image_size = _validate_image(image)
        with self._lock:
            try:
                raw = self._rapidocr(image)
            except Exception as exc:
                raise OcrError("OCR inference failed") from exc
            try:
                return _convert_output(raw, image_size, self._min_confidence)
            except OcrError:
                raise
            except Exception as exc:
                raise OcrError("Malformed OCR backend output") from exc
