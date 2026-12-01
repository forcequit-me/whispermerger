"""A Batch row being canceled says so until it has really stopped (the server's `canceling`, also in
get_batch); a queued row canceled reads canceled at once; and an ended batch counts only what was
transcribed. Real ffmpeg files, a stub transcribe that the test holds (no GPU)."""

import sys
import threading
import time
from pathlib import Path

from app.batch import BatchRegistry, ProjectInput, Status, _RunSpec, run_batch
from app.models import InputSource, Track
from app.pipeline import PreparedSource
from app.routes.api import _batch_out

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402


def _prepared(path, name):
    src = InputSource(filename=name, duration=2.0, tracks=[Track(track_index=0, speaker="A")])
    return PreparedSource(path=str(path), input=src)


def _until(check, seconds=10.0):
    deadline = time.time() + seconds
    while not check() and time.time() < deadline:
        time.sleep(0.01)
    assert check()


class _Held:
    """Transcribe stub: each call waits until the test lets it go, and is counted."""
    def __init__(self):
        self.go, self.calls = threading.Event(), []

    def __call__(self, wav):
        self.calls.append(wav)
        self.go.wait(10)
        return {"segments": [{"start": 0.0, "end": 1.0, "text": "hi", "words": [{"word": "hi", "start": 0.0, "end": 1.0}]}]}


def _start(projects, fn, tmp_path, paused=False):
    reg = BatchRegistry()
    batch = reg.create(projects)
    reg.set_spec(batch.id, _RunSpec(projects, fn, "folder", str(tmp_path), None))
    if paused:
        reg.pause(batch.id)
    reg.run(batch, lambda: run_batch(batch, projects, fn, output_mode="folder", output_folder=str(tmp_path)))
    return reg, batch


def test_a_running_file_reads_canceling_until_it_stops(two_stream_file, tmp_path, monkeypatch):
    held = _Held()
    proj = ProjectInput("P", [_prepared(two_stream_file, "a.mkv"), _prepared(two_stream_file, "b.mkv")],
                        per_file=True, formats=["txt"])
    reg, batch = _start([proj], held, tmp_path)
    _until(lambda: held.calls)                                # a is transcribing
    assert not _batch_out(batch).projects[0].files[0].canceling
    reg.cancel_file(batch.id, 0, 0)
    out = _batch_out(batch).projects[0].files
    assert (out[0].status, out[0].canceling) == ("running", True)   # until the track gets to its next chunk
    assert not out[1].canceling and not _batch_out(batch).projects[0].canceling
    # get_batch (CLI and MCP) shows it too
    monkeypatch.setattr(actions, "_api", lambda method, path, body=None, **kw: _batch_out(batch).model_dump())
    assert [i.get("canceling") for i in actions.get_batch(batch.id)["items"]] == [True, None]
    held.go.set()
    _until(lambda: batch.status is Status.DONE)
    out = _batch_out(batch).projects[0].files
    assert [(f.status, f.canceling) for f in out] == [("canceled", False), ("done", False)]


def test_a_running_project_and_a_canceled_batch_read_canceling(two_stream_file, tmp_path):
    held = _Held()
    projects = [ProjectInput("A", [_prepared(two_stream_file, "a.mkv")]), ProjectInput("B", [_prepared(two_stream_file, "b.mkv")])]
    reg, batch = _start(projects, held, tmp_path)
    _until(lambda: held.calls)
    reg.cancel_project(batch.id, 0)
    assert [p.canceling for p in _batch_out(batch).projects] == [True, False]
    reg.cancel(batch.id)                                      # the whole batch: every row not ended yet
    assert [p.canceling for p in _batch_out(batch).projects] == [True, True]
    held.go.set()
    _until(lambda: batch.status is Status.CANCELED)
    assert [(p.status, p.canceling) for p in _batch_out(batch).projects] == [("canceled", False)] * 2


def test_a_queued_file_canceled_while_paused_reads_canceled_at_once(two_stream_file, tmp_path):
    held = _Held()
    held.go.set()
    proj = ProjectInput("P", [_prepared(two_stream_file, "a.mkv"), _prepared(two_stream_file, "b.mkv")],
                        per_file=True, formats=["txt"])
    reg, batch = _start([proj], held, tmp_path, paused=True)
    _until(lambda: batch.gpu_freed)
    reg.cancel_file(batch.id, 0, 1)
    f = _batch_out(batch).projects[0].files[1]
    assert (f.status, f.message, f.canceling) == ("canceled", "canceled", False)
    reg.resume(batch.id)
    _until(lambda: batch.status is Status.DONE)
    assert [f.status for f in batch.projects[0].files] == [Status.DONE, Status.CANCELED]
    assert len(held.calls) == 1                               # b never ran


def test_a_queued_project_canceled_then_retried_runs_once(two_stream_file, tmp_path):
    held = _Held()
    held.go.set()
    projects = [ProjectInput("A", [_prepared(two_stream_file, "a.mkv")]), ProjectInput("B", [_prepared(two_stream_file, "b.mkv")])]
    reg, batch = _start(projects, held, tmp_path, paused=True)
    _until(lambda: batch.gpu_freed)
    reg.cancel_project(batch.id, 1)
    assert _batch_out(batch).projects[1].status == "canceled"
    assert reg.retry(batch.id, [1])                           # back in the queue the run is still on
    reg.resume(batch.id)
    _until(lambda: batch.status is Status.DONE)
    assert [p.status for p in batch.projects] == [Status.DONE, Status.DONE]
    assert len(held.calls) == 2                               # B ran once, not again from the retry


def test_an_ended_batch_counts_only_what_was_transcribed(two_stream_file, tmp_path):
    proj = ProjectInput("P", [_prepared(two_stream_file, "a.mkv"), _prepared("C:/nope/missing.mkv", "b.mkv"),
                              _prepared(two_stream_file, "c.mkv"), _prepared(two_stream_file, "d.mkv")],
                        per_file=True, formats=["txt"])
    reg = BatchRegistry()
    batch = reg.create([proj])
    reg.cancel_file(batch.id, 0, 2)
    run_batch(batch, [proj], lambda wav: {"segments": []}, output_mode="folder", output_folder=str(tmp_path))
    assert [f.status for f in batch.projects[0].files] == [Status.DONE, Status.ERROR, Status.CANCELED, Status.DONE]
    assert batch.projects[0].status is Status.DONE
    # two of four equal files: 50%, not 100%; the page's "… / … audio" is weight × progress
    assert (batch.projects[0].progress, batch.progress) == (0.5, 0.5)
