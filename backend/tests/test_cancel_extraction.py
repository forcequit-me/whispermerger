"""A cancel stops a file's audio extraction at once: the ffmpeg process ends, what it had written is
deleted, and the run, file, project or batch ends canceled as at any other checkpoint. A pause still
waits for the extraction, and Shutdown ends one that is running.

The slow extraction is a stand-in process the test controls: for a source named slow*.mkv, "ffmpeg"
is a small Python process that writes part of each output and keeps it open until the test releases
it (or it is ended). Every other ffmpeg call is the real one, on short files. No GPU, no fixed waits."""

import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app import extract, jobs, routes
from app.batch import BatchRegistry, ProjectInput, Status, _RunSpec, run_batch
from app.extract import ExtractionStopped, extract_tracks
from app.models import InputSource, Track
from app.pipeline import PreparedSource
from tests.test_actions import actions, api  # noqa: F401  (api: fixture)

_STAND_IN = """
import os, sys, time
outs, release = sys.argv[1:-1], sys.argv[-1]
files = [open(o, "wb") for o in outs]
for f in files:
    f.write(b"part of the audio")
    f.flush()
while not os.path.exists(release):
    time.sleep(0.01)
"""


# The interpreter itself: a virtual environment's python.exe only starts it as a child process, and
# ending that launcher would leave the child running (ffmpeg.exe starts no processes of its own).
_PYTHON = getattr(sys, "_base_executable", None) or sys.executable


class SlowFfmpeg:
    """Replaces ffmpeg for slow*.mkv sources with the stand-in. `procs` are the stand-ins started
    (with their outputs); `release()` lets them all finish as a completed extraction does."""

    def __init__(self, monkeypatch, tmp_path):
        self.procs: list[tuple[subprocess.Popen, list[Path]]] = []
        self.release_file = tmp_path / "release"
        real = subprocess.Popen

        def popen(args, *a, **kw):
            if isinstance(args, list) and args[:1] == ["ffmpeg"] and "-i" in args \
                    and Path(args[args.index("-i") + 1]).name.startswith("slow"):
                outs = [Path(x) for x in args if str(x).endswith(".wav")]
                proc = real([_PYTHON, "-c", _STAND_IN, *map(str, outs), str(self.release_file)], *a, **kw)
                self.procs.append((proc, outs))
                return proc
            return real(args, *a, **kw)

        monkeypatch.setattr(extract.subprocess, "Popen", popen)

    def started(self, n: int = 1) -> bool:
        """n stand-ins are running and each has written part of its outputs."""
        return len(self.procs) >= n and all(o.exists() and o.stat().st_size for _, outs in self.procs[:n] for o in outs)

    def release(self) -> None:
        self.release_file.touch()


def _until(check, seconds: float = 15.0) -> None:
    deadline = time.monotonic() + seconds
    while not check() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert check()


def _ended_and_deleted(proc: subprocess.Popen, outs: list[Path]) -> bool:
    """The stand-in was ended (not released: that exits 0) and none of its outputs is left."""
    return proc.poll() not in (None, 0) and not any(o.exists() for o in outs)


@pytest.fixture
def slow(monkeypatch, tmp_path, two_stream_file):
    s = SlowFfmpeg(monkeypatch, tmp_path)
    s.path = Path(shutil.copy(two_stream_file, tmp_path / "slow.mkv"))
    yield s
    s.release()                                          # never leave a stand-in behind
    for proc, _ in s.procs:
        proc.wait(10)


# --- the extraction itself ------------------------------------------------------------------

def test_a_stop_ends_the_extraction_and_deletes_what_it_wrote(slow, tmp_path):
    stop = threading.Event()
    raised = []

    def run():
        try:
            extract_tracks(slow.path, [0, 1], tmp_path / "out", stop=stop.is_set)
        except ExtractionStopped:
            raised.append(True)

    t = threading.Thread(target=run)
    t.start()
    _until(slow.started)
    proc, outs = slow.procs[0]
    stop.set()
    t.join(5)
    assert raised and not t.is_alive()
    assert _ended_and_deleted(proc, outs)
    assert not extract._running                          # nothing left for Shutdown to end


