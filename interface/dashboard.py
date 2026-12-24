"""Dark-mode desktop Dashboard for configuring and controlling Screen Translator."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from capture import CaptureRegion, ScreenCapture
from capture.region_selector import RegionSelector
from config import AppSettings, DEFAULT_SETTINGS_PATH, save_settings
from engines.api import CloudApiProvider
from engines.base_provider import TranslationProvider
from engines.llm import OllamaProvider
from resource_manager import ResourceSnapshot
from runtime import BackendRuntime, RuntimeConfig, RuntimeState, TranslationOutput

from .hotkeys import HotkeyManager
from .overlay import TranslationOverlay

__all__ = ["DashboardWindow"]

_DARK_STYLESHEET = """
QMainWindow, QWidget { background-color: #14181F; color: #E6EDF3; font-family: 'Segoe UI'; font-size: 10pt; }
QTabWidget::pane { border: 1px solid #2A3240; border-radius: 6px; padding: 6px; }
QTabBar::tab { background: #1C222D; color: #9FB0C3; padding: 8px 14px; border-top-left-radius: 6px; border-top-right-radius: 6px; }
QTabBar::tab:selected { background: #263040; color: #FFFFFF; font-weight: bold; }
QGroupBox { border: 1px solid #2A3240; border-radius: 6px; margin-top: 10px; padding-top: 10px; font-weight: bold; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #7CC4FF; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit {
    background-color: #1C222D; border: 1px solid #323C4D; border-radius: 4px; padding: 4px 8px; color: #E6EDF3;
}
QPushButton { background-color: #2563EB; color: #FFFFFF; border: none; border-radius: 5px; padding: 7px 14px; font-weight: bold; }
QPushButton:hover { background-color: #1D4ED8; }
QPushButton:disabled { background-color: #2A3240; color: #6B778C; }
QPushButton#secondaryBtn { background-color: #283242; }
QPushButton#secondaryBtn:hover { background-color: #344156; }
QPushButton#dangerBtn { background-color: #B91C1C; }
QPushButton#dangerBtn:hover { background-color: #991B1B; }
"""


class DashboardWindow(QMainWindow):
    """Main control Dashboard owning BackendRuntime, TranslationOverlay, and HotkeyManager."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        settings_path: str | os.PathLike[str] = DEFAULT_SETTINGS_PATH,
        overlay: TranslationOverlay | None = None,
        hotkey_manager: HotkeyManager | None = None,
        runtime_factory: Callable[[RuntimeConfig], BackendRuntime] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._settings_path = Path(settings_path)
        self._overlay = overlay if overlay is not None else TranslationOverlay()
        self._hotkeys = hotkey_manager if hotkey_manager is not None else HotkeyManager(self)
        self._runtime_factory = runtime_factory if runtime_factory is not None else BackendRuntime
        self._runtime: BackendRuntime | None = None
        self._active_signature: tuple | None = None
        self._selector: RegionSelector | None = None
        self._shutting_down = False
        self._last_sequence_id = 0

        self.setWindowTitle("Screen Translator")
        self.resize(740, 580)
        self.setStyleSheet(_DARK_STYLESHEET)

        self._build_ui()
        self._load_settings_into_ui()
        self._apply_overlay_settings()
        self._register_hotkeys()

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        self._tabs = QTabWidget()
        root.addWidget(self._tabs)

        # Tab 1: Controls & Status
        tab_main = QWidget()
        main_layout = QVBoxLayout(tab_main)

        controls_box = QGroupBox("Translation Controls")
        ctrl_row = QHBoxLayout(controls_box)
        self._btn_start = QPushButton("Start")
        self._btn_pause = QPushButton("Pause")
        self._btn_pause.setObjectName("secondaryBtn")
        self._btn_stop = QPushButton("Stop")
        self._btn_stop.setObjectName("dangerBtn")
        self._btn_overlay = QPushButton("Toggle Overlay")
        self._btn_overlay.setObjectName("secondaryBtn")
        ctrl_row.addWidget(self._btn_start)
        ctrl_row.addWidget(self._btn_pause)
        ctrl_row.addWidget(self._btn_stop)
        ctrl_row.addWidget(self._btn_overlay)
        main_layout.addWidget(controls_box)

        cap_box = QGroupBox("Screen Capture")
        cap_form = QFormLayout(cap_box)
        self._combo_capture_mode = QComboBox()
        self._combo_capture_mode.addItems(["fullscreen", "region"])
        self._spin_interval = QDoubleSpinBox()
        self._spin_interval.setRange(0.2, 30.0)
        self._spin_interval.setSingleStep(0.1)
        self._spin_interval.setSuffix(" s")
        region_row = QHBoxLayout()
        self._lbl_region = QLabel("Full screen")
        self._btn_select_region = QPushButton("Select Region")
        self._btn_select_region.setObjectName("secondaryBtn")
        region_row.addWidget(self._lbl_region, stretch=1)
        region_row.addWidget(self._btn_select_region)
        self._chk_hide_on_start = QCheckBox("Hide Dashboard when translation starts")
        cap_form.addRow("Capture Mode:", self._combo_capture_mode)
        cap_form.addRow("Capture Interval:", self._spin_interval)
        cap_form.addRow("Region:", region_row)
        cap_form.addRow("", self._chk_hide_on_start)
        main_layout.addWidget(cap_box)

        status_box = QGroupBox("Status & Resource Monitor")
        status_form = QFormLayout(status_box)
        self._lbl_status = QLabel("Idle")
        self._lbl_engine_active = QLabel("opus_mt")
        self._lbl_resources = QLabel("RAM: -- MiB | CPU: -- % | Latency: -- ms")
        self._txt_recent = QTextEdit()
        self._txt_recent.setReadOnly(True)
        self._txt_recent.setMaximumHeight(110)
        status_form.addRow("Runtime State:", self._lbl_status)
        status_form.addRow("Active Engine:", self._lbl_engine_active)
        status_form.addRow("Resources:", self._lbl_resources)
        status_form.addRow("Latest Translation:", self._txt_recent)
        main_layout.addWidget(status_box)

        # Tab 2: Engine & Cache
        tab_engine = QWidget()
        eng_layout = QVBoxLayout(tab_engine)

        router_box = QGroupBox("Translation Engine")
        router_form = QFormLayout(router_box)
        self._combo_primary = QComboBox()
        self._combo_primary.addItems(["opus_mt", "ollama", "cloud_api"])
        self._chk_fallback = QCheckBox("Enable fallback if primary fails")
        self._edit_fallback_order = QLineEdit()
        self._edit_fallback_order.setPlaceholderText("e.g. ollama, cloud_api")
        router_form.addRow("Primary Provider:", self._combo_primary)
        router_form.addRow("", self._chk_fallback)
        router_form.addRow("Fallback Order:", self._edit_fallback_order)
        eng_layout.addWidget(router_box)

        mt_box = QGroupBox("OPUS-MT (CPU)")
        mt_form = QFormLayout(mt_box)
        self._edit_mt_dir = QLineEdit()
        self._spin_mt_threads = QSpinBox()
        self._spin_mt_threads.setRange(1, max(1, os.cpu_count() or 1))
        mt_form.addRow("Model Directory:", self._edit_mt_dir)
        mt_form.addRow("CPU Intra Threads:", self._spin_mt_threads)
        eng_layout.addWidget(mt_box)

        llm_box = QGroupBox("Ollama (Local LLM) & Cloud API")
        llm_form = QFormLayout(llm_box)
        self._edit_ollama_url = QLineEdit()
        self._edit_ollama_model = QLineEdit()
        self._edit_cloud_url = QLineEdit()
        self._edit_cloud_model = QLineEdit()
        self._edit_cloud_key = QLineEdit()
        self._edit_cloud_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._edit_cloud_key.setPlaceholderText("Session only or CLOUD_API_KEY env var (never saved)")
        llm_form.addRow("Ollama URL:", self._edit_ollama_url)
        llm_form.addRow("Ollama Model:", self._edit_ollama_model)
        llm_form.addRow("Cloud API URL:", self._edit_cloud_url)
        llm_form.addRow("Cloud Model:", self._edit_cloud_model)
        llm_form.addRow("Cloud API Key:", self._edit_cloud_key)
        eng_layout.addWidget(llm_box)

        cache_box = QGroupBox("Translation Cache (SQLite)")
        cache_form = QFormLayout(cache_box)
        self._chk_cache = QCheckBox("Enable SQLite translation cache")
        self._edit_cache_db = QLineEdit()
        cache_form.addRow("", self._chk_cache)
        cache_form.addRow("Database Path:", self._edit_cache_db)
        eng_layout.addWidget(cache_box)

        # Tab 3: Overlay & Hotkeys
        tab_ui = QWidget()
        ui_layout = QVBoxLayout(tab_ui)

        ov_box = QGroupBox("Translation Overlay")
        ov_form = QFormLayout(ov_box)
        self._spin_ov_opacity = QDoubleSpinBox()
        self._spin_ov_opacity.setRange(0.15, 1.0)
        self._spin_ov_opacity.setSingleStep(0.05)
        self._spin_ov_font = QSpinBox()
        self._spin_ov_font.setRange(8, 36)
        self._combo_ov_align = QComboBox()
        self._combo_ov_align.addItems(["left", "center", "right"])
        self._chk_ov_source = QCheckBox("Show original English text")
        self._chk_ov_topmost = QCheckBox("Keep overlay above game window")
        ov_form.addRow("Opacity:", self._spin_ov_opacity)
        ov_form.addRow("Font Size:", self._spin_ov_font)
        ov_form.addRow("Alignment:", self._combo_ov_align)
        ov_form.addRow("", self._chk_ov_source)
        ov_form.addRow("", self._chk_ov_topmost)
        ui_layout.addWidget(ov_box)

        hk_box = QGroupBox("Global Hotkeys (Windows)")
        hk_form = QFormLayout(hk_box)
        self._edit_hk_start = QLineEdit()
        self._edit_hk_pause = QLineEdit()
        self._edit_hk_stop = QLineEdit()
        self._edit_hk_overlay = QLineEdit()
        self._edit_hk_dashboard = QLineEdit()
        self._lbl_hk_status = QLabel("Hotkeys active.")
        hk_form.addRow("Start:", self._edit_hk_start)
        hk_form.addRow("Pause / Resume:", self._edit_hk_pause)
        hk_form.addRow("Stop:", self._edit_hk_stop)
        hk_form.addRow("Show / Hide Overlay:", self._edit_hk_overlay)
        hk_form.addRow("Show Dashboard:", self._edit_hk_dashboard)
        hk_form.addRow("Status:", self._lbl_hk_status)
        ui_layout.addWidget(hk_box)

        self._btn_save_settings = QPushButton("Save & Apply Settings")
        ui_layout.addWidget(self._btn_save_settings, alignment=Qt.AlignmentFlag.AlignRight)

        self._tabs.addTab(tab_main, "Controls & Status")
        self._tabs.addTab(tab_engine, "Engine & Cache")
        self._tabs.addTab(tab_ui, "Overlay & Hotkeys")

        # Wire buttons
        self._btn_start.clicked.connect(self.start_translation)
        self._btn_pause.clicked.connect(self.toggle_pause_resume)
        self._btn_stop.clicked.connect(self.stop_translation)
        self._btn_overlay.clicked.connect(self.toggle_overlay)
        self._btn_select_region.clicked.connect(self.open_region_selector)
        self._btn_save_settings.clicked.connect(self._on_save_clicked)

        self._update_button_states(RuntimeState.IDLE)

    def _load_settings_into_ui(self) -> None:
        s = self._settings
        self._combo_capture_mode.setCurrentText(s.capture_mode)
        self._spin_interval.setValue(s.capture_interval)
        self._chk_hide_on_start.setChecked(s.hide_dashboard_on_start)
        self._update_region_label()

        self._combo_primary.setCurrentText(s.primary_provider)
        self._chk_fallback.setChecked(s.allow_fallback)
        self._edit_fallback_order.setText(", ".join(s.fallback_providers))
        self._edit_mt_dir.setText(s.opus_mt_model_dir)
        self._spin_mt_threads.setValue(s.mt_intra_threads)
        self._edit_ollama_url.setText(s.ollama_base_url)
        self._edit_ollama_model.setText(s.ollama_model)
        self._edit_cloud_url.setText(s.cloud_api_base_url)
        self._edit_cloud_model.setText(s.cloud_api_model)
        self._chk_cache.setChecked(s.cache_enabled)
        self._edit_cache_db.setText(s.cache_db_path)

        self._spin_ov_opacity.setValue(s.overlay_opacity)
        self._spin_ov_font.setValue(s.overlay_font_size)
        self._combo_ov_align.setCurrentText(s.overlay_alignment)
        self._chk_ov_source.setChecked(s.overlay_show_source)
        self._chk_ov_topmost.setChecked(s.overlay_always_on_top)

        self._edit_hk_start.setText(s.hotkey_start)
        self._edit_hk_pause.setText(s.hotkey_pause_resume)
        self._edit_hk_stop.setText(s.hotkey_stop)
        self._edit_hk_overlay.setText(s.hotkey_toggle_overlay)
        self._edit_hk_dashboard.setText(s.hotkey_show_dashboard)

    def _collect_settings_from_ui(self) -> AppSettings:
        s = self._settings
        s.capture_mode = self._combo_capture_mode.currentText()
        s.capture_interval = float(self._spin_interval.value())
        s.hide_dashboard_on_start = self._chk_hide_on_start.isChecked()

        s.primary_provider = self._combo_primary.currentText()
        s.allow_fallback = self._chk_fallback.isChecked()
        s.fallback_providers = [
            p.strip() for p in self._edit_fallback_order.text().split(",") if p.strip()
        ]
        s.opus_mt_model_dir = self._edit_mt_dir.text().strip() or s.opus_mt_model_dir
        s.mt_intra_threads = int(self._spin_mt_threads.value())
        s.ollama_base_url = self._edit_ollama_url.text().strip() or "http://localhost:11434"
        s.ollama_model = self._edit_ollama_model.text().strip()
        s.cloud_api_base_url = self._edit_cloud_url.text().strip()
        s.cloud_api_model = self._edit_cloud_model.text().strip()
        s.cache_enabled = self._chk_cache.isChecked()
        s.cache_db_path = self._edit_cache_db.text().strip() or s.cache_db_path

        s.overlay_opacity = float(self._spin_ov_opacity.value())
        s.overlay_font_size = int(self._spin_ov_font.value())
        s.overlay_alignment = self._combo_ov_align.currentText()
        s.overlay_show_source = self._chk_ov_source.isChecked()
        s.overlay_always_on_top = self._chk_ov_topmost.isChecked()
        s.overlay_x = self._overlay.x()
        s.overlay_y = self._overlay.y()
        s.overlay_width = self._overlay.width()
        s.overlay_height = self._overlay.height()

        s.hotkey_start = self._edit_hk_start.text().strip()
        s.hotkey_pause_resume = self._edit_hk_pause.text().strip()
        s.hotkey_stop = self._edit_hk_stop.text().strip()
        s.hotkey_toggle_overlay = self._edit_hk_overlay.text().strip()
        s.hotkey_show_dashboard = self._edit_hk_dashboard.text().strip()
        return s

    def _apply_overlay_settings(self) -> None:
        s = self._settings
        self._overlay.setGeometry(s.overlay_x, s.overlay_y, s.overlay_width, s.overlay_height)
        self._overlay.apply_style(
            font_size=s.overlay_font_size,
            opacity=s.overlay_opacity,
            alignment=s.overlay_alignment,
            show_source=s.overlay_show_source,
            always_on_top=s.overlay_always_on_top,
        )

    def _register_hotkeys(self) -> None:
        s = self._settings
        bindings = {
            "start": (s.hotkey_start, self.start_translation),
            "pause_resume": (s.hotkey_pause_resume, self.toggle_pause_resume),
            "stop": (s.hotkey_stop, self.stop_translation),
            "toggle_overlay": (s.hotkey_toggle_overlay, self.toggle_overlay),
            "show_dashboard": (s.hotkey_show_dashboard, self.show_dashboard),
        }
        errors = self._hotkeys.register_all(bindings)
        if errors:
            self._lbl_hk_status.setText("Warning: " + "; ".join(errors))
        else:
            self._lbl_hk_status.setText("Hotkeys registered.")

    def _on_save_clicked(self) -> None:
        self._collect_settings_from_ui()
        self._apply_overlay_settings()
        self._register_hotkeys()
        save_settings(self._settings, self._settings_path)
        self._lbl_status.setText("Settings saved.")

    def _update_region_label(self) -> None:
        reg = self._settings.selected_region()
        if reg is None:
            self._lbl_region.setText("Full screen (primary monitor)")
        else:
            self._lbl_region.setText(f"{reg.left}, {reg.top} ({reg.width}x{reg.height})")

    def open_region_selector(self) -> None:
        try:
            with ScreenCapture() as cap:
                screenshot = cap.capture_fullscreen()
            screen = QApplication.primaryScreen()
            if screen is None:
                raise RuntimeError("No primary screen available")
            selector = RegionSelector(screenshot, screen.geometry())
        except Exception as exc:
            QMessageBox.warning(self, "Region Selection Error", str(exc))
            return

        self._selector = selector
        selector.selection_completed.connect(self._on_region_selected)
        selector.show()

    def _on_region_selected(self, region: CaptureRegion) -> None:
        self._settings.capture_mode = "region"
        self._settings.region_left = region.left
        self._settings.region_top = region.top
        self._settings.region_width = region.width
        self._settings.region_height = region.height
        self._combo_capture_mode.setCurrentText("region")
        self._update_region_label()

    def _build_runtime_config(self) -> RuntimeConfig:
        s = self._collect_settings_from_ui()
        additional: dict[str, TranslationProvider] = {}
        needed = {s.primary_provider, *s.fallback_providers}
        if "ollama" in needed and s.ollama_model:
            additional["ollama"] = OllamaProvider(base_url=s.ollama_base_url, model=s.ollama_model)
        if "cloud_api" in needed:
            api_key = self._edit_cloud_key.text().strip() or os.environ.get("CLOUD_API_KEY", "")
            if s.cloud_api_base_url and s.cloud_api_model and api_key:
                additional["cloud_api"] = CloudApiProvider(
                    base_url=s.cloud_api_base_url,
                    model=s.cloud_api_model,
                    api_key=api_key,
                )
        return RuntimeConfig(
            capture_interval=s.capture_interval,
            region=s.selected_region(),
            ocr_min_confidence=s.ocr_min_confidence,
            ocr_num_threads=s.ocr_num_threads,
            model_dir=s.opus_mt_model_dir,
            intra_threads=s.mt_intra_threads,
            inter_threads=s.mt_inter_threads,
            primary_provider=s.primary_provider,
            fallback_providers=tuple(s.fallback_providers),
            allow_fallback=s.allow_fallback,
            additional_providers=additional,
            cache_db_path=s.cache_db_path,
            cache_enabled=s.cache_enabled,
            cache_max_entries=s.cache_max_entries,
        )

    def _ensure_runtime(self) -> BackendRuntime:
        cfg = self._build_runtime_config()
        sig = (
            cfg.model_dir,
            cfg.intra_threads,
            cfg.primary_provider,
            cfg.fallback_providers,
            cfg.allow_fallback,
            cfg.cache_db_path,
            cfg.cache_enabled,
        )
        if self._runtime is not None and self._active_signature == sig:
            return self._runtime
        if self._runtime is not None:
            self._runtime.shutdown()
            self._runtime = None

        runtime = self._runtime_factory(cfg)
        runtime.translation_ready.connect(self._on_translation_ready)
        runtime.capture_started.connect(lambda: self._update_button_states(RuntimeState.RUNNING))
        runtime.capture_stopped.connect(lambda: self._update_button_states(RuntimeState.STOPPED))
        runtime.paused.connect(lambda: self._update_button_states(RuntimeState.PAUSED))
        runtime.resumed.connect(lambda: self._update_button_states(RuntimeState.RUNNING))
        runtime.empty_ocr.connect(lambda: self._lbl_status.setText("Running (no text)"))
        runtime.ocr_error.connect(lambda msg: self._lbl_status.setText(f"OCR Error: {msg}"))
        runtime.translation_error.connect(lambda msg: self._lbl_status.setText(f"Translation Error: {msg}"))
        runtime.runtime_error.connect(self._on_runtime_error)
        runtime.status_updated.connect(self._on_status_updated)

        self._runtime = runtime
        self._active_signature = sig
        self._last_sequence_id = 0
        return runtime

    def start_translation(self) -> None:
        try:
            runtime = self._ensure_runtime()
            if runtime.state in (RuntimeState.RUNNING, RuntimeState.PAUSED):
                return
            runtime.start(region=self._settings.selected_region(), interval=self._settings.capture_interval)
        except Exception as exc:
            QMessageBox.critical(self, "Startup Error", str(exc))
            self._lbl_status.setText(f"Error: {exc}")
            return

        self._apply_overlay_settings()
        self._overlay.show()
        if self._settings.hide_dashboard_on_start:
            self.hide()

    def toggle_pause_resume(self) -> None:
        if self._runtime is None:
            return
        if self._runtime.state == RuntimeState.RUNNING:
            self._runtime.pause()
        elif self._runtime.state == RuntimeState.PAUSED:
            self._runtime.resume()

    def stop_translation(self) -> None:
        if self._runtime is not None:
            self._runtime.stop()

    def toggle_overlay(self) -> None:
        if self._overlay.isVisible():
            self._overlay.hide()
        else:
            self._overlay.show()

    def show_dashboard(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _update_button_states(self, state: RuntimeState) -> None:
        running = state == RuntimeState.RUNNING
        paused = state == RuntimeState.PAUSED
        self._btn_start.setEnabled(not (running or paused))
        self._btn_pause.setEnabled(running or paused)
        self._btn_pause.setText("Resume" if paused else "Pause")
        self._btn_stop.setEnabled(running or paused)
        self._lbl_status.setText(state.value.capitalize())

    def _on_translation_ready(self, output: TranslationOutput) -> None:
        if output.sequence_id > 0 and output.sequence_id <= self._last_sequence_id:
            return
        if output.sequence_id > 0:
            self._last_sequence_id = output.sequence_id
        self._overlay.set_translation(output.source_text, output.translated_text)
        self._lbl_engine_active.setText(f"{output.provider_id} ({output.model_name})")
        self._txt_recent.setPlainText(
            f"EN: {output.source_text}\nVI: {output.translated_text}"
        )

    def _on_runtime_error(self, message: str) -> None:
        self._lbl_status.setText(message)
        self._overlay.set_status_message(message)

    def _on_status_updated(self, snap: ResourceSnapshot) -> None:
        rss = f"{snap.process_rss_mb:.1f}" if snap.process_rss_mb is not None else "--"
        cpu = f"{snap.cpu_percent:.1f}" if snap.cpu_percent is not None else "--"
        lat = f"{snap.last_translation_latency_ms:.1f}" if snap.last_translation_latency_ms is not None else "--"
        self._lbl_resources.setText(f"RAM: {rss} MiB | CPU: {cpu} % | Latency: {lat} ms")

    def shutdown_application(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._collect_settings_from_ui()
        save_settings(self._settings, self._settings_path)
        self._hotkeys.unregister_all()
        if self._runtime is not None:
            self._runtime.shutdown()
            self._runtime = None
        self._overlay.close()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self.shutdown_application()
        super().closeEvent(event)
