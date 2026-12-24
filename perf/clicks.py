"""How long do launch, record and stop take? Compares set-ups by taking turns.

    python perf/clicks.py <rounds> <name>=<gui directory>,<engine.exe> ...

Each turn launches the real app, makes three 3-second recordings and closes it.
"""

from __future__ import annotations

import json
import os
import statistics as st
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from run import CONFIG, HERE, PYTHON, environment_problem


def one_turn(gui: str, engine: str) -> dict[str, list[float]]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        log = Path(folder) / "events.json"
        subprocess.run(
            [PYTHON, str(HERE / "driver.py"), "--engine", engine, "--output-dir", folder, "--events", str(log),
             "--spawned-ns", str(time.perf_counter_ns()), "--warmup", "7", "--seconds", "3", "--cycles", "3"],
            env={**os.environ, "PYTHONPATH": gui}, timeout=180, check=True)  # fmt: skip
        events = json.loads(log.read_text())
    at = defaultdict(list)
    for event in events:
        at[event["event"]].append(event["ns"] / 1e6)
    launched = at["spawned"][0]
    return {
        "window visible": [at["window_shown"][0] - launched],
        "preview running": [at["first_preview_frame"][0] - launched],
        "record": [b - a for a, b in zip(at["record_click"], at["record_returned"], strict=True)],
        "stop to file": [b - a for a, b in zip(at["stop_click"], at["finalized"], strict=True)],
        "files not valid": [sum(not e["result"].get("valid") for e in events if e["event"] == "finalized")],
    }


def main() -> int:
    if problem := environment_problem():
        print(f"not started: {problem}")
        return 1
    arms = {name: spec.split(",") for name, spec in (arg.split("=", 1) for arg in sys.argv[2:])}
    results: dict[str, dict[str, list[float]]] = {name: defaultdict(list) for name in arms}
    saved = CONFIG.read_bytes()
    try:
        for _ in range(int(sys.argv[1])):
            for name, (gui, engine) in arms.items():
                for metric, values in one_turn(gui, engine).items():
                    results[name][metric] += values
    finally:
        CONFIG.write_bytes(saved)
    for metric in next(iter(results.values())):
        print(metric)
        for name, metrics in results.items():
            v = metrics[metric]
            print(f"  {name:12} n {len(v):2}  ms median {st.median(v):6.0f}  range {min(v):.0f}-{max(v):.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
