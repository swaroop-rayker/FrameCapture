"""Turns raw runs into perf/results/summary.csv and summary.json.

Every figure is computed from files run.py wrote. Nothing is filled in: a metric whose
source is missing is absent from the table.
"""

from __future__ import annotations

import csv
import json
import statistics as st
import struct
import sys
from collections import defaultdict
from itertools import pairwise
from pathlib import Path
from typing import Any

STAGES = (
    "capture_callback", "capture_wait", "staging_copy", "encode_wait", "convert_cpu", "pace", "encode_submit",
    "mux_push", "mux_write", "preview_offer", "audio_encode", "gpu_staging_copy", "gpu_convert", "gpu_pool_copy",
    "mux_depth", "awaiting_audio",
)  # fmt: skip
CORES = 16
Metrics = dict[str, float]


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def spread(prefix: str, values: list[float], out: Metrics) -> None:
    if values:
        out |= {f"{prefix}_p50": pct(values, 0.5), f"{prefix}_p95": pct(values, 0.95),
                f"{prefix}_p99": pct(values, 0.99), f"{prefix}_max": max(values)}  # fmt: skip


def slope_per_minute(times: list[float], values: list[float]) -> float:
    mean_t, mean_v = st.fmean(times), st.fmean(values)
    denominator = sum((t - mean_t) ** 2 for t in times)
    return 60 * sum((t - mean_t) * (v - mean_v) for t, v in zip(times, values, strict=True)) / denominator


def find(events: list[dict[str, Any]], name: str) -> list[int]:
    return [e["ns"] for e in events if e["event"] == name]


def resources(samples: list[dict[str, Any]], begin: int, end: int, out: Metrics) -> None:
    rows = [s for s in samples if begin <= s["ns"] <= end]
    if len(rows) < 3:
        return
    first, last = rows[0], rows[-1]
    wall = (last["ns"] - first["ns"]) / 1e9
    total = (last["busy"] - first["busy"]) + (last["idle"] - first["idle"])
    out["machine_cpu_pct"] = 100 * (last["busy"] - first["busy"]) / total
    out["avail_mb_min"] = min(r["avail"] for r in rows) / 2**20
    out["cpu_clock_pct"] = st.fmean(r["clock"] for r in rows)
    out["temp_c_max"] = max(r["temp"] for r in rows) - 273.15
    app = 0.0
    for role in ("engine", "gui"):
        mine = [r for r in rows if role in r["roles"]]
        if len(mine) < 3:
            continue
        a, b = mine[0]["roles"][role], mine[-1]["roles"][role]
        core = 100 * (b["cpu"] - a["cpu"]) / 1e7 / ((mine[-1]["ns"] - mine[0]["ns"]) / 1e9)
        out[f"{role}_cpu_core_pct"] = core
        app += core / CORES
        for key in ("private", "ws", "vram", "shared"):
            out[f"{role}_{key}_mb"] = st.median(r["roles"][role].get(key, 0) for r in mine) / 2**20
        for key in ("handles", "threads", "gdi"):
            out[f"{role}_{key}"] = st.median(r["roles"][role][key] for r in mine)
        out[f"{role}_private_growth_mb_min"] = slope_per_minute(
            [r["ns"] / 1e9 for r in mine], [r["roles"][role]["private"] / 2**20 for r in mine])  # fmt: skip
        if role == "engine":
            out["engine_write_mb_s"] = (b["written"] - a["written"]) / 2**20 / wall
    if "engine_cpu_core_pct" in out:
        out["app_cpu_machine_pct"] = app
    engines: dict[str, float] = defaultdict(float)
    for r in rows:
        for key, value in r["gpu"].items():
            role, _, kind = key.split("|")
            engines[f"gpu_{role}_{kind.replace(' ', '')}"] += value / len(rows)
    out |= {k: v for k, v in engines.items() if v >= 0.05}


