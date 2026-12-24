"""A named-pipe handle that can be read and written at the same time.

Python's ``open`` creates a *synchronous* handle, and Windows runs one operation at a time
on one of those. The client keeps a read outstanding for as long as it is connected, so
every request waited for the engine to say something unprompted before it was even sent:
up to 500 ms each, the interval of the ``stats`` event (BUG-060). An overlapped handle has
no such queue.

``ctypes`` rather than ``pywin32``, for the reason ``lifecycle.py`` gives.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

_GENERIC_READ_WRITE = 0xC0000000
_OPEN_EXISTING = 3
_FILE_FLAG_OVERLAPPED = 0x40000000
_INVALID_HANDLE = ctypes.c_void_p(-1).value

_ERROR_BROKEN_PIPE = 109
_ERROR_PIPE_NOT_CONNECTED = 233
_ERROR_IO_PENDING = 997
#: What a read reports once the engine has gone. An end of stream, not a failure.
_PEER_GONE = (_ERROR_BROKEN_PIPE, _ERROR_PIPE_NOT_CONNECTED)

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _Overlapped(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]  # fmt: skip
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateEventW.restype = wintypes.HANDLE
for _transfer in (_kernel32.ReadFile, _kernel32.WriteFile):
    _transfer.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    _transfer.restype = wintypes.BOOL
_kernel32.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
_kernel32.GetOverlappedResult.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


class OverlappedPipe:
    """One reader and one writer at a time, independently of each other.

    Two concurrent reads, or two concurrent writes, are the caller's to prevent: each
    direction has a single event. ``IpcClient`` has one reader thread and a write lock.
    """

    def __init__(self, path: str) -> None:
        """Raises ``OSError`` when the pipe does not exist yet or is taken."""
        self._read_event = self._create_event()
        try:
            self._write_event = self._create_event()
        except OSError:
            _kernel32.CloseHandle(self._read_event)
            raise
        self._handle = _kernel32.CreateFileW(
            path, _GENERIC_READ_WRITE, 0, None, _OPEN_EXISTING, _FILE_FLAG_OVERLAPPED, None
        )
        if self._handle == _INVALID_HANDLE:
            error = ctypes.WinError(ctypes.get_last_error())
            _kernel32.CloseHandle(self._read_event)
            _kernel32.CloseHandle(self._write_event)
            raise error
        self._closed = False

    @staticmethod
    def _create_event() -> int:
        # Manual reset: `GetOverlappedResult` waits on it, and the next transfer resets it.
        event = _kernel32.CreateEventW(None, True, False, None)
        if not event:
            raise ctypes.WinError(ctypes.get_last_error())
        return int(event)

    def read(self, size: int) -> bytes:
        """Whatever arrives next, up to ``size`` bytes. Empty when the engine has gone."""
        buffer = ctypes.create_string_buffer(size)
        try:
            count = self._transfer(_kernel32.ReadFile, buffer, size, self._read_event)
        except OSError as error:
            if error.winerror in _PEER_GONE:
                return b""
            raise
        return buffer.raw[:count]

    def write(self, data: bytes) -> int:
        """Sends all of ``data``; a byte-mode pipe may take it in pieces."""
        sent = 0
        while sent < len(data):
            rest = data[sent:]
            count = self._transfer(_kernel32.WriteFile, rest, len(rest), self._write_event)
            if count == 0:
                raise BrokenPipeError("the control pipe accepted nothing")
            sent += count
        return sent

    def _transfer(self, operation: ctypes._NamedFuncPointer, buffer: object, size: int, event: int) -> int:
        # `buffer` and `overlapped` must outlive the operation, and do: nothing here returns
        # while Windows may still write to them.
        overlapped = _Overlapped(hEvent=event)
        count = wintypes.DWORD()
        if not operation(self._handle, buffer, size, None, ctypes.byref(overlapped)):
            error = ctypes.get_last_error()
            if error != _ERROR_IO_PENDING:
                raise ctypes.WinError(error)
        if not _kernel32.GetOverlappedResult(self._handle, ctypes.byref(overlapped), ctypes.byref(count), True):
            raise ctypes.WinError(ctypes.get_last_error())
        return int(count.value)

    def close(self) -> None:
        """Idempotent. Not to be called while a read is outstanding (see ``client``)."""
        if self._closed:
            return
        self._closed = True
        for handle in (self._handle, self._read_event, self._write_event):
            _kernel32.CloseHandle(handle)
