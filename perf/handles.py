"""Counts the engine's open handles by type while the app records repeatedly.

    python perf/handles.py [cycles]

Shows what kind of handle a leak is made of, which the plain count in H cannot.
"""

from __future__ import annotations

import ctypes
import json
import struct
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from run import BIN, CONFIG, HERE, PYTHON

NTDLL = ctypes.windll.ntdll


def type_names() -> dict[int, str]:
    size = ctypes.c_ulong()
    buffer = ctypes.create_string_buffer(1 << 16)
    if NTDLL.NtQueryObject(None, 3, buffer, len(buffer), ctypes.byref(size)) != 0:
        raise OSError("NtQueryObject failed")
    names, at = {}, 8
    for _ in range(struct.unpack_from("<I", buffer, 0)[0]):
        length, room = struct.unpack_from("<HH", buffer, at)
        names[buffer.raw[at + 90]] = buffer.raw[at + 104 : at + 104 + length].decode("utf-16-le")
        at += 104 + (room + 7) // 8 * 8
    return names


def snapshot(pid: int) -> Counter[int]:
    size = ctypes.c_ulong(1 << 24)
    while True:
        buffer = ctypes.create_string_buffer(size.value)
        status = NTDLL.NtQuerySystemInformation(64, buffer, len(buffer), ctypes.byref(size)) & 0xFFFFFFFF
        if status == 0:
            break
        if status != 0xC0000004:  # STATUS_INFO_LENGTH_MISMATCH
            raise OSError(f"NtQuerySystemInformation failed: {status:#x}")
        size.value += 1 << 20
    rows = struct.iter_unpack("<QQQIHHII", buffer.raw[16 : 16 + 40 * struct.unpack_from("<Q", buffer, 0)[0]])
    return Counter(row[5] for row in rows if row[1] == pid)


def engine_pid() -> int:
    query = ["tasklist", "/FI", "IMAGENAME eq framecapture-engine.exe", "/FO", "CSV", "/NH"]
    out = subprocess.run(query, capture_output=True, text=True).stdout
    return int(out.split('","')[1]) if "framecapture-engine" in out else 0


def main() -> int:
    cycles = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    names = type_names()
    saved = CONFIG.read_bytes()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        events = Path(folder) / "events.json"
        gui = subprocess.Popen(
            [PYTHON, str(HERE / "driver.py"), "--engine", str(BIN / "framecapture-engine.exe"),
             "--output-dir", folder, "--events", str(events), "--spawned-ns", str(time.perf_counter_ns()),
             "--warmup", "10", "--seconds", "3", "--cycles", str(cycles), "--minimised"])  # fmt: skip
        seen, rows = 0, []
        try:
            while gui.poll() is None:
                time.sleep(0.2)
                try:
                    done = sum(e["event"] == "finalized" for e in json.loads(events.read_text()))
                except (OSError, ValueError):
                    continue
                if done > seen and (pid := engine_pid()):
                    seen = done
                    time.sleep(0.8)  # the preview is back, the next recording has not begun
                    rows.append(snapshot(pid))
        finally:
            CONFIG.write_bytes(saved)
    print("recordings finished:", len(rows), "total handles:", [sum(r.values()) for r in rows])
    for kind in sorted(rows[-1], key=lambda k: rows[0][k] - rows[-1][k]):
        if rows[-1][kind] != rows[0][kind]:
            print(f"{names.get(kind, kind):24} {[r[kind] for r in rows]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
