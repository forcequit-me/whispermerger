"""Shared test fixtures. Lives at backend/ so `app` imports resolve when running pytest
from the backend directory."""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))  # ensure `app` is importable

# Everything a test run writes goes in one folder in the checkout, .test-tmp (ignored by git), never in
# the system temp folder: pytest's tmp_path folders, the temp folder of the tests and of every program
# they start, and the app's upload and working folders. A run removes it when it ends, passed or failed; a run that
# was stopped hard can't, so the next run removes it when it starts. WM_TEST_TMP puts it elsewhere: the
# test that checks all this runs a test session of its own, which must leave this run's folder alone.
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
# ...and clears the app's left-over folders in the temp folder: tests (and servers they start) get a
# temp folder of their own, so a test run never touches the folders of the servers on this machine.
# Python looks at TMPDIR first (Git Bash sets it), then TEMP, then TMP.
tempfile.tempdir = os.environ["TMPDIR"] = os.environ["TEMP"] = os.environ["TMP"] = str(_TEMP)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if not config.option.basetemp:                   # pytest's tmp_path folders, unless one was asked for
        config.option.basetemp = str(TEST_TMP / "pytest")


def pytest_unconfigure(config):
    _remove_test_tmp("at the end of the run")


@pytest.fixture(autouse=True)
def _own_settings(tmp_path_factory, monkeypatch):
    """Each test remembers settings, the Benchmark's own recording and its history in a folder of its
    own, so a test never reads or changes those of the app on this machine."""
    from app import modelstore
    monkeypatch.setattr(modelstore, "SETTINGS_FILE", tmp_path_factory.mktemp("settings") / "settings.json")


@pytest.fixture(autouse=True)
def _no_card_size(monkeypatch):
    """No test reads the real card's size, so no test gets a busy-card warning by the machine it runs
    on (transcribe.busy_card_warning gives none when the size is unknown); a test that wants one sets it."""
    from app import transcribe
    monkeypatch.setattr(transcribe, "_card_total_gb", lambda: None)


@pytest.fixture(autouse=True)
def _no_real_speech_model(monkeypatch):
    """No test loads a real speech model: not Whisper's or a word-timing model (whisperx.load_model,
    load_align_model; a test that needs one puts its own stand-in over this) and not one beside Whisper in a real engine (transcribe.cpp
    or Phonon; the tests use tests/standin_engine.py). Which models are downloaded differs between
    machines: a test that reached a real one would load it onto the graphics card (or download it)
    where it is downloaded, and pass by luck where it isn't. The load is refused before the card is
    asked for its free memory or a worker starts, and the test fails, naming the model."""
    import whisperx
    from app import engine_worker, engines
    tried = []
    load = engines.EngineModel.load

    def guarded(self, *a, **k):
        if self.engine in engine_worker.ENGINES:
            tried.append(self.key)
            raise engines.EngineError(f"a test tried to load the real speech model {self.key}")
        return load(self, *a, **k)

    def whisper(name=None, *a, **k):
        name = name or f"word timing ({k.get('language_code')})"
        tried.append(name)
        raise RuntimeError(f"a test tried to load the real speech model {name}")

    monkeypatch.setattr(engines.EngineModel, "load", guarded)
    monkeypatch.setattr(whisperx, "load_model", whisper)
    monkeypatch.setattr(whisperx, "load_align_model", whisper)
    yield
    assert not tried, f"a test tried to load the real speech model: {', '.join(tried)}"


@pytest.fixture(scope="session")
def two_stream_file(tmp_path_factory) -> Path:
    """A 2-second .mkv with two audio streams (no video) — an OBS-like multi-track input."""
    out = tmp_path_factory.mktemp("media") / "two_stream.mkv"
    subprocess.run(
        ["ffmpeg", "-y",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
         "-map", "0:a", "-map", "1:a",
         "-c:a", "pcm_s16le", str(out)],
        check=True, capture_output=True,
    )
    return out


@pytest.fixture
def audio_extracted_up_front(two_stream_file, tmp_path, monkeypatch):
    """Runs started in the test extract two_stream_file's tracks by copying wavs the real
    extract_tracks made once, before the test starts. An ffmpeg process mid-run can take seconds
    on a busy machine; a test that waits a fixed time for the run to get somewhere would be timing
    that, not what it checks."""
    import shutil
    from app import pipeline
    from app.extract import extract_tracks
    made = extract_tracks(two_stream_file, [0, 1], tmp_path / "extracted_up_front")

    def copy(src, indices, dest, stop=None):
        assert Path(src) == two_stream_file
        return {ti: Path(shutil.copy(made[ti], Path(dest) / f"track_{ti}.wav")) for ti in indices}

    monkeypatch.setattr(pipeline, "extract_tracks", copy)