def test_shutdown_ends_a_running_extraction_and_deletes_what_it_wrote(slow, tmp_path):
    raised = []

    def run():
        try:
            extract_tracks(slow.path, [0, 1], tmp_path / "out")    # no stop check of its own
        except ExtractionStopped:
            raised.append(True)

    t = threading.Thread(target=run)
    t.start()
    _until(slow.started)
    extract.stop_all()
    t.join(5)
    assert raised and _ended_and_deleted(*slow.procs[0])


def test_the_shutdown_route_ends_extractions_before_the_server_exits(api, slow, monkeypatch):
    exits, ended = [], []
    monkeypatch.setattr(routes.api.os, "_exit", lambda code: ended.append(code))
    job = actions.transcribe([str(slow.path)])["job_id"]
    _until(slow.started)
    with monkeypatch.context() as m:                     # only the exit is held back; it starts a real thread itself
        m.setattr(routes.api, "threading", type("T", (), {
            "Thread": staticmethod(lambda target, daemon: type("S", (), {"start": lambda self: exits.append(target)})())}))
        actions.shutdown()
    exits[0]()                                           # what runs once the answer is sent
    assert ended == [0] and _ended_and_deleted(*slow.procs[0])


# --- Transcribe & Merge (a job), through the CLI / MCP cancel ----------------------------------

def test_a_cancel_during_extraction_ends_the_run_canceled_at_once(api, slow, monkeypatch):
    calls = []
    monkeypatch.setattr(routes.api, "transcribe_track", lambda wav, **kw: calls.append(wav))
    job = actions.transcribe([str(slow.path)])["job_id"]
    _until(slow.started)
    proc, outs = slow.procs[0]
    actions.cancel(job)
    _until(lambda: actions.get_progress(job)["status"] in ("canceled", "error", "done"), seconds=5)
    p = actions.get_progress(job)
    assert (p["status"], p["message"]) == ("canceled", "canceled")
    assert _ended_and_deleted(proc, outs)
    assert not outs[0].parent.parent.exists()            # the run's temp folder is gone too
    assert calls == []                                   # nothing of it was transcribed (or cached)


def test_a_cancel_stops_the_next_files_extraction_and_counts_the_tracks_kept(api, slow, monkeypatch, two_stream_file):
    # a.mkv (real) is transcribing while slow.mkv's audio is extracted ahead of time.
    go, calls = threading.Event(), []

    def held(wav, **kw):
        calls.append(wav)
        go.wait(15)
        return {"segments": [{"start": 0.0, "end": 1.0, "text": "hi", "words": [{"word": "hi", "start": 0.0, "end": 1.0}]}]}

    monkeypatch.setattr(routes.api, "transcribe_track", held)
    a = Path(shutil.copy(two_stream_file, slow.path.with_name("a.mkv")))
    job = actions.transcribe([str(a), str(slow.path)])["job_id"]
    _until(lambda: calls and slow.started())
    actions.cancel(job)
    _until(lambda: _ended_and_deleted(*slow.procs[0]), seconds=5)    # before a's track is let go
    go.set()
    _until(lambda: actions.get_progress(job)["status"] != "running")
    p = actions.get_progress(job)
    assert (p["status"], p["message"]) == ("canceled", "canceled · 1 of 4 tracks transcribed, kept for a retry")


def test_a_pause_during_extraction_still_waits_for_it(api, slow, monkeypatch):
    monkeypatch.setattr(routes.api, "unload_models", lambda: None)   # no models to free here
    asked = []
    real = jobs.Job.cancel_requested
    monkeypatch.setattr(jobs.Job, "cancel_requested", lambda self: asked.append(self.paused) or real(self))
    job_id = actions.transcribe([str(slow.path)])["job_id"]
    _until(slow.started)
    proc, outs = slow.procs[0]
    actions.pause(job_id)
    _until(lambda: asked.count(True) >= 3)               # the extraction looked again, paused: it goes on
    job = api.app.state.jobs.get(job_id)
    assert proc.poll() is None and not job.gpu_freed
    slow.release()
    _until(lambda: job.gpu_freed)                        # parked once the extraction had finished
    assert proc.returncode == 0 and all(o.exists() for o in outs)
    actions.cancel(job_id)
    _until(lambda: actions.get_progress(job_id)["status"] == "canceled")


