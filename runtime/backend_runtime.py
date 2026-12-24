"""Background runtime coordinating CaptureController, TranslationPipeline, and Qt signals."""

from __future__ import annotations

import math
import os
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum

from PIL import Image
from PySide6.QtCore import QObject, Signal

from capture import CaptureController, CaptureRegion
from engines.base_provider import TranslationProvider
from engines.mt import (
    DEFAULT_INTER_THREADS,
    DEFAULT_INTRA_THREADS,
    DEFAULT_MODEL_DIR,
    DEFAULT_TIMEOUT,
)
from pipeline import (
    PipelineResult,
    PipelineStatus,
    TranslationPipeline,
)
from pipeline.translation_pipeline import DEFAULT_CACHE_DB_PATH
from resource_manager import ResourceMonitor, ResourceSnapshot
from translation import DEFAULT_MAX_ENTRIES

__all__ = [
    "BackendRuntime",
    "RuntimeConfig",
    "RuntimeState",
    "TranslationOutput",
]

_DEFAULT_OCR_MIN_CONFIDENCE = 0.5
_DEFAULT_OCR_NUM_THREADS = min(4, os.cpu_count() or 1)


class RuntimeState(str, Enum):
    """Lifecycle states of the backend runtime."""

    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"
    ERROR = "error"
    SHUTDOWN = "shutdown"


@dataclass(frozen=True)
class RuntimeConfig:
    """Injectable configuration for :class:`BackendRuntime`."""

    capture_interval: float = 1.0
    region: CaptureRegion | None = None
    ocr_min_confidence: float = _DEFAULT_OCR_MIN_CONFIDENCE
    ocr_num_threads: int = _DEFAULT_OCR_NUM_THREADS
    model_dir: str | os.PathLike[str] = DEFAULT_MODEL_DIR
    translation_timeout: float = DEFAULT_TIMEOUT
    intra_threads: int = DEFAULT_INTRA_THREADS
    inter_threads: int = DEFAULT_INTER_THREADS
    primary_provider: str | TranslationProvider = "opus_mt"
    fallback_providers: tuple[str | TranslationProvider, ...] = ()
    allow_fallback: bool = False
    additional_providers: (
        Mapping[str, TranslationProvider] | Iterable[TranslationProvider]
    ) = field(default_factory=tuple)
    cache_db_path: str | os.PathLike[str] = DEFAULT_CACHE_DB_PATH
    cache_enabled: bool = True
    cache_max_entries: int = DEFAULT_MAX_ENTRIES

    def __post_init__(self) -> None:
        if isinstance(self.capture_interval, bool) or not isinstance(
            self.capture_interval, (int, float)
        ):
            raise TypeError("capture_interval must be a number")
        if not math.isfinite(self.capture_interval) or self.capture_interval <= 0:
            raise ValueError("capture_interval must be greater than 0")
        if self.region is not None and not isinstance(self.region, CaptureRegion):
            raise TypeError("region must be a CaptureRegion or None")


@dataclass(frozen=True)
class TranslationOutput:
    """UI-facing translation result without internal OCR/backend references."""

    source_text: str
    translated_text: str
    provider_id: str
    model_name: str
    latency_ms: float
    from_cache: bool
    fallback_used: bool
    status: str
    sequence_id: int = 0


PipelineFactory = Callable[[RuntimeConfig], TranslationPipeline]
CaptureControllerFactory = Callable[
    [Callable[[Image.Image], None], Callable[[Exception], None]],
    CaptureController,
]


def _default_pipeline_factory(config: RuntimeConfig) -> TranslationPipeline:
    return TranslationPipeline(
        ocr_min_confidence=config.ocr_min_confidence,
        ocr_num_threads=config.ocr_num_threads,
        model_dir=config.model_dir,
        timeout=config.translation_timeout,
        intra_threads=config.intra_threads,
        inter_threads=config.inter_threads,
        additional_providers=config.additional_providers,
        primary=config.primary_provider,
        fallbacks=config.fallback_providers,
        allow_fallback=config.allow_fallback,
        cache_db_path=config.cache_db_path,
        cache_enabled=config.cache_enabled,
        cache_max_entries=config.cache_max_entries,
    )


