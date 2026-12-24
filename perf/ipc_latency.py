"""How long does a trivial engine command take, and which part of it waits?

    python perf/ipc_latency.py

Times `get_config` at random moments, the pipe write inside it, and how soon after the
engine's next unprompted message that write was let through.
"""

from __future__ import annotations

import random
import statistics as st
import time
from typing import Any

from run import BIN

from framecapture_gui.ipc.client import IpcClient
from framecapture_gui.ipc.lifecycle import EngineProcess
from framecapture_gui.ipc.protocol import Command


class TimedPipe:
    """The client's pipe object with its writes timed."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.writes: list[tuple[float, float]] = []

    def write(self, data: bytes) -> int:
        begin = time.perf_counter()
        count = self.inner.write(data)
        self.writes.append((begin, time.perf_counter()))
        return int(count)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def main() -> int:
    events: list[float] = []
    process = EngineProcess(BIN / "framecapture-engine.exe")
    process.start()
    client = IpcClient(process.session_id, on_event=lambda *_: events.append(time.perf_counter()))
    client.connect()
    client.handshake()
    pipe = TimedPipe(client._pipe)
    client._pipe = pipe  # type: ignore[assignment]
    time.sleep(2)
    totals = []
    for _ in range(100):
        time.sleep(random.uniform(0.05, 0.6))  # noqa: S311 -- timing jitter
        begin = time.perf_counter()
        client.request(Command.GET_CONFIG)
        totals.append(1000 * (time.perf_counter() - begin))
    writes = [1000 * (b - a) for a, b in pipe.writes]
    released = [1000 * min(abs(b - e) for e in events) for a, b in pipe.writes if b - a > 0.02]
    for name, series in (("command round trip", totals), ("pipe write alone", writes)):
        ordered = sorted(series)
        print(f"{name}: n {len(series)}, ms p50 {st.median(series):.1f} p95 {ordered[94]:.1f} max {ordered[-1]:.1f}")
    print(
        f"ms from an engine event to a blocked write's release: p50 {st.median(released):.2f} max {max(released):.2f}"
    )
    client.request(Command.SHUTDOWN)
    client.close()
    process.wait(10)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