# --- Batch ----------------------------------------------------------------------------------------

def _prepared(path, name):
    return PreparedSource(path=str(path), input=InputSource(
        filename=name, duration=2.0, tracks=[Track(track_index=0, speaker="A")]))


class _Held:
    """Transcribe stub: each call waits until the test lets it go."""
    def __init__(self):
        self.go, self.calls = threading.Event(), []

    def __call__(self, wav):
        self.calls.append(wav)
        self.go.wait(15)
        return {"segments": [{"start": 0.0, "end": 1.0, "text": "hi", "words": [{"word": "hi", "start": 0.0, "end": 1.0}]}]}


def _start(projects, fn, tmp_path):
    reg = BatchRegistry()
    batch = reg.create(projects)
    reg.set_spec(batch.id, _RunSpec(projects, fn, "folder", str(tmp_path / "out"), None))
    reg.run(batch, lambda: run_batch(batch, projects, fn, output_mode="folder", output_folder=str(tmp_path / "out")))
    return reg, batch


def test_a_later_files_own_cancel_stops_its_extraction_and_the_file_in_progress_carries_on(
        slow, tmp_path, two_stream_file):
    held = _Held()
    proj = ProjectInput("P", [_prepared(two_stream_file, "a.mkv"), _prepared(slow.path, "slow.mkv")],
                        per_file=True, formats=["txt"])
    reg, batch = _start([proj], held, tmp_path)
    _until(lambda: held.calls and slow.started())        # a transcribing, slow.mkv extracted ahead
    files = batch.projects[0].files
    reg.cancel_file(batch.id, 0, 1)
    _until(lambda: _ended_and_deleted(*slow.procs[0]), seconds=5)
    assert files[0].status is Status.RUNNING and not files[0].cancel_requested
    held.go.set()
    _until(lambda: batch.status is not Status.RUNNING)
    assert [(f.status, f.message.split(" in ")[0]) for f in files] == [(Status.DONE, "done"), (Status.CANCELED, "canceled")]
    assert len(held.calls) == 1                          # slow.mkv never reached transcription


@pytest.mark.parametrize("cancel", ["file", "batch"])
def test_a_cancel_of_the_file_being_extracted_or_its_batch_ends_it_at_once(slow, tmp_path, cancel):
    held = _Held()
    proj = ProjectInput("P", [_prepared(slow.path, "slow.mkv")], per_file=True, formats=["txt"])
    reg, batch = _start([proj], held, tmp_path)
    _until(slow.started)
    reg.cancel_file(batch.id, 0, 0) if cancel == "file" else reg.cancel(batch.id)
    _until(lambda: batch.status is not Status.RUNNING, seconds=5)
    assert batch.status is Status.CANCELED and batch.projects[0].files[0].message == "canceled"
    assert _ended_and_deleted(*slow.procs[0]) and not held.calls


def test_a_joined_projects_cancel_during_extraction_ends_it_and_the_queue_goes_on(slow, tmp_path, two_stream_file):
    held = _Held()
    held.go.set()
    projects = [ProjectInput("A", [_prepared(slow.path, "slow.mkv")], formats=["txt"]),
                ProjectInput("B", [_prepared(two_stream_file, "b.mkv")], formats=["txt"])]
    reg, batch = _start(projects, held, tmp_path)
    _until(slow.started)
    reg.cancel_project(batch.id, 0)
    _until(lambda: batch.status is not Status.RUNNING)
    assert [p.status for p in batch.projects] == [Status.CANCELED, Status.DONE]
    assert batch.projects[0].message == "canceled" and _ended_and_deleted(*slow.procs[0])