def picture(run: Path, events: list[dict[str, Any]], out: Metrics) -> None:
    with (run / "video.csv").open() as f:
        frames = [(float(r["pts_s"]), int(r["id"]), float(r["luma"])) for r in csv.DictReader(f)]
    media = json.loads((run / "media.json").read_text())
    if len(frames) < 10:
        return
    pts = [f[0] for f in frames]
    gaps = [1000 * (b - a) for a, b in pairwise(pts)]
    out |= {
        "video_frames": len(frames), "video_s": media["video_s"], "audio_s": media["audio_s"],
        "file_fps": (len(frames) - 1) / (pts[-1] - pts[0]), "pts_jitter_ms": st.pstdev(gaps),
        "bitrate_mbps": media["bitrate"] / 1e6,
    }  # fmt: skip
    # Positive when the picture stops before the sound does.
    out["video_short_of_audio_ms"] = 1000 * (media["audio_s"] - media["video_s"])
    if clicks := find(events, "record_click"):
        # Time between the two clicks that is not in the file.
        out["unrecorded_ms"] = (find(events, "stop_click")[0] - clicks[0]) / 1e6 - 1000 * media["video_s"]
    present: dict[int, int] = {}
    if (run / "present.csv").exists():
        with (run / "present.csv").open() as f:
            present = {int(r["id"]): int(r["present_qpc_ns"]) for r in csv.DictReader(f)}
    ids = [f[1] for f in frames]
    out["unreadable_ids"] = sum(i < 0 for i in ids)
    click = find(events, "record_click")
    if click and present:
        known = next((i for i in ids if i in present), None)
        if known is not None and len(present) > 1:
            # When the picture that opens the file was on screen, against the click.
            out["click_to_first_content_ms"] = (present[known] - click[0]) / 1e6
    if len(present) < 200 and len(present) > 1:
        # A slow source: when each picture first appears, against the tone that played with it.
        rate = round(1e9 / st.median(b - a for a, b in pairwise(sorted(present.values()))))
        first: dict[int, float] = {}
        for p, i in zip(pts, ids, strict=True):
            first.setdefault(i, p)
        with (run / "audio.csv").open() as f:
            tones = [float(r["onset_s"]) for r in csv.DictReader(f)]
        gaps_ms = [1000 * (near - p) for i, p in first.items() if i % rate == 0 and p > 1
                   for near in [min(tones, key=lambda t, p=p: abs(t - p))]]  # fmt: skip
        if gaps_ms:
            out["slow_picture_leads_tone_ms"] = st.median(gaps_ms)
            out["slow_pictures"] = len(gaps_ms)
    if len(present) < 200:
        return
    good = [(p, i) for p, i in zip(pts, ids, strict=True) if i in present]
    repeated = sum(b == a for (_, a), (_, b) in pairwise(good))
    backwards = sum(b < a for (_, a), (_, b) in pairwise(good))
    shown = {i for _, i in good}
    # Only ids the window really presented, between the first and last one recorded.
    expected = [i for i in present if good[0][1] <= i <= good[-1][1]]
    missing = sum(i not in shown for i in expected)
    out |= {
        "ids_expected": len(expected), "ids_missing": missing, "ids_repeated": repeated, "ids_backwards": backwards,
        "ids_missing_pct": 100 * missing / len(expected), "ids_repeated_pct": 100 * repeated / len(good),
        "ids_bad_pct": 100 * (missing + repeated) / len(expected),
    }  # fmt: skip
    # How unevenly motion plays back: content time against file time, constant offset removed.
    error = [present[i] / 1e6 - 1000 * p for p, i in good]
    centre = st.median(error)
    spread("content_jitter_ms", [abs(e - centre) for e in error], out)

    flashes = [p for (p, _, luma), before in zip(frames[1:], frames, strict=False) if luma > 200 >= before[2]]
    with (run / "audio.csv").open() as f:
        onsets = [float(r["onset_s"]) for r in csv.DictReader(f)]
    offsets = []
    for flash in flashes:
        near = min(onsets, key=lambda o: abs(o - flash), default=None)
        if near is not None and abs(near - flash) < 0.4:
            offsets.append(1000 * (near - flash))
    if len(offsets) >= 20:
        out |= {"av_marks": len(offsets), "av_start_ms": st.median(offsets[:10]), "av_end_ms": st.median(offsets[-10:])}
        out["av_drift_ms"] = out["av_end_ms"] - out["av_start_ms"]


