"""Follows single pictures through a traced run: where lost ones go, and what fillers show.

    python perf/frames.py [results directory]

Joins three records of the same frames: the window's present log, the engine's trace, and
the ids decoded from the file.
"""

from __future__ import annotations

import bisect
import csv
import os
import re
import statistics as st
import struct
import sys
from pathlib import Path

PACE = 5  # perf_trace.h's stage number
SLOT_MS = 1000 / 60


def epochs() -> dict[str, int]:
    """The QPC time of each run's first slot, from the engine's log."""
    logs = Path(os.environ["LOCALAPPDATA"]) / "FrameCapture" / "Logs"
    text = "".join(f.read_text(encoding="utf-8", errors="replace") for f in sorted(logs.glob("framecapture*.log")))
    runs: dict[str, str] = {}
    starts: dict[str, int] = {}
    pattern = r"\| (\w{16}) \| .*(?:container opened path=\S*results\\(\S+?)\\rec|t0_ns=(\d+))"
    for match in re.finditer(pattern, text):
        if match[2]:
            runs[match[1]] = match[2].replace("\\", "/")
        else:
            starts.setdefault(match[1], int(match[3]))
    return {run: starts[session] for session, run in runs.items() if session in starts}


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "results"
    known = epochs()
    base = Path(__file__).parent / "results"
    for folder in sorted(root.glob("*_*")):
        run = folder.resolve().relative_to(base.resolve()).as_posix()
        traces = list(folder.glob("trace_*.bin"))
        if not traces or not (folder / "video.csv").exists() or run not in known:
            continue
        t0 = known[run]
        with (folder / "present.csv").open() as f:
            present = {int(r["id"]): int(r["present_qpc_ns"]) for r in csv.DictReader(f)}
        with (folder / "video.csv").open() as f:
            slots = {round(float(r["pts_s"]) * 60): int(r["id"]) for r in csv.DictReader(f)}
        events = (e for t in traces for e in struct.iter_unpack("<qqqII", t.read_bytes()))
        pace = sorted((begin, value) for begin, _, value, stage, _ in events if stage == PACE)

        if len(present) > 200:
            ids = [i for i in slots.values() if i in present]
            missing = len({i for i in present if ids[0] <= i <= ids[-1]} - set(ids))
            discarded = sum(v < 0 for _, v in pace)
            print(f"{folder.name}: {missing} pictures missing; pacer discarded {discarded}, "
                  f"so about {missing - discarded} never came from Windows")  # fmt: skip
            continue
        first: dict[int, int] = {}
        for slot, picture in sorted(slots.items()):
            first.setdefault(picture, slot)
        times = [b for b, _ in pace]
        rows = []
        for picture, shown in present.items():
            at = bisect.bisect(times, shown)
            if picture in first and 0 < at < len(pace):
                captured, fillers = pace[at]
                rows.append((fillers, first[picture] - round((captured - t0) * 60 / 1e9)))
        # A filler carrying the new picture moves its first appearance back by one slot each.
        early = [-shift * SLOT_MS for _, shift in rows]
        print(f"{folder.name}: {sum(fillers + shift == 1 for fillers, shift in rows)} of {len(rows)} pictures first "
              f"appear in their fillers; early by ms: median {st.median(early):.0f} max {max(early):.0f}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
