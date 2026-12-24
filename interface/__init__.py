"""PySide6 desktop UI components: Dashboard, TranslationOverlay, and Hotkeys."""

from .dashboard import DashboardWindow
from .hotkeys import HotkeyManager
from .overlay import TranslationOverlay

__all__ = [
    "DashboardWindow",
    "HotkeyManager",
    "TranslationOverlay",
]
