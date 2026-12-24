"""The Benchmark's own recording and history through the server, the CLI and the MCP tools. The
real benchmark.run with no voice, no audio decoding and fake models (no GPU)."""

import json
import shutil

import pytest
from fastapi.testclient import TestClient

import actions
import cli
from app import benchmark, modelstore
from app.main import create_app
from tests.test_actions import _mcp, _until, api  # noqa: F401  (api: a fixture)
from tests.test_benchmark import _Model, fake  # noqa: F401  (fake: a fixture)


@pytest.fixture
def models(monkeypatch, fake):  # noqa: F811
    """small, medium and small.en are downloaded; small and medium hear the text exactly, small.en
    leaves out a word."""
    names = ["small", "medium", "small.en"]
    monkeypatch.setattr(modelstore, "is_installed", lambda e: e.id in {f"whisper:{n}" for n in names})
    fake.heard.update(small="Peter Piper picked a peck", medium="Peter Piper picked a peck",
                      **{"small.en": "Peter Piper picked"})
    return fake


def _restart(monkeypatch):
    """A new server (the old one's runs are gone from memory); what it remembers is on disk."""
    client = TestClient(create_app())

    def request(method, path, body=None, timeout=120, raw=False):
        r = client.request(method, path, json=body)
        if r.status_code >= 400:
            raise actions.ActionError(f"{r.status_code}: {r.json().get('detail')}")
        return r.json()
    monkeypatch.setattr(actions, "_request", request)
    return client


def _done(job_id):
    _until(lambda: actions.get_progress(job_id)["status"] in ("done", "canceled", "error"))
    return actions.get_benchmark(job_id)


def test_the_remembered_recording_is_set_read_kept_across_a_restart_and_removed(api, monkeypatch, two_stream_file, tmp_path, capsys):  # noqa: F811
    assert actions.get_benchmark_recording() == {"recording": None}
    got = actions.set_benchmark_recording(str(two_stream_file), text="Peter Piper", language="en", track=2)["recording"]
    assert {k: got[k] for k in ("path", "file", "track", "language", "text", "found", "tracks")} == {
        "path": str(two_stream_file), "file": two_stream_file.name, "track": 2, "language": "en",
        "text": "Peter Piper", "found": True, "tracks": 2}
    assert got["duration"] == pytest.approx(2.0, abs=0.1)
    assert modelstore.bench_recording()["track"] == 1               # 0-based on the server, 1-based for people

    text = tmp_path / "said.txt"
    text.write_text("﻿Peter Piper picked a peck\n", "utf-8")
    assert cli.main(["--json", "set-benchmark-recording", str(two_stream_file), "--text-file", str(text)]) == 0
    out = json.loads(capsys.readouterr().out)["recording"]
    assert (out["text"], out["track"], out["language"]) == ("Peter Piper picked a peck\n", 1, None)

    _restart(monkeypatch)
    assert actions.get_benchmark_recording()["recording"]["text"] == "Peter Piper picked a peck\n"

    for call, says in [(lambda: actions.set_benchmark_recording(str(two_stream_file)), "give the text of what is said"),
                       (lambda: actions.set_benchmark_recording(str(two_stream_file), text="x", track=3),
                        "two_stream.mkv has 2 audio tracks; track 3 isn't one of them"),
                       (lambda: actions.set_benchmark_recording(str(two_stream_file), text="x", language="xx"),
                        "unknown language code 'xx'"),
                       (lambda: actions.set_benchmark_recording(str(tmp_path / "none.wav"), text="x"), "404: not a file"),
                       (lambda: actions.set_benchmark_recording(str(two_stream_file), text="x", text_file=str(text)),
                        "give text or text_file, not both")]:
        with pytest.raises(actions.ActionError, match=says):
            call()
    assert actions.get_benchmark_recording()["recording"]["text"] == "Peter Piper picked a peck\n"   # left as it was

    assert "Peter Piper" in str(_mcp("get_benchmark_recording", {}))
    assert cli.main(["clear-benchmark-recording"]) == 0
    assert actions.get_benchmark_recording() == {"recording": None} and modelstore.bench_recording() is None


