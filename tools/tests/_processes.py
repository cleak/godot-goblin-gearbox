"""Is a process still there? For the tests that kill process trees. Not a test module."""

from __future__ import annotations

import os
import time
from pathlib import Path

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _KERNEL32.OpenProcess.restype = wintypes.HANDLE
    _KERNEL32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _KERNEL32.WaitForSingleObject.restype = wintypes.DWORD
    _KERNEL32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _SYNCHRONIZE = 0x00100000
    _WAIT_TIMEOUT = 0x102
    # Process id -> a handle on the process first seen running under it. Windows gives a
    # process id out again once its process is gone, and a list of process ids (tasklist)
    # cannot tell the newcomer from the process a test waits for. An open handle is that
    # one process, and keeps its id from being given out again until the handle is closed.
    _watched: dict[int, int] = {}

    def _alive_windows(pid: int) -> bool:
        handle = _watched.get(pid)
        if handle is None:
            handle = _KERNEL32.OpenProcess(_SYNCHRONIZE, False, pid)
            if not handle:
                return False  # no such process, or one that is not this user's to ask
            _watched[pid] = handle
        if _KERNEL32.WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT:
            return True
        # Ended. Let go: the id is free for another process, and for another question.
        _KERNEL32.CloseHandle(handle)
        del _watched[pid]
        return False


def alive(pid: int) -> bool:
    """True while `pid` runs. On Linux a process that has ended and that nobody has
    waited for yet (state Z) counts as gone: it runs nothing and holds nothing. On
    Windows the answer is about the process first seen under that id, until it has ended:
    ask while it runs (as the tests do before they kill) and no later process is taken
    for it."""
    if os.name == "nt":
        return _alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return False  # the number is another user's process now
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        # No /proc (macOS): the signal was accepted. With one, the process was waited
        # for between the signal and this read: gone.
        return not os.path.isdir("/proc/self")
    # "<pid> (<name>) <state> ...": the name may hold blanks and brackets.
    return stat.rpartition(")")[2].split()[:1] not in (["Z"], ["X"])


def wait_gone(pid: int, seconds: float = 20.0) -> bool:
    """True once `pid` is gone; False when it still runs after `seconds`."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return False
