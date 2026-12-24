"""Temporary manual verification for real OcrEngine inference on Windows.

The script initializes the real RapidOCR-backed OcrEngine, captures in-memory
RGB frames through the Phase 1 ScreenCapture implementation, prints OCR text,
confidence, and four-point boxes, checks a blank RGB image, and measures
latency and process working set. Nothing is downloaded or saved to disk.

Run with the project virtual environment Python from the project root. Real
OCR inference is expensive and is only run when this script is executed:

  Short verification:
    python manual_test_ocr.py --mode short --runs 20

  Stability verification (10-15 minutes; default is 15 minutes):
    python manual_test_ocr.py --mode stability --duration 900 --interval 5

Optional region capture (physical desktop coordinates):
    python manual_test_ocr.py --mode short --region 0 0 1280 720
"""

from __future__ import annotations

import argparse
import math
import os
import statistics
import sys
import time

from PIL import Image

from capture.screen_capture import CaptureRegion, ScreenCapture
from ocr import OcrEngine, OcrError, OcrResult

BLANK_IMAGE_SIZE = (640, 360)
DEFAULT_RUNS = 20
DEFAULT_DURATION_SECONDS = 900.0
DEFAULT_INTERVAL_SECONDS = 5.0
RECOMMENDED_STABILITY_SECONDS = (600.0, 900.0)
MIB = 1024.0 * 1024.0


class VerificationError(RuntimeError):
    """Raised when a manual verification check fails."""


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _positive_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a number") from exc
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a finite number greater than 0")
    return value


def _confidence(text: str) -> float:
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a number") from exc
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise argparse.ArgumentTypeError("must be between 0 and 1")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Manual real-model OCR verification using Phase 1 capture. "
            "Does not save screenshots."
        ),
        epilog=(
            "Examples:\n"
            "  python manual_test_ocr.py --mode short --runs 20\n"
            "  python manual_test_ocr.py --mode stability --duration 900 --interval 5\n"
            "  python manual_test_ocr.py --mode short --region 0 0 1280 720\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--mode",
        choices=("short", "stability"),
        default="short",
        help="short verification (default) or continuous stability loop",
    )
    parser.add_argument(
        "--runs",
        type=_positive_int,
        default=DEFAULT_RUNS,
        help=f"warm OCR runs after the first inference in short mode (default: {DEFAULT_RUNS})",
    )
    parser.add_argument(
        "--duration",
        type=_positive_float,
        default=DEFAULT_DURATION_SECONDS,
        help=(
            "stability mode duration in seconds; 600-900 is recommended "
            f"(default: {DEFAULT_DURATION_SECONDS:.0f})"
        ),
    )
    parser.add_argument(
        "--interval",
        type=_positive_float,
        default=DEFAULT_INTERVAL_SECONDS,
        help=(
            "seconds between capture/OCR samples in stability mode "
            f"(default: {DEFAULT_INTERVAL_SECONDS:.0f})"
        ),
    )
    parser.add_argument(
        "--region",
        nargs=4,
        type=int,
        metavar=("LEFT", "TOP", "WIDTH", "HEIGHT"),
        help="optional physical-desktop capture region; default is the primary monitor",
    )
    parser.add_argument(
        "--min-confidence",
        type=_confidence,
        default=0.5,
        help="minimum OCR confidence passed to OcrEngine (default: 0.5)",
    )
    parser.add_argument(
        "--num-threads",
        type=_positive_int,
        default=4,
        help="intra-op ONNX Runtime threads passed to OcrEngine (default: 4)",
    )
    args = parser.parse_args(argv)
    if args.region is not None:
        try:
            args.region = CaptureRegion(*args.region)
        except (TypeError, ValueError) as exc:
            parser.error(f"invalid --region: {exc}")
    return args


def _working_set_mib() -> float:
    """Return current process working set using the Windows PSAPI."""
    if os.name != "nt":
        raise RuntimeError("working-set measurement is only implemented for Windows")

    import ctypes
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    process = kernel32.GetCurrentProcess()
    if not psapi.GetProcessMemoryInfo(
        process, ctypes.byref(counters), counters.cb
    ):
        error_code = ctypes.get_last_error()
        raise OSError(
            error_code,
            f"GetProcessMemoryInfo failed: {ctypes.FormatError(error_code)}",
        )
    return counters.WorkingSetSize / MIB


