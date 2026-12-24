"""Sets two result directories side by side.

    python perf/compare.py perf/results perf/results/fix1

A change is only called one when the two ranges do not overlap.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

METRICS = (
    "ids_missing_pct", "ids_repeated_pct", "ids_bad_pct", "content_jitter_ms_p95", "content_jitter_ms_p99",
    "slow_picture_leads_tone_ms", "video_short_of_audio_ms", "engine_cpu_core_pct", "gpu_engine_3D",
    "engine_private_mb", "rate_capture_callback", "rate_convert_cpu", "ms_encode_submit_p99", "start_returned_ms_p50",
    "stop_to_file_ms_p50", "window_shown_ms", "av_drift_ms", "engine_frames_dropped", "errors",
)  # fmt: skip


def load(root: Path) -> dict[tuple[str, str], tuple[float, float, float]]:
    with (root / "summary.csv").open() as f:
        return {(r["scenario"], r["metric"]): (float(r["median"]), float(r["min"]), float(r["max"]))
                for r in csv.DictReader(f)}  # fmt: skip


def main() -> int:
    before, after = load(Path(sys.argv[1])), load(Path(sys.argv[2]))
    for scenario in sorted({s for s, _ in after}):
        print(scenario)
        for metric in METRICS:
            key = (scenario, metric)
            if key in before and key in after:
                b, a = before[key], after[key]
                changed = "CHANGED" if a[1] > b[2] or a[2] < b[1] else "within noise"
                print(f"  {metric:28} {b[0]:9.4g} [{b[1]:.4g}, {b[2]:.4g}]  ->  {a[0]:9.4g} [{a[1]:.4g}, {a[2]:.4g}]"
                      f"  {changed}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
