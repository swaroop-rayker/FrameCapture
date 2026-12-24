"""The control pipe can send while it is waiting to receive (BUG-060)."""

from __future__ import annotations

import _winapi
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from framecapture_gui.ipc.pipe import OverlappedPipe

#: How long the server keeps quiet if nothing reaches it. Long enough to be unmistakable
#: beside a write that goes straight through, and short enough that a regression fails
#: rather than hangs.
_SILENCE_S = 1.5


@contextmanager
def _server() -> Iterator[tuple[str, int]]:
    path = rf"\\.\pipe\framecapture-test-{uuid.uuid4().hex}"
    handle = _winapi.CreateNamedPipe(
        path, _winapi.PIPE_ACCESS_DUPLEX, _winapi.PIPE_WAIT, 1, 65536, 65536, 0, _winapi.NULL
    )
    try:
        yield path, handle
    finally:
        _winapi.CloseHandle(handle)


def test_a_write_is_not_held_up_by_a_read_that_is_waiting() -> None:
    with _server() as (path, server):
        pipe = OverlappedPipe(path)
        received: list[bytes] = []
        reader = threading.Thread(target=lambda: received.append(pipe.read(4096)), daemon=True)
        reader.start()
        time.sleep(0.1)  # the read is outstanding, and the server has said nothing

        # Ends the wait of a client that cannot do both at once, so it fails instead of hanging.
        rescue = threading.Timer(_SILENCE_S, lambda: _winapi.WriteFile(server, b"late"))
        rescue.start()
        began = time.perf_counter()
        pipe.write(b"request")
        elapsed = time.perf_counter() - began
        rescue.cancel()

        assert elapsed < _SILENCE_S / 3, f"the write waited {elapsed * 1000:.0f} ms for the server to speak"
        assert _winapi.ReadFile(server, 64)[0] == b"request"
        _winapi.WriteFile(server, b"reply")
        reader.join(2)
        assert received == [b"reply"]
        pipe.close()


def test_a_long_message_arrives_whole() -> None:
    with _server() as (path, server):
        pipe = OverlappedPipe(path)
        message = bytes(range(256)) * 1024  # four times the pipe's own buffer
        writer = threading.Thread(target=pipe.write, args=(message,), daemon=True)
        writer.start()
        got = b""
        while len(got) < len(message):
            got += _winapi.ReadFile(server, 65536)[0]
        writer.join(2)
        assert got == message
        pipe.close()


def test_the_engine_going_away_reads_as_the_end_of_the_stream() -> None:
    with _server() as (path, _):
        pipe = OverlappedPipe(path)
    assert pipe.read(64) == b""
    pipe.close()
    pipe.close()  # idempotent


def test_a_pipe_that_does_not_exist_yet_is_an_oserror() -> None:
    # `IpcClient.connect` retries on exactly this while the engine starts.
    with pytest.raises(OSError):
        OverlappedPipe(rf"\\.\pipe\framecapture-test-{uuid.uuid4().hex}")
