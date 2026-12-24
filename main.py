"""Application entry point for Screen Translator."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from config import load_settings
from interface import DashboardWindow, HotkeyManager, TranslationOverlay


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Screen Translator")
    app.setQuitOnLastWindowClosed(False)

    settings = load_settings()
    overlay = TranslationOverlay()
    hotkeys = HotkeyManager()
    hotkeys.install(app)

    dashboard = DashboardWindow(
        settings,
        overlay=overlay,
        hotkey_manager=hotkeys,
    )
    app.aboutToQuit.connect(dashboard.shutdown_application)
    dashboard.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
