"""Focused UI, settings, overlay, and hotkey tests for Milestone 4."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from config import AppSettings, load_settings, save_settings
from interface.dashboard import DashboardWindow
from interface.hotkeys import HotkeyManager, parse_hotkey
from interface.overlay import TranslationOverlay
from runtime import RuntimeConfig, RuntimeState, TranslationOutput


class FakeRuntime(QObject):
    translation_ready = Signal(object)
    capture_started = Signal()
    capture_stopped = Signal()
    processing_started = Signal()
    processing_completed = Signal(str)
    paused = Signal()
    resumed = Signal()
    empty_ocr = Signal()
    ocr_error = Signal(str)
    translation_error = Signal(str)
    runtime_error = Signal(str)
    status_updated = Signal(object)

    def __init__(self, config: RuntimeConfig) -> None:
        super().__init__()
        self.config = config
        self.state = RuntimeState.IDLE
        self.start_calls = 0
        self.stop_calls = 0
        self.shutdown_calls = 0

    def start(self, *, region=None, interval=None) -> None:
        self.start_calls += 1
        self.state = RuntimeState.RUNNING
        self.capture_started.emit()

    def pause(self) -> None:
        self.state = RuntimeState.PAUSED
        self.paused.emit()

    def resume(self) -> None:
        self.state = RuntimeState.RUNNING
        self.resumed.emit()

    def stop(self) -> None:
        self.stop_calls += 1
        self.state = RuntimeState.STOPPED
        self.capture_stopped.emit()

    def shutdown(self) -> None:
        self.shutdown_calls += 1
        self.state = RuntimeState.SHUTDOWN


class DesktopAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_settings_persistence_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            settings = AppSettings(
                capture_mode="region",
                capture_interval=2.0,
                region_left=10,
                region_top=20,
                region_width=300,
                region_height=100,
                primary_provider="ollama",
                ollama_model="gemma3:4b",
                overlay_opacity=0.75,
            )
            save_settings(settings, path)
            loaded = load_settings(path)
            self.assertEqual(loaded.capture_mode, "region")
            self.assertEqual(loaded.capture_interval, 2.0)
            self.assertEqual(loaded.selected_region().width, 300)  # type: ignore[union-attr]
            self.assertEqual(loaded.ollama_model, "gemma3:4b")
            self.assertEqual(loaded.overlay_opacity, 0.75)

    def test_overlay_updates_and_visibility(self):
        overlay = TranslationOverlay()
        overlay.set_translation("Hello", "Xin chào")
        self.assertEqual(overlay._translated_label.text(), "Xin chào")
        self.assertEqual(overlay._source_label.text(), "Hello")
        overlay.show()
        self.assertTrue(overlay.isVisible())
        overlay.hide()
        self.assertFalse(overlay.isVisible())
        overlay.close()

    def test_hotkey_parsing_and_graceful_registration_failure(self):
        mods, vk = parse_hotkey("Ctrl+Alt+S")
        self.assertGreater(mods, 0)
        self.assertEqual(vk, ord("S"))
        with self.assertRaises(ValueError):
            parse_hotkey("InvalidKeyName")

        manager = HotkeyManager()
        errors = manager.register_all({"bad": ("InvalidKeyName", lambda: None)})
        self.assertEqual(len(errors), 1)
        manager.unregister_all()

    def test_dashboard_runtime_connection_and_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            created: list[FakeRuntime] = []

            def factory(cfg: RuntimeConfig) -> FakeRuntime:
                rt = FakeRuntime(cfg)
                created.append(rt)
                return rt

            with patch.object(HotkeyManager, "register_all", return_value=[]):
                dashboard = DashboardWindow(
                    AppSettings(hide_dashboard_on_start=True),
                    settings_path=path,
                    runtime_factory=factory,
                )
                dashboard.start_translation()
                self.assertEqual(len(created), 1)
                self.assertEqual(created[0].start_calls, 1)
                self.assertTrue(dashboard._overlay.isVisible())
                self.assertFalse(dashboard.isVisible())

                created[0].translation_ready.emit(
                    TranslationOutput(
                        source_text="Good morning",
                        translated_text="Chào buổi sáng",
                        provider_id="opus_mt",
                        model_name="opus-mt-en-vi-ct2-int8",
                        latency_ms=15.0,
                        from_cache=False,
                        fallback_used=False,
                        status="completed",
                        sequence_id=2,
                    )
                )
                self.app.processEvents()
                self.assertEqual(dashboard._overlay._translated_label.text(), "Chào buổi sáng")

                # Stale sequence_id=1 must be rejected
                created[0].translation_ready.emit(
                    TranslationOutput(
                        source_text="Old text",
                        translated_text="Văn bản cũ",
                        provider_id="opus_mt",
                        model_name="opus-mt-en-vi-ct2-int8",
                        latency_ms=10.0,
                        from_cache=False,
                        fallback_used=False,
                        status="completed",
                        sequence_id=1,
                    )
                )
                self.app.processEvents()
                self.assertEqual(dashboard._overlay._translated_label.text(), "Chào buổi sáng")
                self.assertEqual(dashboard._overlay._source_label.text(), "Good morning")

                dashboard.shutdown_application()
                dashboard.shutdown_application()  # idempotent
                self.assertEqual(created[0].shutdown_calls, 1)
                self.assertTrue(path.is_file())


if __name__ == "__main__":
    unittest.main()