def stages(run: Path, begin: int, end: int, out: Metrics) -> None:
    durations: dict[str, list[float]] = defaultdict(list)
    values: dict[str, list[int]] = defaultdict(list)
    for file in run.glob("trace_*.bin"):
        for start, duration, value, stage, _ in struct.iter_unpack("<qqqII", file.read_bytes()):
            if begin <= start <= end:
                durations[STAGES[stage]].append(duration / 1e6)
                values[STAGES[stage]].append(value)
    if not durations:
        return
    seconds = (end - begin) / 1e9
    for name, series in durations.items():
        if name not in ("pace", "mux_depth", "awaiting_audio"):
            spread(f"ms_{name}", series, out)
        out[f"rate_{name}"] = len(series) / seconds
    spread("ms_compositor_lag", [v / 1e6 for v in values["capture_callback"] if v > 0], out)
    pace = values["pace"]
    if pace:
        out |= {"pace_discarded_pct": 100 * sum(v < 0 for v in pace) / len(pace),
                "pace_duplicates": sum(v for v in pace if v > 0)}  # fmt: skip
    depth = [v for v in values["staging_copy"] if v >= 0]
    out["staging_dropped"] = sum(v < 0 for v in values["staging_copy"])
    spread("depth_encode", depth, out)
    spread("depth_mux", values["mux_depth"], out)
    out["awaiting_audio_frames"] = len(values["awaiting_audio"])


def cycles(samples: list[dict[str, Any]], events: list[dict[str, Any]], out: Metrics) -> None:
    """H: the engine's state just before each start, first against last."""
    clicks = find(events, "record_click")
    rows = []
    for click in clicks:
        before = [s for s in samples if s["ns"] < click and "engine" in s["roles"]]
        if before:
            rows.append(before[-1]["roles"])
    if len(rows) < 3:
        return
    for role in ("engine", "gui"):
        for key, scale in (("handles", 1), ("threads", 1), ("gdi", 1), ("private", 2**20)):
            series = [r[role][key] / scale for r in rows if role in r]
            # From the second cycle: the first one pays for caches that are kept on purpose.
            out[f"cycle_{role}_{key}_first"] = series[0]
            out[f"cycle_{role}_{key}_second"] = series[1]
            out[f"cycle_{role}_{key}_last"] = series[-1]
    out["cycles_completed"] = len(find(events, "finalized"))
    out["cycles_valid"] = sum(bool(e["result"].get("valid")) for e in events if e["event"] == "finalized")


def analyse(run: Path) -> Metrics:
    out: Metrics = {}
    events = json.loads((run / "events.json").read_text())
    samples = [json.loads(line) for line in (run / "samples.jsonl").read_text().splitlines() if line.endswith("}")]
    spawned = find(events, "spawned")
    for name in ("window_shown", "engine_ready", "first_preview_frame"):
        if at := find(events, name):
            out[f"{name}_ms"] = (at[0] - spawned[0]) / 1e6
    clicks, stops, done = (find(events, n) for n in ("record_click", "stop_click", "finalized"))
    if returned := find(events, "record_returned"):
        spread("start_returned_ms", [(r - c) / 1e6 for c, r in zip(clicks, returned, strict=False)], out)
    if done:
        spread("stop_to_file_ms", [(d - s) / 1e6 for s, d in zip(stops, done, strict=False)], out)
    if len(clicks) > 1:
        cycles(samples, events, out)
        begin, end = clicks[0], stops[-1]
    elif clicks and stops:
        begin, end = clicks[0] + 5_000_000_000, stops[0]  # steady state; start-up is timed above
        stats = next(e["stats"] for e in events if e["event"] == "stats") or {}
        for key in ("frames_captured", "frames_encoded", "frames_dropped", "frames_paced_out", "duplicates", "rung"):
            if isinstance(stats.get(key), int | float):
                out[f"engine_{key}"] = stats[key]
    else:
        begin, end = find(events, "measure_begin")[0], find(events, "measure_end")[0]
    out["errors"] = sum(e["event"] == "notified" for e in events)
    resources(samples, begin, end, out)
    stages(run, begin, end, out)
    if (run / "media.json").exists():
        picture(run, events, out)
    return out


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "results"
    table: dict[str, list[Metrics]] = defaultdict(list)
    for run in sorted(root.glob("*_*/run.json")):
        try:
            table[json.loads(run.read_text())["scenario"]].append(analyse(run.parent))
        except (StopIteration, IndexError, KeyError, ValueError) as error:
            print(f"{run.parent.name}: not usable ({type(error).__name__}: {error})")
    (root / "summary.json").write_text(json.dumps(table, indent=1))
    with (root / "summary.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["scenario", "metric", "runs", "median", "min", "max"])
        for scenario, runs in table.items():
            for metric in sorted({m for r in runs for m in r}):
                v = [r[metric] for r in runs if metric in r]
                writer.writerow([scenario, metric, len(v), *(f"{x:.4g}" if abs(x) < 1e4 else f"{x:.0f}"
                                                             for x in (st.median(v), min(v), max(v)))])  # fmt: skip
    print(f"{sum(map(len, table.values()))} runs -> {root / 'summary.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
