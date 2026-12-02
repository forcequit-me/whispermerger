"""What a server that stopped leaves behind: its folders in the system temp folder, and the ffmpeg
it started.

Temp folders. Each folder the app makes in the system temp folder names its owner: the process id
and the moment that process started (`owned`). Windows reuses process ids, but not an id together
with its start time, so a folder whose owner is no longer running is nobody's, and a starting server
removes it (`clear_left_over`). Several servers and test runs can share the temp folder: one still
running keeps its folders, whatever their age. A folder made before folders named their owner (or
by a copy of the app from before then) has no owner in its name: it is removed only once nothing in
it has changed for UNOWNED_HOURS.

ffmpeg. An extraction's ffmpeg is a program of its own and would run on to the end of its file
after a server that crashed, was ended from Task Manager or by Ctrl+C. `tie` puts it in a Windows
job object that only this server holds open and that ends everything in it when it closes; Windows
closes it when the server process ends, however it ends. The server itself is not in that job, so
it still outlives the program that started it.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

PREFIXES = ("wm_pipe_", "wm_perfile_", "wm_bench_", "wm_diar_")   # the app's folders in the temp folder
UNOWNED_HOURS = 24          # a folder that names no owner is removed once unchanged this long

if os.name == "nt":
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.GetCurrentProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    class _BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

_QUERY_LIMITED = 0x1000         # PROCESS_QUERY_LIMITED_INFORMATION
_NO_SUCH_PROCESS = 87           # ERROR_INVALID_PARAMETER, from OpenProcess on an id nothing has
_STILL_ACTIVE = 259
_KILL_ON_JOB_CLOSE = 0x2000     # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
_EXTENDED_LIMITS = 9            # JobObjectExtendedLimitInformation


def _started(handle) -> Optional[int]:
    """When the process behind `handle` started (Windows' 100 ns ticks), None if Windows won't say."""
    times = [wintypes.FILETIME() for _ in range(4)]
    if not _k32.GetProcessTimes(handle, *map(ctypes.byref, times)):
        return None
    return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime


def _running(pid: int, started: int) -> bool:
    """Whether the process that started at `started` with id `pid` still runs. When it can't be told
    (no rights to ask, Windows doesn't answer), it counts as running: its folder is kept."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            pass
        return True
    handle = _k32.OpenProcess(_QUERY_LIMITED, False, pid)
    if not handle:
        return ctypes.get_last_error() != _NO_SUCH_PROCESS
    try:
        began = _started(handle)
        if began is None:
            return True
        if began != started:                 # the id is another process's now
            return False
        code = wintypes.DWORD()
        return not _k32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == _STILL_ACTIVE
    finally:
        _k32.CloseHandle(handle)


_OWNER = f"o{os.getpid()}-{(_started(_k32.GetCurrentProcess()) if os.name == 'nt' else 0) or 0}"
_NAME = re.compile(r"^(?:%s)(?:o(\d+)-(\d+)_)?[a-z0-9_]+$" % "|".join(map(re.escape, PREFIXES)))


def owned(prefix: str) -> str:
    """`prefix` (one of PREFIXES) with this process named as the owner, for tempfile's prefix=."""
    return f"{prefix}{_OWNER}_"


def _newest_and_size(path: str) -> tuple[float, int]:
    """The latest change to the folder or anything in it, and the bytes of its files."""
    newest, size = os.stat(path).st_mtime, 0
    for here, _, files in os.walk(path):
        newest = max(newest, os.stat(here).st_mtime)
        for name in files:
            st = os.stat(os.path.join(here, name))
            newest, size = max(newest, st.st_mtime), size + st.st_size
    return newest, size


def clear_left_over(root: Optional[str | Path] = None, now: Optional[float] = None) -> list[str]:
    """Remove the app's folders in the temp folder (or `root`) that are nobody's: their owner no
    longer runs, or they name no owner and haven't changed for UNOWNED_HOURS. What it removed, and
    what it couldn't (a file in it still open), goes to the server log. Returns the removed names."""
    root = Path(root or tempfile.gettempdir())
    now = time.time() if now is None else now
    removed, stuck, freed = [], [], 0
    try:
        entries = [e for e in os.scandir(root) if _NAME.match(e.name) and e.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    for entry in entries:
        owner = _NAME.match(entry.name)
        if owner.group(1) and _running(int(owner.group(1)), int(owner.group(2))):
            continue
        try:
            newest, size = _newest_and_size(entry.path)
        except OSError:                      # changing as it's read: someone is using it
            continue
        if not owner.group(1) and now - newest < UNOWNED_HOURS * 3600:
            continue
        shutil.rmtree(entry.path, ignore_errors=True)
        if os.path.exists(entry.path):
            stuck.append(entry.name)
        else:
            removed.append(entry.name)
            freed += size
    if removed:
        print(f"[startup] removed {len(removed)} temp folder(s) left by servers no longer running "
              f"({freed / 1e9:.2f} GB) from {root}: {', '.join(removed)}", file=sys.stderr, flush=True)
    if stuck:
        print(f"[startup] couldn't remove all of {len(stuck)} left-over temp folder(s) in {root} "
              f"(a file in it is still open): {', '.join(stuck)}", file=sys.stderr, flush=True)
    return removed


def clear_left_over_soon() -> None:
    """clear_left_over on a thread of its own, so the server's start doesn't wait for it."""
    threading.Thread(target=clear_left_over, name="clear-left-over", daemon=True).start()


_job = None                 # the job object ffmpeg is tied to (0 when it couldn't be made)
_job_lock = threading.Lock()
_told = False               # a failure to tie is logged once


def _say_once(msg: str) -> None:
    global _told
    if not _told:
        _told = True
        print(f"[ffmpeg] {msg}: an ffmpeg running when the server is ended could run on after it",
              file=sys.stderr, flush=True)


def _new_job():
    job = _k32.CreateJobObjectW(None, None)          # its handle isn't inherited, so only we hold it
    if not job:
        _say_once(f"couldn't make a job object (error {ctypes.get_last_error()})")
        return 0
    limits = _ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
    if not _k32.SetInformationJobObject(job, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
        _say_once(f"couldn't set up the job object (error {ctypes.get_last_error()})")
        _k32.CloseHandle(job)
        return 0
    return job


def tie(proc) -> None:
    """End `proc` (a subprocess.Popen) when this server process ends, however it ends. Windows only;
    when it can't be done, the server log says so once and the program runs as before."""
    global _job
    if os.name != "nt":
        return
    with _job_lock:
        if _job is None:
            _job = _new_job()
        job = _job
    if job and not _k32.AssignProcessToJobObject(job, int(proc._handle)) and proc.poll() is None:
        _say_once(f"couldn't tie ffmpeg to the server (error {ctypes.get_last_error()})")
