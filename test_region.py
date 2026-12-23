
import sys
import time

import mss
from PIL import Image
from rapidocr import RapidOCR

from PySide6.QtCore import Qt, QRect, QPoint
from PySide6.QtGui import QPainter, QColor, QPen, QPixmap, QImage
from PySide6.QtWidgets import QApplication, QWidget


class RegionSelector(QWidget):
    def __init__(self, screenshot):
        super().__init__()

        self.start_point = QPoint()
        self.end_point = QPoint()
        self.selecting = False
        self.selected_rect = None

        # Window settings
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )

        self.setCursor(Qt.CursorShape.CrossCursor)

        # Convert screenshot to QPixmap
        rgb_image = screenshot.convert("RGB")
        data = rgb_image.tobytes()

        qimage = QImage(
            data,
            rgb_image.width,
            rgb_image.height,
            rgb_image.width * 3,
            QImage.Format.Format_RGB888
        ).copy()

        self.background = QPixmap.fromImage(qimage)

        # Match Qt logical screen geometry
        screen = QApplication.primaryScreen()
        self.setGeometry(screen.geometry())

        # Scale screenshot to Qt window size
        self.background = self.background.scaled(
            self.size(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )

    def paintEvent(self, event):
        painter = QPainter(self)

        # Draw screenshot background
        painter.drawPixmap(0, 0, self.background)

        # Dark overlay
        painter.fillRect(
            self.rect(),
            QColor(0, 0, 0, 110)
        )

        # Draw selection rectangle
        if self.selecting:
            rect = QRect(
                self.start_point,
                self.end_point
            ).normalized()

            painter.setPen(
                QPen(QColor(0, 200, 255), 3)
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.start_point = event.position().toPoint()
            self.end_point = self.start_point
            self.selecting = True
            self.update()

    def mouseMoveEvent(self, event):
        if self.selecting:
            self.end_point = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event):
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.selecting
        ):
            self.end_point = event.position().toPoint()

            self.selected_rect = QRect(
                self.start_point,
                self.end_point
            ).normalized()

            QApplication.quit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.selected_rect = None
            QApplication.quit()


def main():
    print("Capturing screen...")

    # Capture primary monitor
    with mss.MSS() as screen:
        monitor = screen.monitors[1]
        screenshot = screen.grab(monitor)

        image = Image.frombytes(
            "RGB",
            screenshot.size,
            screenshot.rgb
        )

    print("Opening region selector...")

    app = QApplication(sys.argv)

    selector = RegionSelector(image)
    selector.show()

    app.exec()

    rect = selector.selected_rect

    if rect is None:
        print("Selection cancelled.")
        return

    # Convert Qt logical coordinates to screenshot pixels
    scale_x = image.width / selector.width()
    scale_y = image.height / selector.height()

    x = round(rect.x() * scale_x)
    y = round(rect.y() * scale_y)
    width = round(rect.width() * scale_x)
    height = round(rect.height() * scale_y)

    # Crop selected region
    cropped = image.crop((
        x,
        y,
        x + width,
        y + height
    ))

    cropped.save("test_region.png")

    print("\n===== REGION INFO =====")
    print(f"Selected coordinates: {x}, {y}")
    print(f"Selected size: {width} x {height}")
    print("Saved: test_region.png")

    # Initialize OCR
    print("\nInitializing OCR...")
    engine = RapidOCR()

    # Run OCR
    print("Running OCR...")
    start = time.perf_counter()

    result = engine(cropped)

    elapsed = time.perf_counter() - start

    print("\n===== OCR RESULT =====")

    if result.txts:
        for i, text in enumerate(result.txts):
            score = result.scores[i]

            print(
                f"{i + 1}. {text} "
                f"(confidence: {score:.2f})"
            )
    else:
        print("No text detected.")

    print(f"\nProcessing time: {elapsed:.3f} seconds")


if __name__ == "__main__":
    main()
