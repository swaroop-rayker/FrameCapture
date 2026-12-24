"""Runs the automatable scenarios of perf/PLAN.md and writes raw data to perf/results/.

Each run is its own directory: samples.jsonl, events.json, present.csv, trace_*.bin, and
after decoding video.csv, audio.csv and media.json. ``analyze.py`` reads only those.

The display must be on and unlocked, and nothing else should be using the machine.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = HERE.parent / "build" / "windows-msvc-release" / "bin"
CONFIG = Path(os.environ["LOCALAPPDATA"]) / "FrameCapture" / "config.toml"
PYTHON = sys.executable


@dataclass(frozen=True)
class Scenario:
    seconds: float = 120
    warmup: float = 30
    app: bool = True
    cycles: int = 1
    minimised: bool = True
    window: tuple[str, ...] = ()
    trace: bool = False
    hz: int = 0
    backend: str = "auto"


MOTION = ("--fps", "60", "--beep")
SCENARIOS: dict[str, Scenario] = {
    "A": Scenario(app=False),
    "B": Scenario(cycles=0, minimised=False),
    "Bmin": Scenario(cycles=0, window=("--static",)),
    "C": Scenario(window=("--static",)),
    "D": Scenario(window=MOTION),
    "Dtrace": Scenario(window=MOTION, trace=True),
    "G60": Scenario(window=MOTION, trace=True, hz=60),
    # D again through Desktop Duplication, to tell a capture-API limit from an engine one.
    "Ddda": Scenario(window=MOTION, trace=True, backend="dda"),
    # Two pictures a second, so almost every frame in the file is a filler: which picture do they show?
    "Slow": Scenario(seconds=30, warmup=10, window=("--fps", "2", "--beep"), trace=True),
    # A source faster than the recording, as a game is: what do the surplus frames cost?
    "Fast": Scenario(window=("--fps", "144"), trace=True),
    "H": Scenario(seconds=5, cycles=20, window=MOTION),
    "I": Scenario(seconds=1800, window=MOTION),
}
ROUND = ("A", "B", "Bmin", "C", "D", "Dtrace", "G60", "Ddda", "Slow")


class DEVMODE(ctypes.Structure):
    _fields_ = [
        ("name", w.WCHAR * 32), ("spec", w.WORD), ("driver", w.WORD), ("size", w.WORD), ("extra", w.WORD),
        ("fields", w.DWORD), ("union", ctypes.c_byte * 16), ("color", ctypes.c_short), ("duplex", ctypes.c_short),
        ("yres", ctypes.c_short), ("tt", ctypes.c_short), ("collate", ctypes.c_short), ("form", w.WCHAR * 32),
        ("logpixels", w.WORD), ("bpp", w.DWORD), ("width", w.DWORD), ("height", w.DWORD), ("flags", w.DWORD),
        ("hz", w.DWORD), ("rest", w.DWORD * 8),
    ]  # fmt: skip


def refresh_rate() -> int:
    mode = DEVMODE(size=ctypes.sizeof(DEVMODE))
    ctypes.windll.user32.EnumDisplaySettingsW(None, -1, ctypes.byref(mode))
    return int(mode.hz)


def set_refresh(hz: int) -> None:
    """Changes the rate for this session only; 0 restores the saved setting."""
    if hz == 0:
        ctypes.windll.user32.ChangeDisplaySettingsW(None, 0)
    else:
        mode = DEVMODE(size=ctypes.sizeof(DEVMODE), fields=0x400000, hz=hz)
        if ctypes.windll.user32.ChangeDisplaySettingsW(ctypes.byref(mode), 0) != 0:
            raise RuntimeError(f"the display refused {hz} Hz")
    time.sleep(3)


def environment_problem() -> str | None:
    power = (ctypes.c_ubyte * 12)()
    ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power))
    if power[0] != 1:
        return "the laptop is on battery"
    listing = subprocess.run(["tasklist"], capture_output=True, text=True).stdout
    if "LogonUI.exe" in listing:
        return "the screen is locked"
    return "FrameCapture is already running" if "framecapture-engine" in listing else None


def run_one(name: str, number: int, root: Path, engine: Path, scenario: Scenario) -> Path:
    out = root / f"{name}_{number}"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    total = scenario.warmup + (scenario.seconds + (8 if scenario.cycles > 1 else 0)) * max(1, scenario.cycles)
    env = {**os.environ, **({"FC_PERF_TRACE": str(out)} if scenario.trace else {})}
    text = CONFIG.read_text(encoding="utf-8")
    CONFIG.write_text(
        re.sub(r"capture_backend = '\w+'", f"capture_backend = '{scenario.backend}'", text), encoding="utf-8"
    )
    children: list[subprocess.Popen[bytes]] = []
    hz_before = refresh_rate()
    try:
        if scenario.hz:
            set_refresh(scenario.hz)
        if scenario.window:
            # Up before the app and down after it, so every measured second has a known picture.
            children.append(subprocess.Popen(
                [str(BIN / "fc_perf_window.exe"), "--seconds", str(total + 25), "--log", str(out / "present.csv"),
                 *scenario.window]))  # fmt: skip
            time.sleep(1)
        gui = None
        if scenario.app:
            gui = subprocess.Popen(
                [PYTHON, str(HERE / "driver.py"), "--engine", str(engine), "--output-dir", str(out / "rec"),
                 "--events", str(out / "events.json"), "--spawned-ns", str(time.perf_counter_ns()),
                 "--warmup", str(scenario.warmup), "--seconds", str(scenario.seconds),
                 "--cycles", str(scenario.cycles), *(["--minimised"] if scenario.minimised else [])],
                env=env)  # fmt: skip
        sampler = subprocess.Popen(
            [PYTHON, str(HERE / "sampler.py"), "--out", str(out / "samples.jsonl"), "--stop-file", str(out / "stop"),
             "--gui-pid", str(gui.pid if gui else 0)])  # fmt: skip
        children.append(sampler)
        if gui is None:
            begin = time.perf_counter_ns()
            time.sleep(scenario.seconds)
            (out / "events.json").write_text(
                json.dumps(
                    [{"event": "measure_begin", "ns": begin}, {"event": "measure_end", "ns": time.perf_counter_ns()}]
                )
            )
        else:
            gui.wait(timeout=total + 180)
            if gui.returncode != 0:
                print(f"  driver exited {gui.returncode}", flush=True)
        (out / "stop").touch()
        sampler.wait(timeout=20)
        for child in children:
            # The window's length is an upper bound; quick finalizes leave it well ahead of the driver.
            child.wait(timeout=total + 60)
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
        if scenario.hz:
            set_refresh(0)
    (out / "run.json").write_text(json.dumps(
        {"scenario": name, "run": number, "seconds": scenario.seconds, "trace": scenario.trace,
         "hz": scenario.hz or hz_before, "backend": scenario.backend, "engine": str(engine)}))  # fmt: skip
    return out


def decode(out: Path, keep: bool) -> None:
    """After the measurement, never during it."""
    files = sorted((out / "rec").glob("*.m*"))
    if len(files) != 1:
        return  # H is judged on resources, not on twenty short files
    command = [str(BIN / "fc_perf_decode.exe"), str(files[0]), str(out / "video.csv"), str(out / "audio.csv")]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode == 0:
        (out / "media.json").write_text(json.dumps({**json.loads(done.stdout), "bytes": files[0].stat().st_size}))
    else:
        print(f"  decode failed: {done.stderr.strip()}", flush=True)
    if not keep:
        shutil.rmtree(out / "rec")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenarios", default="round", help="comma list, 'round' (all but H and I) or 'all'")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--first", type=int, default=1, help="number the runs from here")
    parser.add_argument("--quick", action="store_true", help="10 s runs, to check the harness and nothing else")
    parser.add_argument("--seconds", type=float, help="shorten long scenarios to this, for checking one fix")
    parser.add_argument("--engine", type=Path, default=BIN / "framecapture-engine.exe")
    parser.add_argument("--results", type=Path, default=HERE / "results")
    parser.add_argument("--keep", action="store_true", help="keep the recordings")
    args = parser.parse_args()

    names = {"round": ROUND, "all": (*ROUND, "H", "I")}.get(args.scenarios, tuple(args.scenarios.split(",")))
    if problem := environment_problem():
        print(f"not started: {problem}")
        return 1
    # The app saves overlay positions and view settings. The user's own are put back.
    saved = CONFIG.read_bytes() if CONFIG.exists() else None
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000003)  # keep the display on
    try:
        # Interleaved, so slow drift in the machine is spread over every scenario.
        for number in range(args.first, args.first + args.runs):
            for name in names:
                if problem := environment_problem():
                    print(f"stopped before {name}_{number}: {problem}")
                    return 1
                scenario = SCENARIOS[name]
                if args.quick:
                    scenario = Scenario(**{**scenario.__dict__, "seconds": min(10, scenario.seconds), "warmup": 5,
                                           "cycles": min(3, scenario.cycles)})  # fmt: skip
                elif args.seconds:
                    scenario = Scenario(**{**scenario.__dict__, "seconds": min(args.seconds, scenario.seconds),
                                           "warmup": min(10, scenario.warmup)})  # fmt: skip
                print(f"{time.strftime('%H:%M:%S')} {name}_{number}", flush=True)
                decode(run_one(name, number, args.results, args.engine, scenario), args.keep)
    finally:
        if saved is not None:
            CONFIG.write_bytes(saved)
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
    print("done", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
