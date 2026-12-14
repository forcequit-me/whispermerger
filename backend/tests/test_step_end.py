"""step_end (#44): with each progress figure the server says where the step under way ends, so the
page can glide the bar up to it between figures. Real ffmpeg files + a stub transcribe (no GPU)."""

import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.batch import BatchRegistry, ProjectInput, run_batch
from app.jobs import Job
from app.main import create_app
from app.models import InputSource, Track
from app.pipeline import PreparedSource, run_merge_pipeline
from app.routes.api import _batch_out
from app.transcribe import _chunk


def _stub(_wav):
    """A track as transcribe_track reports it: a wait for another run, half, all of it, word timing."""
    _chunk.fn(0.0, waiting=True)
    _chunk.fn(0.5)
    _chunk.fn(1.0)
    _chunk.fn(1.0, aligning=True)
    return {"language": "en", "language_probability": 1.0, "segments": []}


def test_each_step_of_a_run_says_where_it_ends(two_stream_file):
    seen = []
    src = InputSource(filename="two.mkv", duration=2.0,
                      tracks=[Track(track_index=0, speaker="A"), Track(track_index=1, speaker="B")])
    run_merge_pipeline([PreparedSource(str(two_stream_file), src)], _stub,
                       progress_cb=lambda f, m, end: seen.append((round(f, 3), round(end, 3))))
    # each track is half the bar: its transcription the first 90% of that, word timing the rest
    assert seen == [
        (0.0, 0.45),                       # extracting audio: the start of track 1's transcription
        (0.0, 0.45),                       # track 1 starts (its model loads)
        (0.0, 0.0),                        # waiting for another run: the bar holds
        (0.225, 0.45), (0.45, 0.45),       # transcribing
        (0.45, 0.5),                       # word timing
        (0.5, 0.95), (0.5, 0.5), (0.725, 0.95), (0.95, 0.95),
        (0.95, 0.99),                      # the last track's word timing ends where the merge starts
        (0.99, 1.0),                       # merging
    ]


def test_a_job_keeps_its_step_end_until_a_new_step_and_never_below_its_progress():
    job = Job(id="j")
    job._set_progress(0.1, "transcribing", 0.5)
    assert job.step_end == 0.5
    job._set_progress(0.3, "transcribing · 40%")             # the same step
    assert job.step_end == 0.5
    job._set_progress(0.6, "a step that says nothing")
    assert job.step_end == 0.6


def test_get_progress_carries_step_end():
    client = TestClient(create_app())
    job = client.app.state.jobs.create()
    job._set_progress(0.2, "transcribing", 0.45)
    p = client.get(f"/api/progress/{job.id}").json()
    assert (p["progress"], p["step_end"]) == (0.2, 0.45)


def test_batch_rows_say_where_their_step_ends(two_stream_file, tmp_path):
    """A one-transcript-per-file project: each file's row, the project's row and the overall bar."""
    def prepared(name, seq):
        return PreparedSource(path=str(two_stream_file), input=InputSource(
            filename=name, duration=2.0, sequence=seq, tracks=[Track(track_index=0, speaker="S")]))
    proj = ProjectInput("Lib", [prepared("a.mkv", 0), prepared("b.mkv", 1)], per_file=True, formats=["txt"])
    batch = BatchRegistry().create([proj])
    seen = []

    def stub(wav):
        for args in ((0.0, True), (0.5, False), (1.0, False)):
            _chunk.fn(args[0], waiting=args[1])
            out = _batch_out(batch)
            if out.projects[0].files[0].status == "running":
                f, p = out.projects[0].files[0], out.projects[0]
                seen.append([round(x, 3) for x in (f.progress, f.step_end, p.progress, p.step_end,
                                                    out.progress, out.step_end)])
        _chunk.fn(1.0, aligning=True)
        return {"language": "en", "language_probability": 1.0,
                "segments": [{"start": 0.0, "end": 1.0, "text": "hi", "words": []}]}

    run_batch(batch, [proj], stub, output_mode="folder", output_folder=str(tmp_path))
    # the first file is half the project, and the project is the whole batch
    assert seen == [
        [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],              # waiting for another run: every bar holds
        [0.45, 0.9, 0.225, 0.45, 0.225, 0.45],       # transcribing: up to 90% of the file
        [0.9, 0.9, 0.45, 0.45, 0.45, 0.45],
    ]
    out = _batch_out(batch)
    assert out.step_end == out.progress == 1.0       # done


def test_get_progress_and_get_batch_give_step_end_percent_while_running(monkeypatch):
    """The CLI and MCP: "step_end_percent" beside "percent" while running; nothing once ended."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import actions
    job = {"status": "running", "progress": 0.2, "step_end": 0.45, "message": "m", "elapsed": 1.0,
           "error": None, "paused": False}
    row = {"name": "a.mkv", "status": "running", "progress": 0.3, "step_end": 0.4, "message": "m"}
    batch = {"status": "running", "progress": 0.3, "step_end": 0.4, "paused": False,
             "projects": [{**row, "sources": 1, "files": []}]}
    answers = {"/api/progress/j": job, "/api/batch/b": batch}
    monkeypatch.setattr(actions, "_api", lambda method, path, *a, **kw: answers[path])
    p = actions.get_progress("j")
    assert (p["percent"], p["step_end_percent"]) == (20, 45)
    b = actions.get_batch("b")
    assert (b["percent"], b["step_end_percent"]) == (30, 40)
    assert b["items"][0]["step_end_percent"] == 40
    job.update(status="done", progress=1.0, step_end=1.0)
    assert "step_end_percent" not in actions.get_progress("j")


def test_a_parent_step_end_stays_the_same_figure_through_its_step():
    """Recomputed from weighted figures on every poll, a parent row's step end is rounded so it does
    not differ in its last digits while the step stays the same (the page would take that for a new
    step and lose the speed it measured)."""
    from app.batch import FileStatus, Status, _weighted_end
    a = FileStatus("a", status=Status.RUNNING, weight=3.7, step_end=0.9)
    b = FileStatus("b", status=Status.QUEUED, weight=11.3)
    ends = set()
    for k in range(1, 90):
        a.progress = k / 100
        progress = (a.progress * a.weight + b.progress * b.weight) / (a.weight + b.weight)
        ends.add(_weighted_end([a, b], progress))
    assert ends == {round(0.9 * 3.7 / 15.0, 6)}
