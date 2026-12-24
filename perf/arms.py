"""Prints several result directories run by run: python perf/arms.py <dir> <dir>..."""

from __future__ import annotations

import json
import sys
from pathlib import Path

METRICS = (
    "ids_missing_pct", "ids_repeated_pct", "rate_capture_callback", "rate_convert_cpu", "pace_discarded_pct",
    "pace_duplicates", "content_jitter_ms_p50", "content_jitter_ms_p95", "content_jitter_ms_p99",
    "engine_cpu_core_pct", "gpu_engine_3D", "ms_encode_submit_p99", "start_returned_ms_p50", "stop_to_file_ms_p50",
    "window_shown_ms", "engine_frames_dropped", "errors", "av_start_ms", "machine_cpu_pct",
)  # fmt: skip


def main() -> int:
    arms = {Path(p).name: json.loads((Path(p) / "summary.json").read_text()) for p in sys.argv[1:]}
    for scenario in next(iter(arms.values())):
        print(scenario)
        for metric in METRICS:
            cells = [
                f"{name}: " + " ".join(f"{run[metric]:.4g}" if metric in run else "-" for run in runs.get(scenario, []))
                for name, runs in arms.items()
            ]
            print(f"  {metric:24} {' | '.join(cells)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
