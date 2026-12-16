"""A file with no ticked track among files joined into one transcript is left out: nothing of it is
extracted, its length still counts in the joined timeline, and what the run says doesn't count it as
transcribed. Real ffmpeg extraction, a transcription stand-in, no card."""

import time

import pytest

from app import modelstore, pipeline
from app.batch import BatchRegistry, ProjectInput, Status, run_batch
from app.models import InputSource, Track
from app.pipeline import PreparedSource, run_merge_pipeline
from app.transcribe import in_first_pass
from tests.test_actions import api  # noqa: F401  (the fixture)

import actions  # noqa: E402
import cli  # noqa: E402

LENGTHS = {"a.mkv": 5.0, "b.mkv": 3.0, "c.mkv": 4.0}


def _words(_wav, **_kw):
    if in_first_pass():
        return None
    return {"segments": [{"start": 0.0, "end": 1.0, "text": "hello",
                          "words": [{"word": "hello", "start": 0.0, "end": 1.0}]}]}


def _files(path, unticked=()):
    """a, b and c of LENGTHS, each with one track ticked (its speaker is the file's letter) but those of `unticked`."""
    return [PreparedSource(str(path), InputSource(filename=name, duration=length, sequence=k, tracks=[
                Track(track_index=0, speaker=name[0], selected=name not in unticked),
                Track(track_index=1, speaker="off", selected=False)]))
            for k, (name, length) in enumerate(LENGTHS.items())]


@pytest.fixture
def extractions(monkeypatch):
    """How many tracks each extraction of the run took, one number for each."""
    made, real = [], pipeline.extract_tracks

    def counted(src, indices, dest, stop=None):
        made.append(len(indices))
        return real(src, indices, dest, stop=stop)
    monkeypatch.setattr(pipeline, "extract_tracks", counted)
    return made


@pytest.mark.parametrize("first_pass", [False, True])
@pytest.mark.parametrize("unticked", [["a.mkv"], ["b.mkv"], ["c.mkv"], ["a.mkv", "b.mkv"]])
def test_an_unticked_file_is_left_out_and_the_others_keep_their_times(two_stream_file, monkeypatch, extractions,
                                                                      unticked, first_pass):
    monkeypatch.setattr(modelstore, "punctuation_pass", lambda: first_pass)
    everything = run_merge_pipeline(_files(two_stream_file), _words)
    assert [(s.speaker, s.start) for s in everything.segments] == [("a", 0.0), ("b", 5.0), ("c", 8.0)]
    extractions.clear()
    seen = []
    out = run_merge_pipeline(_files(two_stream_file, unticked), _words, progress_cb=lambda f, m, e: seen.append((f, m)))
    assert [(s.speaker, s.start) for s in out.segments] == \
        [(s.speaker, s.start) for s in everything.segments if f"{s.speaker}.mkv" not in unticked]
    assert extractions == [1] * (3 - len(unticked))                  # nothing of it is extracted
    assert [(s.filename, s.duration) for s in out.sources] == list(LENGTHS.items())   # its length is in the timeline
    assert not any(name in message for name in unticked for _, message in seen)
    assert [f for f, _ in seen] == sorted(f for f, _ in seen)


def test_a_run_with_no_ticked_track_at_all_says_so(two_stream_file, extractions):
    with pytest.raises(RuntimeError, match="^no track is chosen in any of the 3 files$"):
        run_merge_pipeline(_files(two_stream_file, LENGTHS), _words)
    assert extractions == []


def test_a_ticked_file_that_cant_be_read_still_fails_the_run(two_stream_file, tmp_path):
    files = _files(two_stream_file, ["a.mkv"])
    files[1].path = str(tmp_path / "missing.mkv")
    with pytest.raises(RuntimeError, match="^couldn't read any audio from missing.mkv$"):
        run_merge_pipeline(files, _words)


def test_a_joined_batch_project_says_a_file_was_left_out(two_stream_file, tmp_path):
    projects = [ProjectInput("Show", _files(two_stream_file, ["b.mkv"]), formats=["txt"]),
                ProjectInput("Nothing", _files(two_stream_file, LENGTHS), formats=["txt"]),
                ProjectInput("All", _files(two_stream_file), formats=["txt"])]
    batch = BatchRegistry().create(projects)
    run_batch(batch, projects, _words, output_mode="folder", output_folder=str(tmp_path))
    show, nothing, everything = batch.projects
    assert show.status is Status.DONE and show.message.endswith(" · 1 file left out (no track chosen)")
    assert (show.sources, show.duration, show.weight) == (2, 9.0, 9.0)        # what is transcribed: a and c
    assert (nothing.status, nothing.error) == (Status.ERROR, "no track is chosen in any of the 3 files")
    assert nothing.sources == 3                                               # all of them failed
    assert everything.status is Status.DONE and "left out" not in everything.message and everything.sources == 3


def test_a_file_of_its_own_with_no_ticked_track_fails_with_the_reason(two_stream_file, tmp_path, extractions):
    project = ProjectInput("P", _files(two_stream_file, ["b.mkv"]), per_file=True, formats=["txt"])
    batch = BatchRegistry().create([project])
    run_batch(batch, [project], _words, output_mode="folder", output_folder=str(tmp_path))
    assert [(f.status, f.error) for f in batch.projects[0].files] == [
        (Status.DONE, None), (Status.ERROR, "no track is chosen in b.mkv"), (Status.DONE, None)]
    assert extractions == [1, 1]


# --- through the server's routes, as the CLI and MCP use them ----------------------------------

@pytest.fixture
def one_track_file(two_stream_file, tmp_path):
    import subprocess
    out = tmp_path / "one.wav"
    subprocess.run(["ffmpeg", "-y", "-i", str(two_stream_file), "-map", "0:a:0", str(out)], check=True, capture_output=True)
    return out


def _ended(get, run_id):
    deadline = time.time() + 30
    while (p := get(run_id))["status"] in ("pending", "queued", "running") and time.time() < deadline:
        time.sleep(0.05)
    return p


def test_the_cli_and_mcp_name_the_file_left_out(api, two_stream_file, one_track_file, tmp_path, monkeypatch, capsys):  # noqa: F811
    """--tracks 2 with a file that has one track only, joined with one that has two."""
    monkeypatch.setattr("app.routes.api.transcribe_track", _words)
    paths = [str(one_track_file), str(two_stream_file)]
    r = actions.transcribe(paths, tracks=[2])
    assert r["left_out"] == ["one.wav"]
    p = _ended(actions.get_progress, r["job_id"])
    assert p["status"] == "done" and p["message"].endswith(" · 1 file left out (no track chosen)")
    assert [s["start"] for s in actions.get_transcript(r["job_id"])["lines"]] == [pytest.approx(2.0, abs=0.1)]
    b = actions.run_batch(paths, out=str(tmp_path / "out"), per_file=False, tracks=[2])
    assert (b["files"], b["left_out"]) == (1, ["one.wav"])
    p = _ended(actions.get_batch, b["batch_id"])
    assert (p["files"], p["done"], p["items"][0]["status"]) == (1, 1, "done")
    assert p["items"][0]["message"].endswith(" · 1 file left out (no track chosen)")
    assert "left_out" not in actions.transcribe(paths, wait=True)
    assert "left_out" not in actions.run_batch(paths, out=str(tmp_path / "out"), wait=True)
    assert cli.main(["transcribe", *paths, "--tracks", "9", "--wait"]) == 1
    assert "no track is chosen in any of the 2 files" in capsys.readouterr().err