def _percentile(values: list[float], fraction: float) -> float:
    """Linear-interpolated percentile for a non-empty list."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * fraction
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[lower]
    weight = rank - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def _latency_summary(latencies_ms: list[float]) -> str:
    return (
        f"n={len(latencies_ms)}, "
        f"min={min(latencies_ms):.2f} ms, "
        f"p50={_percentile(latencies_ms, 0.50):.2f} ms, "
        f"p95={_percentile(latencies_ms, 0.95):.2f} ms, "
        f"max={max(latencies_ms):.2f} ms, "
        f"mean={statistics.fmean(latencies_ms):.2f} ms"
    )


def _format_box(box: tuple[tuple[float, float], ...]) -> str:
    return "[" + ", ".join(f"({x:.1f}, {y:.1f})" for x, y in box) + "]"


def _print_ocr_result(label: str, result: OcrResult, elapsed_ms: float) -> None:
    width, height = result.image_size
    print(
        f"\n[{label}] {len(result.lines)} line(s), "
        f"image={width}x{height}, latency={elapsed_ms:.2f} ms"
    )
    if not result.lines:
        print("  (no text recognized)")
        return
    for index, line in enumerate(result.lines, start=1):
        print(
            f"  {index:02d}. conf={line.confidence:.4f} "
            f"box={_format_box(line.box)} text={line.text!r}"
        )


def _capture_frame(
    capture: ScreenCapture, region: CaptureRegion | None
) -> Image.Image:
    if region is None:
        return capture.capture_fullscreen()
    return capture.capture_region(region)


def _verify_blank_image(engine: OcrEngine) -> None:
    blank = Image.new("RGB", BLANK_IMAGE_SIZE, (0, 0, 0))
    started = time.perf_counter()
    result = engine.recognize(blank)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    _print_ocr_result("Blank RGB image check", result, elapsed_ms)

    if result.image_size != blank.size:
        raise VerificationError(
            f"blank image result size {result.image_size} != input size {blank.size}"
        )
    if result.lines:
        raise VerificationError(
            f"blank RGB image returned {len(result.lines)} line(s); expected none"
        )
    print("Blank RGB verification: PASS (no text recognized)", flush=True)


def run_short_verification(
    engine: OcrEngine, runs: int, region: CaptureRegion | None
) -> None:
    print("\n=== Short verification ===", flush=True)
    print("Capturing one screen frame through ScreenCapture...", flush=True)
    with ScreenCapture() as capture:
        frame = _capture_frame(capture, region)

    if frame.mode != "RGB":
        raise VerificationError(f"captured frame mode is {frame.mode!r}, expected 'RGB'")
    print(
        f"Captured frame: {frame.size[0]}x{frame.size[1]}, mode={frame.mode}",
        flush=True,
    )

    started = time.perf_counter()
    first_result = engine.recognize(frame)
    first_ms = (time.perf_counter() - started) * 1000.0
    after_first = _working_set_mib()
    _print_ocr_result("First captured-frame inference", first_result, first_ms)
    print(f"First inference latency: {first_ms:.2f} ms", flush=True)
    print(f"Working set after first inference: {after_first:.1f} MiB", flush=True)
    del first_result

    _verify_blank_image(engine)

    warm_latencies_ms: list[float] = []
    min_ws = after_first
    max_ws = after_first
    for _ in range(runs):
        started = time.perf_counter()
        result = engine.recognize(frame)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        warm_latencies_ms.append(elapsed_ms)
        working_set = _working_set_mib()
        min_ws = min(min_ws, working_set)
        max_ws = max(max_ws, working_set)
        del result

    final_ws = _working_set_mib()
    min_ws = min(min_ws, final_ws)
    max_ws = max(max_ws, final_ws)
    print(f"\nWarm inference latency ({runs} runs on the same frame): "
          f"{_latency_summary(warm_latencies_ms)}", flush=True)
    print(
        "Working set during repeated inference: "
        f"final={final_ws:.1f} MiB, min={min_ws:.1f} MiB, max={max_ws:.1f} MiB",
        flush=True,
    )


def run_stability_verification(
    engine: OcrEngine,
    duration: float,
    interval: float,
    region: CaptureRegion | None,
) -> None:
    print("\n=== Stability verification ===", flush=True)
    lower, upper = RECOMMENDED_STABILITY_SECONDS
    if not lower <= duration <= upper:
        print(
            f"Note: duration {duration:.1f}s is outside the recommended "
            f"{lower:.0f}-{upper:.0f}s range.",
            flush=True,
        )
    print(
        f"Planning duration={duration:.1f}s, sample interval={interval:.2f}s. "
        "ScreenCapture stays open for the loop and closes on completion, error, or Ctrl+C.",
        flush=True,
    )

    start_ws = _working_set_mib()
    print(f"Working set before stability loop: {start_ws:.1f} MiB", flush=True)

    warm_latencies_ms: list[float] = []
    first_latency_ms: float | None = None
    sample_count = 0
    min_ws = start_ws
    max_ws = start_ws
    blank_checked = False

    loop_start = time.monotonic()
    next_tick = loop_start

    with ScreenCapture() as capture:
        while True:
            now = time.monotonic()
            if now - loop_start >= duration:
                break

            frame = _capture_frame(capture, region)
            started = time.perf_counter()
            result = engine.recognize(frame)
            latency_ms = (time.perf_counter() - started) * 1000.0
            sample_count += 1

            elapsed = time.monotonic() - loop_start
            working_set = _working_set_mib()
            min_ws = min(min_ws, working_set)
            max_ws = max(max_ws, working_set)

            if sample_count == 1:
                first_latency_ms = latency_ms
                print(
                    f"\nFirst stability frame: {frame.size[0]}x{frame.size[1]}, "
                    f"mode={frame.mode}",
                    flush=True,
                )
                _print_ocr_result("Stability first frame", result, latency_ms)
                print(
                    f"Working set after first inference: {working_set:.1f} MiB",
                    flush=True,
                )
            else:
                warm_latencies_ms.append(latency_ms)

            print(
                f"[{elapsed:7.1f}s/{duration:.0f}s] sample={sample_count:4d} "
                f"ws={working_set:8.1f} MiB latency={latency_ms:7.1f} ms "
                f"lines={len(result.lines)}",
                flush=True,
            )

            del frame, result

            if not blank_checked:
                _verify_blank_image(engine)
                blank_checked = True

            next_tick += interval
            now = time.monotonic()
            if next_tick <= now:
                missed = math.floor((now - next_tick) / interval) + 1
                next_tick += missed * interval
            remaining_until_tick = next_tick - now
            remaining_total = duration - (now - loop_start)
            sleep_for = min(remaining_until_tick, remaining_total)
            if sleep_for > 0:
                time.sleep(sleep_for)

    final_ws = _working_set_mib()
    elapsed_total = time.monotonic() - loop_start
    min_ws = min(min_ws, final_ws)
    max_ws = max(max_ws, final_ws)

    print("\n=== Stability summary ===", flush=True)
    print(
        f"Samples: {sample_count} over {elapsed_total:.1f}s "
        f"(requested duration: {duration:.1f}s)",
        flush=True,
    )
    if first_latency_ms is not None:
        print(f"First inference latency: {first_latency_ms:.2f} ms", flush=True)
    if warm_latencies_ms:
        print(
            f"Warm inference latency (excluding first sample): "
            f"{_latency_summary(warm_latencies_ms)}",
            flush=True,
        )
    else:
        print("Warm inference latency: not enough samples collected", flush=True)
    print(
        "Working set during stability: "
        f"start={start_ws:.1f} MiB, final={final_ws:.1f} MiB, "
        f"min={min_ws:.1f} MiB, max={max_ws:.1f} MiB, "
        f"max_observed_growth={max(0.0, max_ws - start_ws):.1f} MiB",
        flush=True,
    )


def _print_cause(exc: BaseException) -> None:
    cause = exc.__cause__
    if cause is not None:
        print(f"Caused by: {type(cause).__name__}: {cause}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    region: CaptureRegion | None = args.region

    print("Screen Translator - real OCR manual verification")
    print(f"Mode: {args.mode}")
    print(
        f"OcrEngine settings: min_confidence={args.min_confidence}, "
        f"num_threads={args.num_threads}"
    )
    if args.mode == "short":
        print(f"Warm runs after first inference: {args.runs}")
    else:
        print(f"Duration: {args.duration:.1f}s, sample interval: {args.interval:.2f}s")
    if region is None:
        print("Capture target: primary monitor")
    else:
        print(
            "Capture target: region "
            f"left={region.left}, top={region.top}, "
            f"width={region.width}, height={region.height}"
        )
    print("No screenshots are saved; frames and OCR results are discarded between runs.")
    print("Memory values are process working set in MiB (1 MiB = 1,048,576 bytes).\n")

    try:
        before_init_ws = _working_set_mib()
        print(f"Working set before engine initialization: {before_init_ws:.1f} MiB")

        started = time.perf_counter()
        engine = OcrEngine(
            min_confidence=args.min_confidence,
            num_threads=args.num_threads,
        )
        init_ms = (time.perf_counter() - started) * 1000.0
        after_init_ws = _working_set_mib()
        print(f"Engine initialization time: {init_ms:.2f} ms")
        print(f"Working set after engine initialization: {after_init_ws:.1f} MiB")

        if args.mode == "short":
            run_short_verification(engine, args.runs, region)
        else:
            run_stability_verification(engine, args.duration, args.interval, region)

        print("\nRESULT: PASS")
        return 0
    except KeyboardInterrupt:
        print(
            "\nInterrupted by user; capture resources were closed by their context manager.",
            file=sys.stderr,
        )
        return 130
    except VerificationError as exc:
        print(f"\nVERIFICATION FAILED: {exc}", file=sys.stderr)
        return 1
    except OcrError as exc:
        print(f"\nOCR ERROR: {exc}", file=sys.stderr)
        _print_cause(exc)
        return 1
    except Exception as exc:
        print(f"\nERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        _print_cause(exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
