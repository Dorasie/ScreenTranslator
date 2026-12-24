"""Windows global hotkey registration using user32.RegisterHotKey."""

from __future__ import annotations

import ctypes
import os
from collections.abc import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

__all__ = ["HotkeyManager", "parse_hotkey"]

_WM_HOTKEY = 0x0312
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000

_SPECIAL_KEYS = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "RETURN": 0x0D,
    "ENTER": 0x0D,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Parse a hotkey string like 'Ctrl+Alt+S' into (modifiers, vk_code)."""
    parts = [p.strip().upper() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError("Hotkey cannot be empty")
    mods = _MOD_NOREPEAT
    key_part: str | None = None
    for part in parts:
        if part in ("CTRL", "CONTROL"):
            mods |= _MOD_CONTROL
        elif part == "ALT":
            mods |= _MOD_ALT
        elif part == "SHIFT":
            mods |= _MOD_SHIFT
        elif part in ("WIN", "META", "SUPER"):
            mods |= _MOD_WIN
        elif key_part is None:
            key_part = part
        else:
            raise ValueError(f"Multiple main keys in hotkey: {spec!r}")
    if key_part is None:
        raise ValueError(f"Missing key in hotkey: {spec!r}")
    if len(key_part) == 1 and ("A" <= key_part <= "Z" or "0" <= key_part <= "9"):
        vk = ord(key_part)
    elif key_part in _SPECIAL_KEYS:
        vk = _SPECIAL_KEYS[key_part]
    else:
        raise ValueError(f"Unsupported hotkey key: {key_part!r}")
    return mods, vk


class _WinHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey_id: Callable[[int], None]) -> None:
        super().__init__()
        self._on_hotkey_id = on_hotkey_id

    def nativeEventFilter(self, event_type, message):  # type: ignore[override]
        if os.name == "nt" and event_type in (b"windows_generic_MSG", "windows_generic_MSG"):
            try:
                from ctypes import wintypes

                msg = wintypes.MSG.from_address(int(message))
                if msg.message == _WM_HOTKEY:
                    self._on_hotkey_id(int(msg.wParam))
                    return True, 0
            except Exception:
                pass
        return False, 0


class HotkeyManager(QObject):
    """Registers global hotkeys on Windows and reports failures gracefully."""

    hotkey_triggered = Signal(str)
    registration_failed = Signal(str, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._registered: dict[int, tuple[str, Callable[[], None]]] = {}
        self._next_id = 1
        self._filter = _WinHotkeyFilter(self._dispatch)
        self._installed = False

    def install(self, app) -> None:
        if not self._installed and app is not None:
            app.installNativeEventFilter(self._filter)
            self._installed = True

    def register_all(self, bindings: dict[str, tuple[str, Callable[[], None]]]) -> list[str]:
        """Unregister existing hotkeys and register new ones; returns error messages."""
        self.unregister_all()
        errors: list[str] = []
        if os.name != "nt":
            return ["Global hotkeys are only supported on Windows."]

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        for name, (spec, callback) in bindings.items():
            if not spec.strip():
                continue
            try:
                mods, vk = parse_hotkey(spec)
            except ValueError as exc:
                msg = f"{name} ({spec}): {exc}"
                errors.append(msg)
                self.registration_failed.emit(name, msg)
                continue

            hotkey_id = self._next_id
            self._next_id += 1
            if not user32.RegisterHotKey(None, hotkey_id, mods, vk):
                err = ctypes.get_last_error()
                msg = f"{name} ({spec}): RegisterHotKey failed (code {err})"
                errors.append(msg)
                self.registration_failed.emit(name, msg)
                continue
            self._registered[hotkey_id] = (name, callback)
        return errors

    def unregister_all(self) -> None:
        if os.name == "nt" and self._registered:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            for hotkey_id in list(self._registered):
                user32.UnregisterHotKey(None, hotkey_id)
        self._registered.clear()

    def _dispatch(self, hotkey_id: int) -> None:
        entry = self._registered.get(hotkey_id)
        if entry is not None:
            name, callback = entry
            self.hotkey_triggered.emit(name)
            callback()