def _default_capture_controller_factory(
    on_frame: Callable[[Image.Image], None],
    on_error: Callable[[Exception], None],
) -> CaptureController:
    return CaptureController(on_frame=on_frame, on_error=on_error)


class BackendRuntime(QObject):
    """Application-level backend coordinating capture, OCR, translation, and Qt signals."""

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

    def __init__(
        self,
        config: RuntimeConfig | None = None,
        *,
        pipeline_factory: PipelineFactory | None = None,
        capture_controller_factory: CaptureControllerFactory | None = None,
        resource_monitor: ResourceMonitor | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config if config is not None else RuntimeConfig()
        self._monitor = (
            resource_monitor if resource_monitor is not None else ResourceMonitor()
        )

        make_pipeline = (
            pipeline_factory
            if pipeline_factory is not None
            else _default_pipeline_factory
        )
        make_capture = (
            capture_controller_factory
            if capture_controller_factory is not None
            else _default_capture_controller_factory
        )

        pipeline = make_pipeline(self._config)
        try:
            capture = make_capture(self._on_capture_frame, self._on_capture_error)
        except Exception:
            pipeline.close()
            raise

        self._pipeline: TranslationPipeline | None = pipeline
        self._capture: CaptureController | None = capture

        self._lifecycle_lock = threading.RLock()
        self._frame_condition = threading.Condition()
        self._pending_frame: Image.Image | None = None
        self._worker_stop = False
        self._worker_thread: threading.Thread | None = None
        self._state = RuntimeState.IDLE
        self._last_latency_ms: float | None = None

    @property
    def state(self) -> RuntimeState:
        with self._lifecycle_lock:
            return self._state

    @property
    def config(self) -> RuntimeConfig:
        return self._config

    def resource_snapshot(self) -> ResourceSnapshot:
        with self._lifecycle_lock:
            state_value = self._state.value
            latency = self._last_latency_ms
        return self._monitor.snapshot(
            state=state_value,
            last_translation_latency_ms=latency,
        )

    def _ensure_worker_started(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._worker_stop = False
        thread = threading.Thread(
            target=self._worker_loop,
            name="TranslationRuntimeWorker",
            daemon=True,
        )
        self._worker_thread = thread
        thread.start()

    def _stop_worker(self, timeout: float = 5.0) -> None:
        with self._frame_condition:
            self._worker_stop = True
            self._pending_frame = None
            self._frame_condition.notify_all()
            thread = self._worker_thread

        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
            if not thread.is_alive():
                with self._lifecycle_lock:
                    if self._worker_thread is thread:
                        self._worker_thread = None

    def start(
        self,
        *,
        region: CaptureRegion | None = None,
        interval: float | None = None,
    ) -> None:
        """Start periodic capture and background OCR/translation."""
        with self._lifecycle_lock:
            if self._state == RuntimeState.SHUTDOWN:
                raise RuntimeError("BackendRuntime is shut down")
            assert self._capture is not None
            if self._state in (RuntimeState.RUNNING, RuntimeState.PAUSED):
                raise RuntimeError("BackendRuntime is already running")

            effective_region = region if region is not None else self._config.region
            effective_interval = (
                interval if interval is not None else self._config.capture_interval
            )
            self._ensure_worker_started()
            try:
                self._capture.start_periodic(
                    effective_interval, region=effective_region
                )
            except Exception:
                self._stop_worker()
                raise
            self._state = RuntimeState.RUNNING

        self.capture_started.emit()
        self.status_updated.emit(self.resource_snapshot())

    def capture_once(self, *, region: CaptureRegion | None = None) -> None:
        """Trigger one asynchronous capture and background OCR/translation."""
        with self._lifecycle_lock:
            if self._state == RuntimeState.SHUTDOWN:
                raise RuntimeError("BackendRuntime is shut down")
            assert self._capture is not None
            effective_region = region if region is not None else self._config.region
            self._ensure_worker_started()
            self._capture.capture_once(region=effective_region)
            self._state = RuntimeState.RUNNING

        self.capture_started.emit()

    def pause(self) -> None:
        """Pause periodic capture and discard any queued pending frame."""
        with self._lifecycle_lock:
            if self._state != RuntimeState.RUNNING or self._capture is None:
                return
            self._capture.pause()
            with self._frame_condition:
                self._pending_frame = None
            self._state = RuntimeState.PAUSED

        self.paused.emit()
        self.status_updated.emit(self.resource_snapshot())

    def resume(self) -> None:
        """Resume paused periodic capture."""
        with self._lifecycle_lock:
            if self._state != RuntimeState.PAUSED or self._capture is None:
                return
            self._capture.resume()
            self._state = RuntimeState.RUNNING

        self.resumed.emit()
        self.status_updated.emit(self.resource_snapshot())

    def stop(self) -> None:
        """Stop capture and background frame processing, keeping pipeline/models alive."""
        with self._lifecycle_lock:
            if self._state == RuntimeState.SHUTDOWN:
                return
            if self._capture is not None:
                self._capture.stop()
            self._stop_worker()
            self._state = RuntimeState.STOPPED

        self.capture_stopped.emit()
        self.status_updated.emit(self.resource_snapshot())

    def shutdown(self) -> None:
        """Stop workers and release all owned resources (idempotent)."""
        with self._lifecycle_lock:
            if self._state == RuntimeState.SHUTDOWN:
                return
            try:
                if self._capture is not None:
                    self._capture.stop()
            finally:
                self._stop_worker()
                pipeline = self._pipeline
                self._pipeline = None
                self._capture = None
                self._state = RuntimeState.SHUTDOWN
                if pipeline is not None:
                    pipeline.close()

        self.capture_stopped.emit()
        self.status_updated.emit(self.resource_snapshot())

    def _on_capture_frame(self, frame: Image.Image) -> None:
        with self._frame_condition:
            if self._worker_stop:
                return
            # Latest-frame-only: overwrite any unprocessed frame.
            self._pending_frame = frame
            self._frame_condition.notify_all()

    def _on_capture_error(self, exc: Exception) -> None:
        with self._lifecycle_lock:
            if self._state != RuntimeState.SHUTDOWN:
                self._state = RuntimeState.ERROR
        self.runtime_error.emit(f"Capture error: {exc}")
        self.status_updated.emit(self.resource_snapshot())

    def _worker_loop(self) -> None:
        while True:
            with self._frame_condition:
                while self._pending_frame is None and not self._worker_stop:
                    self._frame_condition.wait()
                if self._worker_stop:
                    return
                frame = self._pending_frame
                self._pending_frame = None

            if frame is None:
                continue

            self.processing_started.emit()
            try:
                pipeline = self._pipeline
                if pipeline is None or pipeline.closed:
                    return
                result = pipeline.process_frame(frame)
            except Exception as exc:
                self.runtime_error.emit(f"Pipeline error: {exc}")
                self.processing_completed.emit("error")
                continue
            finally:
                del frame

            self._emit_pipeline_result(result)

    def _emit_pipeline_result(self, result: PipelineResult) -> None:
        if (
            result.status == PipelineStatus.COMPLETED
            and result.translation_result is not None
        ):
            if not result.unchanged:
                tr = result.translation_result
                with self._lifecycle_lock:
                    self._last_latency_ms = tr.latency_ms
                output = TranslationOutput(
                    source_text=result.source_text,
                    translated_text=tr.translated_text,
                    provider_id=tr.provider_id,
                    model_name=tr.model_name,
                    latency_ms=tr.latency_ms,
                    from_cache=tr.from_cache,
                    fallback_used=tr.fallback_used,
                    status=result.status.value,
                    sequence_id=result.sequence_id,
                )
                self.translation_ready.emit(output)
        elif result.status == PipelineStatus.EMPTY_OCR:
            self.empty_ocr.emit()
        elif result.status == PipelineStatus.OCR_ERROR:
            self.ocr_error.emit(result.ocr_error or "OCR failed")
        elif result.status == PipelineStatus.TRANSLATION_ERROR:
            self.translation_error.emit(
                result.translation_error or "Translation failed"
            )

        self.processing_completed.emit(result.status.value)
        self.status_updated.emit(self.resource_snapshot())
