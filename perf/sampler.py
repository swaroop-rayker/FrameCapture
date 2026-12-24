"""Samples resources once a second, from its own process so its cost is not the app's.

One JSON object per line. CPU is accumulated time in 100 ns units; the analyser takes
differences. GPU figures are Windows' own ``GPU Engine`` counters.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import time
from collections import defaultdict
from ctypes import wintypes as w
from pathlib import Path
from typing import Any, ClassVar

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
pdh = ctypes.WinDLL("pdh")

k32.OpenProcess.restype = w.HANDLE
k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k32.CreateToolhelp32Snapshot.restype = w.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
for name in ("CloseHandle", "GetProcessTimes", "GetProcessIoCounters", "GetProcessHandleCount"):
    getattr(k32, name).argtypes = None
FT = ctypes.c_ulonglong


class PMC(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("faults", w.DWORD)] + [
        (n, ctypes.c_size_t) for n in ("peak_ws", "ws", "a", "b", "c", "d", "pagefile", "peak_pagefile", "private")
    ]


class PE32(ctypes.Structure):
    _fields_ = [
        ("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t),
        ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD), ("prio", ctypes.c_long),
        ("flags", w.DWORD), ("exe", w.WCHAR * 260),
    ]  # fmt: skip


class MEM(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("load", w.DWORD)] + [
        (n, ctypes.c_ulonglong) for n in ("total", "avail", "a", "b", "c", "d", "e")
    ]


class VALUE(ctypes.Structure):
    _fields_ = [("status", w.DWORD), ("value", ctypes.c_double)]


class ITEM(ctypes.Structure):
    _fields_ = [("name", w.LPWSTR), ("value", VALUE)]


def processes() -> dict[int, tuple[str, int, int]]:
    snap = k32.CreateToolhelp32Snapshot(2, 0)
    entry = PE32(size=ctypes.sizeof(PE32))
    out: dict[int, tuple[str, int, int]] = {}
    more = k32.Process32FirstW(w.HANDLE(snap), ctypes.byref(entry))
    while more:
        out[entry.pid] = (entry.exe.lower(), entry.threads, entry.parent)
        more = k32.Process32NextW(w.HANDLE(snap), ctypes.byref(entry))
    k32.CloseHandle(w.HANDLE(snap))
    return out


def sample_process(pid: int) -> dict[str, Any] | None:
    handle = k32.OpenProcess(0x0400 | 0x0010, False, pid)
    if not handle:
        return None
    h = w.HANDLE(handle)
    created, exited, kernel, user = FT(), FT(), FT(), FT()
    io = (ctypes.c_ulonglong * 6)()
    mem = PMC(cb=ctypes.sizeof(PMC))
    handles = w.DWORD()
    k32.GetProcessTimes(h, *(ctypes.byref(x) for x in (created, exited, kernel, user)))
    k32.GetProcessIoCounters(h, ctypes.byref(io))
    k32.GetProcessHandleCount(h, ctypes.byref(handles))
    psapi.GetProcessMemoryInfo(h, ctypes.byref(mem), mem.cb)
    row = {
        "cpu": kernel.value + user.value, "private": mem.private, "ws": mem.ws, "handles": handles.value,
        "gdi": user32.GetGuiResources(h, 0), "user": user32.GetGuiResources(h, 1), "written": io[4],
    }  # fmt: skip
    k32.CloseHandle(h)
    return row


class Counters:
    PATHS: ClassVar[dict[str, str]] = {
        "gpu": r"\GPU Engine(*)\Utilization Percentage",
        "vram": r"\GPU Process Memory(*)\Dedicated Usage",
        "shared": r"\GPU Process Memory(*)\Shared Usage",
        "temp": r"\Thermal Zone Information(*)\Temperature",
        "clock": r"\Processor Information(_Total)\% Processor Performance",
        "disk": r"\PhysicalDisk(*)\Disk Write Bytes/sec",
    }

    def __init__(self) -> None:
        self.query = w.HANDLE()
        pdh.PdhOpenQueryW(None, None, ctypes.byref(self.query))
        self.handles = {}
        for key, path in self.PATHS.items():
            counter = w.HANDLE()
            if pdh.PdhAddEnglishCounterW(self.query, path, None, ctypes.byref(counter)) == 0:
                self.handles[key] = counter
        pdh.PdhCollectQueryData(self.query)

    def read(self) -> dict[str, dict[str, float]]:
        pdh.PdhCollectQueryData(self.query)
        out: dict[str, dict[str, float]] = {}
        for key, counter in self.handles.items():
            size, count = w.DWORD(0), w.DWORD(0)
            pdh.PdhGetFormattedCounterArrayW(counter, 0x8200, ctypes.byref(size), ctypes.byref(count), None)
            if size.value == 0:
                continue
            buffer = ctypes.create_string_buffer(size.value)
            if pdh.PdhGetFormattedCounterArrayW(counter, 0x8200, ctypes.byref(size), ctypes.byref(count), buffer) != 0:
                continue
            items = ctypes.cast(buffer, ctypes.POINTER(ITEM))
            out[key] = {items[i].name: items[i].value.value for i in range(count.value) if items[i].value.status < 2}
        return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stop-file", type=Path, required=True)
    parser.add_argument("--gui-pid", type=int, default=0)
    args = parser.parse_args()

    counters = Counters()
    due = time.perf_counter()
    with args.out.open("w", encoding="utf-8") as out:
        while not args.stop_file.exists():
            due += 1
            time.sleep(max(0.0, due - time.perf_counter()))
            table = processes()
            wanted = {pid: "engine" for pid, (exe, _, _) in table.items() if exe == "framecapture-engine.exe"}
            wanted.update({pid: "window" for pid, (exe, _, _) in table.items() if exe == "fc_perf_window.exe"})
            # A venv's python.exe is a launcher; the interpreter doing the work is its child.
            if args.gui_pid:
                wanted.update({p: "gui" for p, (exe, _, parent) in table.items()
                               if exe == "python.exe" and args.gui_pid in (p, parent)})  # fmt: skip
            idle, kernel, user = FT(), FT(), FT()
            k32.GetSystemTimes(*(ctypes.byref(x) for x in (idle, kernel, user)))
            memory = MEM(cb=ctypes.sizeof(MEM))
            k32.GlobalMemoryStatusEx(ctypes.byref(memory))
            read = counters.read()

            roles: dict[str, dict[str, float]] = {}
            for pid, role in wanted.items():
                row = sample_process(pid)
                if row is None:
                    continue
                row["threads"] = table[pid][1]
                merged = roles.setdefault(role, defaultdict(float))
                for key, value in row.items():
                    merged[key] += value
            gpu: dict[str, float] = defaultdict(float)
            for instance, value in read.get("gpu", {}).items():
                parts = instance.split("_")
                role = wanted.get(int(parts[1]), "other")
                gpu[f"{role}|{parts[4]}|{instance.split('engtype_')[-1]}"] += value
            for key in ("vram", "shared"):
                for instance, value in read.get(key, {}).items():
                    role = wanted.get(int(instance.split("_")[1]))
                    if role:
                        roles.setdefault(role, defaultdict(float))[key] += value
            json.dump({
                "ns": time.perf_counter_ns(), "idle": idle.value, "busy": kernel.value + user.value - idle.value,
                "avail": memory.avail, "roles": roles, "gpu": {k: round(v, 3) for k, v in gpu.items() if v > 0.005},
                "temp": max(read.get("temp", {"": 0.0}).values(), default=0.0),
                "clock": next(iter(read.get("clock", {"": 0.0}).values()), 0.0),
            }, out)  # fmt: skip
            out.write("\n")
            out.flush()


if __name__ == "__main__":
    main()
