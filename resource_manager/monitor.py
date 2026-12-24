"""Lightweight process RAM, CPU, and latency monitor."""

from __future__ import annotations

from dataclasses import dataclass

try:
    import psutil
except ImportError:  # pragma: no cover - optional fallback if psutil is absent
    psutil = None  # type: ignore[assignment]

__all__ = ["ResourceMonitor", "ResourceSnapshot"]

_MIB = 1024.0 * 1024.0


@dataclass(frozen=True)
class ResourceSnapshot:
    """Point-in-time resource and runtime status snapshot."""

    process_rss_mb: float | None
    cpu_percent: float | None
    last_translation_latency_ms: float | None
    state: str


class ResourceMonitor:
    """Measures current process RSS and CPU without external process estimates."""

    def __init__(self) -> None:
        self._process = psutil.Process() if psutil is not None else None
        if self._process is not None:
            # Prime non-blocking cpu_percent baseline.
            self._process.cpu_percent(interval=None)

    def snapshot(
        self,
        *,
        state: str,
        last_translation_latency_ms: float | None = None,
    ) -> ResourceSnapshot:
        """Return a snapshot of current process RAM, CPU, and latency."""
        rss_mb: float | None = None
        cpu_pct: float | None = None
        if self._process is not None:
            try:
                rss_mb = round(self._process.memory_info().rss / _MIB, 2)
                cpu_pct = round(self._process.cpu_percent(interval=None), 1)
            except Exception:
                rss_mb = None
                cpu_pct = None
        return ResourceSnapshot(
            process_rss_mb=rss_mb,
            cpu_percent=cpu_pct,
            last_translation_latency_ms=last_translation_latency_ms,
            state=state,
        )
