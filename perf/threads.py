"""CPU time of each engine thread during one recording of the D pattern.

python perf/threads.py
"""

from __future__ import annotations

import ctypes
import subprocess
import tempfile
import time
from collections import defaultdict
from ctypes import wintypes as w
from pathlib import Path

from handles import engine_pid
from run import BIN, CONFIG, HERE, PYTHON

K32 = ctypes.WinDLL("kernel32")
K32.OpenThread.restype = K32.CreateToolhelp32Snapshot.restype = w.HANDLE
K32.CloseHandle.argtypes = [w.HANDLE]
K32.LocalFree.argtypes = [w.LPVOID]


class ThreadEntry(ctypes.Structure):
    _fields_ = [(n, w.DWORD) for n in ("size", "usage", "tid", "pid", "base", "delta", "flags")]


def thread_times(pid: int) -> dict[tuple[int, str], float]:
    """Seconds of CPU by (thread id, name)."""
    out = {}
    snapshot = w.HANDLE(K32.CreateToolhelp32Snapshot(4, 0))
    entry = ThreadEntry(size=ctypes.sizeof(ThreadEntry))
    more = K32.Thread32First(snapshot, ctypes.byref(entry))
    while more:
        if entry.pid == pid and (handle := K32.OpenThread(0x0800, False, entry.tid)):
            times = (ctypes.c_uint64 * 4)()
            at = [ctypes.byref(times, 8 * i) for i in range(4)]
            name = w.LPWSTR()
            K32.GetThreadTimes(w.HANDLE(handle), *at)
            K32.GetThreadDescription(w.HANDLE(handle), ctypes.byref(name))
            out[(entry.tid, name.value or "(unnamed: Windows or driver)")] = (times[2] + times[3]) / 1e7
            K32.LocalFree(name)
            K32.CloseHandle(handle)
        more = K32.Thread32Next(snapshot, ctypes.byref(entry))
    K32.CloseHandle(snapshot)
    return out


def main() -> int:
    saved = CONFIG.read_bytes()
    window = subprocess.Popen([str(BIN / "fc_perf_window.exe"), "--seconds", "60", "--fps", "60", "--beep"])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        events = Path(folder) / "events.json"
        gui = subprocess.Popen(
            [PYTHON, str(HERE / "driver.py"), "--engine", str(BIN / "framecapture-engine.exe"),
             "--output-dir", folder, "--events", str(events), "--spawned-ns", str(time.perf_counter_ns()),
             "--warmup", "8", "--seconds", "38", "--cycles", "1", "--minimised"])  # fmt: skip
        try:
            while not events.exists() or "record_returned" not in events.read_text():
                time.sleep(0.5)
            time.sleep(3)
            pid = engine_pid()
            begin, before = time.perf_counter(), thread_times(pid)
            time.sleep(30)
            wall, after = time.perf_counter() - begin, thread_times(pid)
            gui.wait(60)
            window.wait(60)
        finally:
            CONFIG.write_bytes(saved)
    share: dict[str, float] = defaultdict(float)
    for key, used in after.items():
        share[key[1]] += 100 * (used - before.get(key, 0.0)) / wall
    print(f"percent of one core over {wall:.0f} s; total {sum(share.values()):.2f}")
    for name, value in sorted(share.items(), key=lambda i: -i[1]):
        if value >= 0.05:
            print(f"{value:6.2f}  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