def test_a_run_tests_the_remembered_recording_and_one_that_vanished_is_said(api, models, monkeypatch, two_stream_file, tmp_path):  # noqa: F811
    copy = tmp_path / "talk.mkv"
    shutil.copy(two_stream_file, copy)
    actions.set_benchmark_recording(str(copy), text="Peter Piper picked a peck.", language="en")
    out = actions.run_benchmark(wait=True)
    assert out["status"] == "done" and [t["test"] for t in out["tests"]] == ["English", "talk.mkv"]
    own = [(r["model"], r["wer"]) for r in out["results"] if r["test"] == "talk.mkv"]
    assert sorted(own[:2]) == [("medium", 0.0), ("small", 0.0)] and own[2] == ("small.en", 0.4)   # fewest errors first
    assert out["expected"]["talk.mkv"] == "Peter Piper picked a peck." and out["notes"] == []

    copy.unlink()                                                    # gone since it was chosen
    assert actions.get_benchmark_recording()["recording"]["found"] is False
    out = actions.run_benchmark(wait=True)
    assert out["status"] == "done" and [t["test"] for t in out["tests"]] == ["English"]
    assert out["notes"] == [f"talk.mkv wasn't tested: it is no longer at {tmp_path}."]

    actions.set_benchmark_recording(str(two_stream_file), text="  ...  ")   # nothing to compare with
    with pytest.raises(actions.ActionError, match="409: the text of what is said in two_stream.mkv is empty"):
        actions.run_benchmark()


def test_a_run_on_a_recording_given_for_once_through_cli_and_mcp(api, models, monkeypatch, two_stream_file, tmp_path, capsys):  # noqa: F811
    monkeypatch.setattr(benchmark, "language_probs", lambda model, audio: {"es": 0.7, "en": 0.3})
    text = tmp_path / "said.txt"
    text.write_text("Peter Piper picked a peck", "utf-8")
    assert cli.main(["--json", "run-benchmark", "--wait", "--recording", str(two_stream_file),
                     "--text-file", str(text), "--track", "2"]) == 0
    out = json.loads(capsys.readouterr().out)
    own = out["tests"][1]
    assert (own["test"], own["track"], own["language"], own["detected"], own["left_out"]) == (
        "two_stream.mkv", 2, "es", 0.7, ["small.en"])                 # detected; the English-only model left out
    assert {r["model"] for r in out["results"] if r["test"] == "two_stream.mkv"} == {"small", "medium"}
    assert modelstore.bench_recording() is None                      # a run's own recording isn't remembered

    result = _mcp("run_benchmark", {"wait": True, "recording": str(two_stream_file),
                                    "text": "Peter Piper picked a peck", "language": "en"})
    assert '"small.en"' in str(result) and "two_stream.mkv" in str(result)
    for kw, says in [({"text": "x"}, "text, text_file, language and track go with recording"),
                     ({"recording": str(two_stream_file)}, "409: the text of what is said in two_stream.mkv is empty"),
                     ({"recording": str(two_stream_file), "text": "x", "track": 0}, "track is numbered from 1")]:
        with pytest.raises(actions.ActionError, match=says):
            actions.run_benchmark(**kw)


def test_no_speech_model_is_removed_while_a_benchmark_waits_or_runs(api, models, monkeypatch, capsys):  # noqa: F811
    from app.jobs import JobStatus
    removed = []
    monkeypatch.setattr(modelstore, "remove", lambda e: removed.append(e.id))
    state = api.app.state
    job = state.jobs.create()
    assert actions.remove_model("whisper:small.en") == {"removed": True}      # another kind of run holds nothing back
    state.benchmarks[job.id] = {"results": [], "info": {}}
    for status in (JobStatus.PENDING, JobStatus.RUNNING):
        job.status = status
        for name in ("whisper:small", "speech:parakeet-ultra"):
            with pytest.raises(actions.ActionError, match="409: a Benchmark is in progress"):
                actions.remove_model(name)
    assert cli.main(["remove-model", "whisper:small"]) == 1 and "a Benchmark is in progress" in capsys.readouterr().err
    with pytest.raises(Exception, match="409: a Benchmark is in progress"):
        _mcp("remove_model", {"model_id": "whisper:small"})
    assert actions.remove_model("align:nl") == {"removed": True}              # a Benchmark times no words
    job.status = JobStatus.DONE
    assert actions.remove_model("whisper:small") == {"removed": True}
    assert removed == ["whisper:small.en", "align:nl", "whisper:small"]


