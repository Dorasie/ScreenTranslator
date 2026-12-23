"""Reusable Qt region-selection overlay.

The widget only displays a caller-supplied screenshot and returns/emits a
selection. It does not capture the screen, run OCR, save files, or quit the
application.
"""

from __future__ import annotations

from PIL import Image
from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .screen_capture import CaptureRegion, logical_rect_to_region

MIN_SELECTION_SIZE = 5


def is_valid_selection(region: CaptureRegion | None) -> bool:
    """Return whether a physical selection meets the 5x5 minimum size."""
    return (
        region is not None
        and region.width >= MIN_SELECTION_SIZE
        and region.height >= MIN_SELECTION_SIZE
    )


class RegionSelector(QWidget):
    """Full-screen overlay for selecting a region on a supplied screenshot.

    ``logical_geometry`` is the Qt screen geometry (logical pixels) on which
    the selector is shown. ``monitor_left`` and ``monitor_top`` are the
    physical MSS offsets of that monitor in the virtual desktop.
    """

    selection_completed = Signal(object)
    selection_cancelled = Signal()

    def __init__(
        self,
        screenshot: Image.Image,
        logical_geometry: QRect,
        monitor_left: int = 0,
        monitor_top: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        if not isinstance(screenshot, Image.Image):
            raise TypeError("screenshot must be a PIL.Image.Image")
        if not isinstance(logical_geometry, QRect):
            raise TypeError("logical_geometry must be a QRect")
        if logical_geometry.width() <= 0 or logical_geometry.height() <= 0:
            raise ValueError("logical_geometry must have positive width and height")
        if isinstance(monitor_left, bool) or not isinstance(monitor_left, int):
            raise TypeError("monitor_left must be an integer")
        if isinstance(monitor_top, bool) or not isinstance(monitor_top, int):
            raise TypeError("monitor_top must be an integer")

        self._logical_size = (logical_geometry.width(), logical_geometry.height())
        self._physical_size = (screenshot.width, screenshot.height)
        self._monitor_left = monitor_left
        self._monitor_top = monitor_top

        self._start_point: QPointF | None = None
        self._end_point: QPointF | None = None
        self._selecting = False
        self._finished = False
        self.selected_region: CaptureRegion | None = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        rgb_image = screenshot.convert("RGB")
        data = rgb_image.tobytes()
        qimage = QImage(
            data,
            rgb_image.width,
            rgb_image.height,
            rgb_image.width * 3,
            QImage.Format.Format_RGB888,
        ).copy()
        self._background = QPixmap.fromImage(qimage)

        self.setGeometry(logical_geometry)
        self._background = self._background.scaled(
            self.size(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._background)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 110))

        if (
            self._selecting
            and self._start_point is not None
            and self._end_point is not None
        ):
            rect = QRectF(self._start_point, self._end_point).normalized()
            painter.setPen(QPen(QColor(0, 200, 255), 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def mousePressEvent(self, event) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and not self._finished
        ):
            self._start_point = QPointF(event.position())
            self._end_point = QPointF(event.position())
            self._selecting = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._selecting and not self._finished:
            self._end_point = QPointF(event.position())
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if (
            event.button() != Qt.MouseButton.LeftButton
            or not self._selecting
            or self._finished
        ):
            super().mouseReleaseEvent(event)
            return

        self._end_point = QPointF(event.position())
        self._selecting = False

        region = None
        if self._start_point is not None and self._end_point is not None:
            rect = QRectF(self._start_point, self._end_point).normalized()
            region = logical_rect_to_region(
                rect.x(),
                rect.y(),
                rect.width(),
                rect.height(),
                self._logical_size,
                self._physical_size,
                self._monitor_left,
                self._monitor_top,
            )

        if is_valid_selection(region):
            assert region is not None
            self.selected_region = region
            self._finished = True
            self.selection_completed.emit(region)
            self.close()
            event.accept()
            return

        # Invalid (click without drag, too small, or outside): allow retry.
        self._start_point = None
        self._end_point = None
        self.update()
        event.accept()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        if not self._finished:
            self._finished = True
            self._selecting = False
            self.selected_region = None
            self.selection_cancelled.emit()
        super().closeEvent(event)

    def _cancel(self) -> None:
        if self._finished:
            return
        self._finished = True
        self._selecting = False
        self.selected_region = None
        self.selection_cancelled.emit()
        self.close()
