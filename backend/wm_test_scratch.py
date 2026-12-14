"""Test runs keep all their scratch in one folder in the checkout, .test-tmp (ignored by git), never in
the system temp folder: pytest's own capture files and tmp_path folders, the temp folder of the tests
and of every program they start, and the app's upload and working folders. A run removes it when it
ends, passed or failed; a run that was stopped hard can't, so the next run removes it when it starts.
WM_TEST_TMP puts it elsewhere: the test that checks all this runs a test session of its own, which
must leave this run's folder alone.

A pytest plugin loaded with `-p` (pytest.ini), not part of conftest.py: pytest opens its output capture
files before it reads conftest.py, and those go in the temp folder set here. The folder is removed
when the process ends (atexit), after pytest has closed those files."""

import atexit
import os
import shutil
import socket
import stat
import sys
import tempfile
import time
from pathlib import Path

import pytest

TEST_TMP = Path(os.environ.get("WM_TEST_TMP") or Path(__file__).resolve().parents[1] / ".test-tmp")


def _writable_then(func, path, _exc):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def _end_child_processes() -> int:
    """Ends the programs this run started that still run (a server or ffmpeg that outlived its test),
    so the files they hold open no longer keep the scratch folder. Returns how many it ended."""
    if os.name != "nt":
        return 0
    import ctypes
    from ctypes import wintypes
    from app.leftovers import _k32, _started

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("pid", wintypes.DWORD),
                    ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent", wintypes.DWORD), ("priority", ctypes.c_long), ("flags", wintypes.DWORD),
                    ("exe", ctypes.c_wchar * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    snap = k32.CreateToolhelp32Snapshot(2, 0)           # TH32CS_SNAPPROCESS
    entry, parents = Entry(dwSize=ctypes.sizeof(Entry)), {}
    more = k32.Process32FirstW(snap, ctypes.byref(entry))
    while more:
        parents[entry.pid] = entry.parent
        more = k32.Process32NextW(snap, ctypes.byref(entry))
    _k32.CloseHandle(snap)

    ended, todo = 0, [(os.getpid(), _started(_k32.GetCurrentProcess()))]
    while todo:
        parent, parent_started = todo.pop()
        for pid in [p for p, of in parents.items() if of == parent and p != parent]:
            handle = _k32.OpenProcess(0x1001, False, pid)   # PROCESS_TERMINATE | QUERY_LIMITED_INFORMATION
            if not handle:
                continue
            began = _started(handle)
            # Windows reuses process ids: a process older than its "parent" was started by another
            if began is not None and parent_started is not None and began >= parent_started:
                todo.append((pid, began))
                ended += bool(k32.TerminateProcess(handle, 1))
            _k32.CloseHandle(handle)
    return ended


def _remove_test_tmp(when: str) -> None:
    """Removes the scratch folder. Windows keeps a file for a moment after the program that had it open
    ends, so it tries again for a few seconds; then it ends what this run started and tries once more.
    What still can't go is reported, never turned into a failed run."""
    for last_try in (False, True):
        for _ in range(20):
            shutil.rmtree(TEST_TMP, onexc=_writable_then)
            if not TEST_TMP.exists():
                return
            time.sleep(0.25)
        if last_try or not _end_child_processes():
            break
    left = sum(1 for _ in TEST_TMP.rglob("*")) if TEST_TMP.exists() else 0
    print(f"\nwarning: couldn't remove the test scratch folder {TEST_TMP} {when} ({left} item(s) left, "
          f"probably still open in another program); remove it by hand", file=sys.stderr)


_remove_test_tmp("left by an earlier run")
_TEMP = TEST_TMP / "temp"
_TEMP.mkdir(parents=True, exist_ok=True)
# app.main wipes its upload dir on import; give tests their own so a running app keeps its files
os.environ.setdefault("WM_UPLOAD_DIR", str(TEST_TMP / "uploads"))
# ...and the app's working folder (runs' extracted audio, the Benchmark's tests): never the app's own,
# whatever the "Working folder" setting says. A test of that setting removes this in the test.
os.environ.setdefault("WM_WORK_DIR", str(TEST_TMP / "app-tmp"))
# ...and the server log's files (app.serverlog): never the app's own log folder.
os.environ.setdefault("WM_LOG_DIR", str(TEST_TMP / "logs"))
# ...and the port the CLI and MCP server talk to (actions.PORT): a free one, never the app's (8756 by
# default). Each command a test runs ends by sending its log entry there, and a running app would
# keep it in its own log.
with socket.socket() as _s:
    _s.bind(("127.0.0.1", 0))
    os.environ["WHISPERMERGER_PORT"] = str(_s.getsockname()[1])
# ...and clears the app's left-over folders in the temp folder: tests (and servers they start) get a
# temp folder of their own, so a test run never touches the folders of the servers on this machine.
# Python looks at TMPDIR first (Git Bash sets it), then TEMP, then TMP.
tempfile.tempdir = os.environ["TMPDIR"] = os.environ["TEMP"] = os.environ["TMP"] = str(_TEMP)
atexit.register(_remove_test_tmp, "at the end of the run")


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if not config.option.basetemp:                   # pytest's tmp_path folders, unless one was asked for
        config.option.basetemp = str(TEST_TMP / "pytest")
