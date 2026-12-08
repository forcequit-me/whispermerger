"""What a server leaves behind when it stops: a starting server removes the app's temp folders that
are nobody's (their owner no longer runs, or they name no owner and are old), never one a running
server or test still uses; and an ffmpeg the server started ends when the server process ends,
however it ends (ended hard, Ctrl+C), also when the server already sits in a job object of its own.

The servers here are real processes of this test: a slow "extraction" is the real ffmpeg reading a
generated silent input at its real-time rate (-re), so it runs as long as needed with little load.
Nothing is played; no GPU, no download."""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from app import NO_WINDOW, extract, leftovers
from app.extract import ExtractionStopped

pytestmark = pytest.mark.skipif(os.name != "nt", reason="the app runs on Windows")

BACKEND = Path(__file__).resolve().parents[1]
LIMIT = leftovers.UNOWNED_HOURS * 3600      # how long a folder that names no owner is kept

# ffmpeg writing silence at the rate it would play, for up to 2 minutes: a slow extraction.
SLOW = ["ffmpeg", "-y", "-re", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "120"]


# --- which folders are nobody's -------------------------------------------------------------------

def _owned_by(proc: subprocess.Popen) -> str:
    """The owner part of a folder name for `proc` (it must still run when this is called)."""
    return f"o{proc.pid}-{leftovers._started(int(proc._handle))}_"


def _folder(root: Path, name: str, age: float = 0.0) -> Path:
    """A folder with a file in it, last changed `age` seconds ago."""
    d = root / name
    d.mkdir()
    (d / "track_0.wav").write_bytes(b"\0" * 1000)
    then = time.time() - age
    for p in (d / "track_0.wav", d):
        os.utime(p, (then, then))
    return d


@pytest.fixture
def ended():
    """A process that has ended: its folders are nobody's."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"], creationflags=NO_WINDOW)
    owner = _owned_by(proc)
    proc.wait()
    return owner


@pytest.fixture
def alive():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=NO_WINDOW)
    yield proc
    proc.kill()
    proc.wait()


def test_a_folder_whose_owner_ended_is_removed_whatever_its_age(tmp_path, ended):
    a = _folder(tmp_path, f"wm_pipe_{ended}abcd1234")
    b = _folder(tmp_path, f"wm_perfile_{ended}efgh5678", age=60)
    assert sorted(leftovers.clear_left_over(tmp_path)) == sorted([a.name, b.name])
    assert not a.exists() and not b.exists()


def test_a_folder_of_a_process_still_running_is_kept_even_when_old(tmp_path, alive):
    theirs = _folder(tmp_path, f"wm_pipe_{_owned_by(alive)}abcd1234", age=10 * LIMIT)
    ours = Path(tempfile.mkdtemp(prefix=leftovers.owned("wm_bench_"), dir=tmp_path))
    os.utime(ours, (time.time() - 10 * LIMIT,) * 2)
    assert leftovers.clear_left_over(tmp_path) == []
    assert theirs.exists() and ours.exists()


def test_a_reused_process_id_does_not_keep_a_folder(tmp_path, alive):
    # The id runs, but it isn't the process that made the folder: that one started at another time.
    d = _folder(tmp_path, f"wm_diar_o{alive.pid}-12345_abcd1234")
    assert leftovers.clear_left_over(tmp_path) == [d.name]


def test_a_folder_naming_no_owner_is_removed_only_once_unchanged_for_the_limit(tmp_path):
    old = _folder(tmp_path, "wm_pipe_abcd1234", age=LIMIT + 60)
    recent = _folder(tmp_path, "wm_pipe_efgh5678", age=LIMIT - 600)
    written_to = _folder(tmp_path, "wm_perfile_ijkl9012", age=3 * LIMIT)
    (written_to / "track_1.wav").write_bytes(b"\0")               # something in it changed just now
    os.utime(written_to, (time.time() - 3 * LIMIT,) * 2)
    assert leftovers.clear_left_over(tmp_path) == [old.name]
    assert recent.exists() and written_to.exists()


def test_folders_that_are_not_the_apps_are_never_touched(tmp_path, ended):
    others = [_folder(tmp_path, n, age=10 * LIMIT) for n in
              ("wm_test_uploads_abcd1234", "whispermerger_abcd1234", "other_abcd1234", "WM_PIPE_abcd1234")]
    (tmp_path / f"wm_pipe_{ended}file").write_text("a file, not a folder")
    assert leftovers.clear_left_over(tmp_path) == []
    assert all(d.exists() for d in others) and (tmp_path / f"wm_pipe_{ended}file").exists()


def test_a_folder_with_a_file_still_open_is_left_and_said(tmp_path, ended, capfd):
    d = _folder(tmp_path, f"wm_pipe_{ended}abcd1234")
    with open(d / "track_0.wav", "rb"):                           # open without sharing delete
        assert leftovers.clear_left_over(tmp_path) == []
    assert d.exists()
    assert f"couldn't remove all of 1 left-over temp folder(s) in {tmp_path}" in capfd.readouterr().err


def test_what_it_removed_goes_to_the_server_log(tmp_path, ended, capfd):
    d = _folder(tmp_path, f"wm_pipe_{ended}abcd1234")
    leftovers.clear_left_over(tmp_path)
    err = capfd.readouterr().err
    assert "[startup] removed 1 temp folder(s) left by servers no longer running" in err and d.name in err


def test_the_apps_temp_folders_name_their_owner():
    pid, started = leftovers._OWNER[1:].split("-")
    assert int(pid) == os.getpid() and leftovers._running(int(pid), int(started))
    for prefix in leftovers.PREFIXES:
        d = Path(tempfile.mkdtemp(prefix=leftovers.owned(prefix)))
        try:
            assert leftovers._NAME.match(d.name).group(1) == pid
        finally:
            d.rmdir()


def test_the_app_starting_removes_left_over_folders(tmp_path, ended, monkeypatch):
    from app.main import create_app
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    left = _folder(tmp_path, f"wm_pipe_{ended}abcd1234")
    create_app()
    deadline = time.monotonic() + 10
    while left.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not left.exists()


# --- ffmpeg ends with its server -----------------------------------------------------------------

_k32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None
if _k32:
    _k32.OpenProcess.restype = ctypes.c_void_p
    _k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]


class _Pid:
    """A process by its id, held open so the id can't be reused while the test watches it."""

    def __init__(self, pid: int):
        self.handle = _k32.OpenProcess(0x00100000 | 0x0001 | 0x1000, False, pid)   # wait, end, query
        assert self.handle, f"no process {pid}"

    def ended_within(self, seconds: float) -> bool:
        return _k32.WaitForSingleObject(self.handle, int(seconds * 1000)) == 0

    def kill(self) -> None:
        """End it hard (TerminateProcess, as taskkill /F and Task Manager's End task do)."""
        _k32.TerminateProcess(self.handle, 1)

    def close(self) -> None:
        _k32.TerminateProcess(self.handle, 1)                  # never leave a test's process running
        _k32.CloseHandle(self.handle)


