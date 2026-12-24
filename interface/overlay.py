"""Floating, non-focus-stealing translation overlay window."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QLabel, QSizeGrip, QVBoxLayout, QWidget

__all__ = ["TranslationOverlay"]


class TranslationOverlay(QWidget):
    """Lightweight transparent/dark floating overlay for Vietnamese translations."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._drag_offset: QPoint | None = None
        self._bg_opacity = 0.85
        self._show_source = True
        self._last_source = ""
        self._last_translated = "Ready for translation..."

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMinimumSize(240, 80)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)

        self._source_label = QLabel("")
        self._source_label.setWordWrap(True)
        self._source_label.setStyleSheet("color: #B0B8C4; background: transparent;")

        self._translated_label = QLabel(self._last_translated)
        self._translated_label.setWordWrap(True)
        self._translated_label.setStyleSheet("color: #FFFFFF; background: transparent;")

        layout.addWidget(self._source_label)
        layout.addWidget(self._translated_label, stretch=1)

        grip = QSizeGrip(self)
        grip.setStyleSheet("background: transparent;")
        layout.addWidget(grip, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)

        self.apply_style(font_size=14, opacity=0.85, alignment="left", show_source=True, always_on_top=True)

    def apply_style(
        self,
        *,
        font_size: int,
        opacity: float,
        alignment: str,
        show_source: bool,
        always_on_top: bool,
    ) -> None:
        self._bg_opacity = max(0.15, min(1.0, float(opacity)))
        self._show_source = bool(show_source)
        self._source_label.setVisible(self._show_source and bool(self._last_source))

        trans_font = QFont("Segoe UI", max(8, int(font_size)))
        trans_font.setBold(True)
        self._translated_label.setFont(trans_font)

        src_font = QFont("Segoe UI", max(8, int(font_size) - 3))
        self._source_label.setFont(src_font)

        align_map = {
            "left": Qt.AlignmentFlag.AlignLeft,
            "center": Qt.AlignmentFlag.AlignHCenter,
            "right": Qt.AlignmentFlag.AlignRight,
        }
        qt_align = align_map.get(alignment, Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignTop
        self._source_label.setAlignment(qt_align)
        self._translated_label.setAlignment(qt_align)

        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(always_on_top))
        if was_visible:
            self.show()
        self.update()

    def set_translation(self, source_text: str, translated_text: str) -> None:
        if (
            source_text == self._last_source
            and translated_text == self._last_translated
        ):
            return
        source_changed = source_text != self._last_source
        translated_changed = translated_text != self._last_translated
        self._last_source = source_text
        self._last_translated = translated_text
        if source_changed:
            self._source_label.setText(source_text)
        should_show_source = self._show_source and bool(source_text)
        if self._source_label.isVisible() != should_show_source:
            self._source_label.setVisible(should_show_source)
        if translated_changed:
            self._translated_label.setText(translated_text)

    def set_status_message(self, message: str) -> None:
        if self._last_source == "" and self._last_translated == message:
            return
        self._last_source = ""
        self._last_translated = message
        if self._source_label.isVisible():
            self._source_label.setVisible(False)
        self._translated_label.setText(message)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        alpha = int(self._bg_opacity * 255)
        painter.setBrush(QColor(18, 22, 28, alpha))
        painter.setPen(QColor(70, 85, 105, min(255, alpha + 30)))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 10, 10)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_offset = None
        event.accept()
