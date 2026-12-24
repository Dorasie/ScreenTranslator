"""Persistent user settings for the Screen Translator desktop application."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from capture import CaptureRegion
from engines.mt import DEFAULT_INTER_THREADS, DEFAULT_INTRA_THREADS, DEFAULT_MODEL_DIR
from pipeline.translation_pipeline import DEFAULT_CACHE_DB_PATH

__all__ = [
    "AppSettings",
    "DEFAULT_SETTINGS_PATH",
    "load_settings",
    "save_settings",
]

DEFAULT_SETTINGS_PATH = (
    Path(os.environ.get("LOCALAPPDATA", Path.home()))
    / "ScreenTranslator"
    / "settings.json"
)


@dataclass
class AppSettings:
    """User-configurable settings persisted locally (excluding API keys)."""

    # Capture
    capture_mode: str = "fullscreen"  # "fullscreen" | "region"
    capture_interval: float = 1.5
    region_left: int = 0
    region_top: int = 0
    region_width: int = 0
    region_height: int = 0

    # OCR
    ocr_min_confidence: float = 0.5
    ocr_num_threads: int = min(4, os.cpu_count() or 1)

    # Translation
    primary_provider: str = "opus_mt"
    fallback_providers: list[str] = field(default_factory=list)
    allow_fallback: bool = False
    opus_mt_model_dir: str = str(DEFAULT_MODEL_DIR)
    mt_intra_threads: int = DEFAULT_INTRA_THREADS
    mt_inter_threads: int = DEFAULT_INTER_THREADS
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = ""
    cloud_api_base_url: str = ""
    cloud_api_model: str = ""

    # Cache
    cache_enabled: bool = True
    cache_db_path: str = str(DEFAULT_SETTINGS_PATH.parent / "translations.sqlite3")
    cache_max_entries: int = 1000

    # Overlay
    overlay_x: int = 80
    overlay_y: int = 80
    overlay_width: int = 560
    overlay_height: int = 150
    overlay_opacity: float = 0.85
    overlay_font_size: int = 14
    overlay_show_source: bool = True
    overlay_alignment: str = "left"  # "left" | "center" | "right"
    overlay_always_on_top: bool = True

    # Dashboard & Hotkeys
    hide_dashboard_on_start: bool = True
    hotkey_start: str = "Ctrl+Alt+S"
    hotkey_pause_resume: str = "Ctrl+Alt+P"
    hotkey_stop: str = "Ctrl+Alt+X"
    hotkey_toggle_overlay: str = "Ctrl+Alt+O"
    hotkey_show_dashboard: str = "Ctrl+Alt+D"

    def selected_region(self) -> CaptureRegion | None:
        if (
            self.capture_mode == "region"
            and self.region_width >= 5
            and self.region_height >= 5
        ):
            return CaptureRegion(
                left=self.region_left,
                top=self.region_top,
                width=self.region_width,
                height=self.region_height,
            )
        return None


def load_settings(path: str | os.PathLike[str] = DEFAULT_SETTINGS_PATH) -> AppSettings:
    """Load settings from JSON, falling back to defaults if missing/corrupt."""
    target = Path(path)
    if not target.is_file():
        return AppSettings()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return AppSettings()
    if not isinstance(raw, dict):
        return AppSettings()

    defaults = AppSettings()
    valid_fields = asdict(defaults)
    filtered = {k: v for k, v in raw.items() if k in valid_fields}
    return AppSettings(**{**valid_fields, **filtered})


def save_settings(
    settings: AppSettings,
    path: str | os.PathLike[str] = DEFAULT_SETTINGS_PATH,
) -> None:
    """Persist settings to JSON without storing API keys."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(settings)
    target.write_text(json.dumps(data, indent=2), encoding="utf-8")
