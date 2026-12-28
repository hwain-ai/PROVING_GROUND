"""Observe the first open of the isolated GEMINI.md copy and release immediately."""

import ctypes as c
from ctypes.wintypes import DWORD, HANDLE, BOOL, LPCWSTR
import threading
import time


class IO(c.Structure):
    _fields_ = [
        ("internal", c.c_size_t),
        ("high", c.c_size_t),
        ("offset", c.c_uint64),
        ("event", HANDLE),
    ]


kernel = c.WinDLL("kernel32", use_last_error=True)
ptr = c.c_void_p


def function(name, result, *args):
    f = getattr(kernel, name)
    f.restype = result
    f.argtypes = args
    return f


opener = function(
    "CreateFileW", HANDLE, LPCWSTR, DWORD, DWORD, ptr, DWORD, DWORD, HANDLE
)
make_event = function("CreateEventW", HANDLE, ptr, BOOL, BOOL, LPCWSTR)
request = function(
    "DeviceIoControl", BOOL, HANDLE, DWORD, ptr, DWORD, ptr, DWORD, ptr, ptr
)
wait = function("WaitForSingleObject", DWORD, HANDLE, DWORD)
close = function("CloseHandle", BOOL, HANDLE)


def observe(path, signal):
    # The level-1 oplock is released immediately after the first conflicting open.
    file = opener(str(path), 0x80000000, 7, None, 3, 0x40000000, None)
    if file == ptr(-1).value:
        raise c.WinError(c.get_last_error())
    event = make_event(None, True, False, None)
    op = IO(event=event)
    result = request(file, 0x90000, None, 0, None, 0, None, c.byref(op))
    err = c.get_last_error()
    if result or err != 997:
        close(file)
        close(event)
        raise RuntimeError("Could not watch evaluation copy", err)
    times = []
    done = threading.Event()

    def monitor():
        try:
            while not done.is_set():
                if wait(op.event, 100) == 0:
                    times.append(time.perf_counter())
                    signal.touch(exist_ok=False)
                    break
        finally:
            close(file)
            close(event)

    worker = threading.Thread(target=monitor, daemon=True)
    worker.start()

    def finish():
        done.set()
        worker.join()
        return times[0] if times else None

    return finish
