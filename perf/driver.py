"""Runs the real FrameCapture GUI and presses its buttons on a schedule.

The window, the engine, the pipe and the overlay are the ones a user gets; only the clicks
are automated. ``time.perf_counter_ns`` is QueryPerformanceCounter, the clock the engine and
the test window stamp with, so all three logs line up without conversion.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from framecapture_gui.ipc.protocol import RecordingState
from framecapture_gui.main_window import MainWindow
from framecapture_gui.theme import load_stylesheet


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--spawned-ns", type=int, required=True)
    parser.add_argument("--warmup", type=float, default=30)
    parser.add_argument("--seconds", type=float, default=120)
    parser.add_argument("--cycles", type=int, default=0, help="0 = idle, N = N recordings of --seconds")
    parser.add_argument("--minimised", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING, filename=str(args.events) + ".log")
    events: list[dict[str, Any]] = [{"event": "spawned", "ns": args.spawned_ns}]

    def mark(event: str, **extra: Any) -> None:
        events.append({"event": event, "ns": time.perf_counter_ns(), "wall": time.time(), **extra})
        args.events.write_text(json.dumps(events), encoding="utf-8")

    app = QApplication(sys.argv[:1])
    app.setApplicationName("FrameCapture")
    app.setStyleSheet(load_stylesheet())
    window = MainWindow(args.engine, args.output_dir, output_directory_pinned=True)
    engine = window._engine
    window.show()
    app.processEvents()
    mark("window_shown")

    ready = {"engine": False, "frame": False}
    remaining = args.cycles

    def poll_start() -> None:
        if not ready["engine"] and engine.state is RecordingState.IDLE:
            ready["engine"] = True
            mark("engine_ready")
        if not ready["frame"] and window._preview.has_frame:
            ready["frame"] = True
            mark("first_preview_frame")
            starter.stop()

    starter = QTimer()
    starter.timeout.connect(poll_start)
    starter.start(5)

    def begin() -> None:
        if args.minimised:
            window.showMinimized()
        mark("measure_begin")
        if args.cycles == 0:
            QTimer.singleShot(int(args.seconds * 1000), finish)
        else:
            record()

    def record() -> None:
        mark("record_click")
        window._start_recording()
        mark("record_returned", state=str(engine.state))
        QTimer.singleShot(int(args.seconds * 1000), stop)

    def stop() -> None:
        mark("stats", stats=engine.get_stats())
        mark("stop_click")
        window._stop_recording()

    def finalized(result: dict[str, Any]) -> None:
        nonlocal remaining
        # The GUI hears this twice, as an event and as the reply to `stop_record`.
        if events[-1]["event"] == "finalized":
            return
        mark("finalized", result=result)
        remaining -= 1
        QTimer.singleShot(1500, record if remaining > 0 else finish)

    def finish() -> None:
        mark("measure_end")
        window.close()
        app.quit()

    engine.recording_finalized.connect(finalized)
    engine.notified.connect(lambda severity, text: mark("notified", severity=severity, text=text))
    QTimer.singleShot(int(args.warmup * 1000), begin)
    # A run that hangs must not hang the campaign.
    QTimer.singleShot(int((args.warmup + (args.seconds + 60) * max(1, args.cycles)) * 1000), app.quit)
    app.exec()
    mark("exited")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