def test_the_history_lists_reads_after_a_restart_and_removes_runs(api, models, monkeypatch, two_stream_file, capsys):  # noqa: F811
    first = actions.run_benchmark(wait=True)["id"]
    second = actions.run_benchmark(wait=True, recording=str(two_stream_file), text="Peter Piper picked a peck",
                                   language="en")["id"]
    runs = actions.list_benchmarks()
    assert [r["id"] for r in runs["runs"]][:2] in ([second, first], [first, second]) and runs["unreadable"] == []
    by_id = {r["id"]: r for r in runs["runs"]}
    assert by_id[second]["recording"] == {"file": "two_stream.mkv", "path": str(two_stream_file)}
    assert by_id[second]["tests"] == ["English", "two_stream.mkv"] and by_id[second]["models"] == 3
    assert by_id[second]["best"]["test"] == "two_stream.mkv" and by_id[second]["best"]["wer"] == 0.0
    assert by_id[second]["tied"] == sum(r["wer"] == 0.0 for r in actions.get_benchmark(second)["results"]
                                        if r["test"] == "two_stream.mkv")
    assert by_id[first]["recording"] is None and by_id[first]["status"] == "done" and by_id[first]["date"]

    _restart(monkeypatch)                                            # the runs are no longer in memory
    old = actions.get_benchmark(second)
    assert old["status"] == "done" and old["tests"][1]["file"] == "two_stream.mkv" and "version" not in old
    assert [r["model"] for r in old["results"] if r["test"] == "two_stream.mkv"][2] == "small.en"
    assert cli.main(["--json", "get-benchmark", first]) == 0 and json.loads(capsys.readouterr().out)["id"] == first

    listed = _mcp("list_benchmarks", {}).content[0].text
    assert first in listed and '"tied"' in listed
    assert cli.main(["list-benchmarks"]) == 0 and "tied=" in capsys.readouterr().out   # beside best, in plain text
    assert cli.main(["remove-benchmark", first]) == 0
    capsys.readouterr()
    assert [r["id"] for r in actions.list_benchmarks()["runs"]] == [second]
    with pytest.raises(actions.ActionError, match="404: unknown job"):
        actions.get_benchmark(first)
    with pytest.raises(actions.ActionError, match="404: unknown job"):
        actions.remove_benchmark(first)
    _mcp("remove_benchmark", {"run_id": second})
    assert actions.list_benchmarks()["runs"] == []


def test_a_run_is_kept_however_it_ends_but_not_when_it_timed_nothing(api, monkeypatch, fake):  # noqa: F811
    monkeypatch.setattr(modelstore, "is_installed", lambda e: e.id in ("whisper:small", "whisper:medium"))
    state = api.app.state

    def failing(name, *a):
        if name == "small":                                          # medium goes first, then small fails
            raise RuntimeError("model.bin is damaged")             # out of memory would skip it instead
        return _Model(name, fake.heard)
    monkeypatch.setattr(benchmark, "_load_model", failing)
    monkeypatch.setattr(benchmark, "warm_up", lambda names, test: None)   # it would load small first
    out = _done(actions.run_benchmark()["job_id"])
    assert out["status"] == "error" and out["error"] == "model.bin is damaged" and [r["model"] for r in out["results"]] == ["medium"]
    kept = actions.list_benchmarks()["runs"]
    assert [(r["id"], r["status"], r["models"]) for r in kept] == [(out["id"], "error", 1)]

    monkeypatch.setattr(benchmark, "_load_model", lambda name, *a: (_ for _ in ()).throw(RuntimeError("no GPU")))
    out = _done(actions.run_benchmark()["job_id"])
    assert out["status"] == "error" and out["results"] == []
    assert len(actions.list_benchmarks()["runs"]) == 1               # nothing timed: not kept

    removed = kept[0]["id"]                                          # removed while still in memory
    actions.remove_benchmark(removed)
    with pytest.raises(actions.ActionError, match=f"404: Benchmark run {removed} was removed from the history"):
        actions.get_benchmark(removed)
    job = state.jobs.create()                                        # one still going can't be removed
    state.benchmarks[job.id] = {"results": [], "info": {}}
    with pytest.raises(actions.ActionError, match="409: it is still running: cancel it first"):
        actions.remove_benchmark(job.id)