_SERVER_WITH_A_JOB = r"""
import ctypes, os, sys, threading, time
sys.path.insert(0, sys.argv[1])
if sys.argv[3] == "in-a-job":        # as a terminal, an IDE or a test runner may have put it in one
    k = ctypes.WinDLL("kernel32")
    k.CreateJobObjectW.restype = k.GetCurrentProcess.restype = ctypes.c_void_p
    assert k.AssignProcessToJobObject(ctypes.c_void_p(k.CreateJobObjectW(None, None)),
                                      ctypes.c_void_p(k.GetCurrentProcess()))
from app import extract
out = sys.argv[2]
threading.Thread(target=extract._ffmpeg, args=(%r + [out], out, [out]), daemon=True).start()
while not extract._running:
    time.sleep(0.01)
print(os.getpid(), next(iter(extract._running)).pid, flush=True)
time.sleep(300)
""" % (SLOW,)


@pytest.mark.parametrize("where", ["on-its-own", "in-a-job"])
def test_ffmpeg_ends_when_its_server_process_is_ended_hard(tmp_path, where):
    # The interpreter itself, so the id printed is the process this test ends (not a venv launcher).
    python = getattr(sys, "_base_executable", None) or sys.executable
    proc = subprocess.Popen([python, "-c", _SERVER_WITH_A_JOB, str(BACKEND), str(tmp_path / "out.wav"), where],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    server, ffmpeg = map(_Pid, map(int, proc.stdout.readline().split()))
    try:
        assert not ffmpeg.ended_within(0.5)                     # it is running
        server.kill()
        t0 = time.monotonic()
        assert ffmpeg.ended_within(5), "ffmpeg ran on after its server ended"
        assert time.monotonic() - t0 < 2
        assert b"couldn't" not in proc.stderr.read()            # no "couldn't tie" in the log
    finally:
        ffmpeg.close()
        server.close()
        proc.wait()


_REAL_SERVER = r"""
import ctypes, os, sys, threading, time
# Ctrl+C on, as in a console opened by hand (Windows passes "ignore Ctrl+C" down from whatever
# started the tests, and the venv launcher between them passes it on).
ctypes.WinDLL("kernel32").SetConsoleCtrlHandler(None, False)
sys.path.insert(0, sys.argv[1])
import uvicorn
from app import extract, main
out = sys.argv[2]

def run():       # as a run extracts: on extract_ahead's worker thread
    for _ in extract.extract_ahead([out], lambda o: extract._ffmpeg(%r + [o], o, [o])):
        pass

def report():
    while not extract._running:
        time.sleep(0.01)
    print(os.getpid(), next(iter(extract._running)).pid, flush=True)

threading.Thread(target=run, daemon=True).start()
threading.Thread(target=report, daemon=True).start()
uvicorn.run(main.app, host="127.0.0.1", port=0, log_level="warning")
""" % (SLOW,)


def _real_server(tmp_path, **kw) -> tuple[subprocess.Popen, "_Pid", "_Pid"]:
    """The app's server (uvicorn, app.main) in a process of its own, started through the venv's
    python.exe as the CLI starts it, with a slow extraction running; its own temp and upload folders."""
    env = {**os.environ, "TEMP": str(tmp_path), "TMP": str(tmp_path), "TMPDIR": str(tmp_path),
           "WM_UPLOAD_DIR": str(tmp_path / "uploads"),
           "CUDA_VISIBLE_DEVICES": "", "HF_HUB_OFFLINE": "1"}
    proc = subprocess.Popen([sys.executable, "-c", _REAL_SERVER, str(BACKEND), str(tmp_path / "out.wav")],
                            cwd=str(BACKEND), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    line = proc.stdout.readline()
    assert line, proc.stderr.read().decode("utf-8", "replace")
    server, ffmpeg = map(_Pid, map(int, line.split()))
    return proc, server, ffmpeg


@pytest.mark.parametrize("which", ["server", "venv-launcher"])
def test_ffmpeg_ends_when_the_real_server_is_ended_hard(tmp_path, which):
    proc, server, ffmpeg = _real_server(tmp_path, creationflags=NO_WINDOW)
    try:
        assert not ffmpeg.ended_within(0.5)
        if which == "server":
            server.kill()
        else:                    # Task Manager's End task on the python.exe the CLI started
            subprocess.run(["taskkill", "/F", "/PID", str(proc.pid)], capture_output=True, creationflags=NO_WINDOW)
        assert server.ended_within(5)
        assert ffmpeg.ended_within(5), "ffmpeg ran on after its server ended"
    finally:
        ffmpeg.close()
        server.close()
        proc.wait()


_CTRL_C = r"""
import ctypes, sys
k = ctypes.WinDLL("kernel32")
k.FreeConsole()
if not k.AttachConsole(int(sys.argv[1])):
    sys.exit(2)
k.SetConsoleCtrlHandler(None, True)          # not for this process itself
sys.exit(0 if k.GenerateConsoleCtrlEvent(0, 0) else 3)
"""


def test_ffmpeg_ends_and_the_server_exits_at_once_on_ctrl_c(tmp_path):
    # A console of its own (never shown), as a server run by hand in a console window has.
    info = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=0)
    proc, server, ffmpeg = _real_server(tmp_path, creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=info)
    try:
        assert not ffmpeg.ended_within(0.5)
        sent = subprocess.run([sys.executable, "-c", _CTRL_C, str(proc.pid)], creationflags=NO_WINDOW)
        assert sent.returncode == 0
        assert ffmpeg.ended_within(5), "ffmpeg ran on after Ctrl+C"
        assert server.ended_within(10), "the server waited for its extraction"
        assert not (tmp_path / "out.wav").exists()              # what it had written is deleted
    finally:
        ffmpeg.close()
        server.close()
        proc.wait()


def test_the_real_server_starting_removes_only_the_folders_that_are_nobodys(tmp_path, ended, alive):
    gone = [_folder(tmp_path, f"wm_pipe_{ended}abcd1234"), _folder(tmp_path, "wm_bench_abcd1234", age=2 * LIMIT)]
    kept = [_folder(tmp_path, f"wm_perfile_{_owned_by(alive)}abcd1234", age=2 * LIMIT),
            _folder(tmp_path, "wm_pipe_efgh5678", age=3600)]
    proc, server, ffmpeg = _real_server(tmp_path, creationflags=NO_WINDOW)
    try:
        deadline = time.monotonic() + 10
        while any(d.exists() for d in gone) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not any(d.exists() for d in gone) and all(d.exists() for d in kept)
    finally:
        ffmpeg.close()
        server.close()
        proc.wait()
    assert "[startup] removed 2 temp folder(s) left by servers no longer running" in proc.stderr.read().decode()


# --- Ctrl+C: no extraction starts once the server is ending --------------------------------------

def test_once_the_server_is_ending_no_extraction_starts(tmp_path, monkeypatch):
    monkeypatch.setattr(extract, "_closing", False)
    extract.close()
    started = []
    monkeypatch.setattr(extract.subprocess, "Popen", lambda *a, **kw: started.append(a))
    with pytest.raises(ExtractionStopped):
        extract.extract_tracks(tmp_path / "in.mkv", [0], tmp_path / "out")
    assert started == []
