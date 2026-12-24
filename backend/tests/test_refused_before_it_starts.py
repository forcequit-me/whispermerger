"""The CLI and MCP actions refuse what can't work with a plain reason, before anything runs: project and
file numbers below 1, unknown formats, an output folder that can't be made, a source that is no
transcript. And a blank name in --names stays in its place."""

import json

import pytest

import actions
import cli
from app import routes
from tests.test_actions import _mcp, _until, api  # noqa: F401  (api: a fixture)

LINE = {"speaker": "A", "start": 0.0, "end": 1.0, "text": "hi"}


@pytest.fixture
def ran(api, monkeypatch):  # noqa: F811
    """The tracks that reached the speech model."""
    seen, stub = [], routes.api.transcribe_track
    monkeypatch.setattr(routes.api, "transcribe_track", lambda wav, **k: seen.append(wav) or stub(wav, **k))
    return seen


def test_project_and_file_numbers_below_1_are_refused_everywhere(api, two_stream_file, tmp_path):  # noqa: F811
    from mcp.server.mcpserver.exceptions import ToolError
    bid = actions.run_batch([str(two_stream_file)], out=str(tmp_path), formats=["txt"], wait=True)["batch_id"]
    sent = []
    real = actions._request
    actions._request = lambda method, path, *a, **k: sent.append((method, path)) or real(method, path, *a, **k)
    try:
        for n in (0, -1):
            for kw, what in (({"project": n}, "project"), ({"file": n}, "file"), ({"project": 1, "file": n}, "file")):
                for act in (actions.cancel, actions.get_transcript, actions.export,
                            lambda b, **k: actions.edit_lines(b, line=0, text="x", **k)):
                    with pytest.raises(actions.ActionError, match=f"no {what} {n}: .* numbered from 1"):
                        act(bid, **kw)
            for kw in ({"projects": [n]}, {"projects": [1, n]}, {"file": n}, {"projects": [n], "file": 1}):
                with pytest.raises(actions.ActionError, match=f"no (project|file) {n}: .* numbered from 1"):
                    actions.retry_batch(bid, **kw)
        assert sent == []                                    # nothing reached the server, so nothing was canceled
        assert cli.main(["cancel", bid, "--file", "0"]) == 1
        with pytest.raises(ToolError, match="numbered from 1"):
            _mcp("cancel", {"run_id": bid, "project": 0})
    finally:
        actions._request = real
    assert actions.get_batch(bid)["status"] == "done"
    assert actions.get_transcript(bid, file=1)["lines"] == actions.get_transcript(bid, project=1, file=1)["lines"]


def test_transcribe_checks_formats_and_folder_first(ran, two_stream_file, tmp_path, capsys):
    f = str(two_stream_file)
    (tmp_path / "taken").write_text("a file")
    for kw, why in (({"formats": ["srt", "docx"]}, "unknown format docx"), ({"formats": []}, "choose at least one format"),
                    ({"out": str(tmp_path / "taken")}, "can't be made or written in")):
        with pytest.raises(actions.ActionError, match=why):
            actions.transcribe([f], **{"out": str(tmp_path / "new"), **kw})
    assert cli.main(["transcribe", f, "--out", str(tmp_path / "taken" / "sub")]) == 1
    assert "can't be made or written in" in capsys.readouterr().err
    assert ran == [] and not (tmp_path / "new").exists()
    done = actions.transcribe([f], out=str(tmp_path / "new" / "sub"), formats=["txt"])
    assert len(done["files"]) == 1 and len(ran) == 2


def test_run_batch_checks_formats_and_folder_first(ran, api, two_stream_file, tmp_path):  # noqa: F811
    f = str(two_stream_file)
    (tmp_path / "taken").write_text("a file")
    out = str(tmp_path / "out")
    for kw, why in (({"formats": ["srt", "docx"]}, "unknown format docx"), ({"formats": []}, "choose at least one format"),
                    ({"projects": [{"paths": [f], "formats": ["doc"]}]}, "unknown format doc"),
                    ({"out": str(tmp_path / "taken" / "sub")}, "can't be made or written in")):
        with pytest.raises(actions.ActionError, match=why):
            actions.run_batch([f], **{"out": out, **kw})
    assert ran == [] and api.app.state.batches.all() == []
    b = actions.run_batch([], out=out, wait=True, projects=[{"paths": [f], "formats": None}])   # null: every format
    assert b["done"] == 1 and len(list((tmp_path / "out" / "Project 1").iterdir())) == 4


def test_the_batch_route_refuses_an_unknown_format_and_a_folder_that_cannot_be_made(ran, api, two_stream_file, tmp_path):  # noqa: F811
    fid = api.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()[0]["file_id"]
    (tmp_path / "taken").write_text("a file")

    def start(formats=("srt",), folder=tmp_path, **export):
        r = api.post("/api/batch", json={"output_folder": str(folder), "export": export, "projects": [{
            "name": "P", "formats": list(formats),
            "sources": [{"file_id": fid, "tracks": [{"track_index": 0, "speaker": "A"}]}]}]})
        return r.status_code, r.json().get("detail", "")
    assert start(["srt", "docx"]) == (400, "unsupported format docx")
    assert start([]) == (400, "choose at least one format")
    status, why = start(folder=tmp_path / "taken")
    assert status == 400 and "can't be made or written in" in why
    status, why = start(pad_seconds=-0.5)
    assert status == 400 and "padding can't be below 0" in why
    assert ran == [] and api.app.state.batches.all() == []


def test_a_blank_name_keeps_its_place(api, two_stream_file, tmp_path):  # noqa: F811
    parse = lambda names: cli.build_parser().parse_args(["transcribe", "a.wav", "--names", names]).names
    assert parse(",Guest") == ["", "Guest"] and parse("Host, , Guest") == ["Host", "", "Guest"]
    assert cli.build_parser().parse_args(["transcribe", "a.wav", "--formats", "srt,,txt,"]).formats == ["srt", "txt"]
    f = str(two_stream_file)
    job = actions.transcribe([f], names=parse(",Guest"), wait=True)["job_id"]
    assert [t["speaker"] for t in actions.get_transcript(job, full=True)["sources"][0]["tracks"]] == ["Speaker 1", "Guest"]
    assert cli.main(["run-batch", f, "--names", ",Guest", "--out", str(tmp_path), "--formats", "json", "--wait"]) == 0
    written = json.loads(next(tmp_path.rglob("*.json")).read_text("utf-8"))
    assert [t["speaker"] for t in written["sources"][0]["tracks"]] == ["Speaker 1", "Guest"]


def test_a_source_that_is_no_transcript_gets_a_plain_answer(api, tmp_path, capsys):  # noqa: F811
    from mcp.server.mcpserver.exceptions import ToolError
    put = lambda name, text, enc="utf-8": (tmp_path / name).write_text(text, enc) and str(tmp_path / name)
    whisper = json.dumps({"segments": [{"id": 0, "start": 0, "end": 1, "text": "hi"}]})
    cases = [
        (str(tmp_path / "my talk.json"), "there is no file .*my talk.json"), ("no such.srt", "there is no file no such.srt"),
        ("my talk", "there is no file my talk"), (str(tmp_path / "gone"), "there is no file"),
        (put("talk.docx", "x"), "talk.docx isn't a transcript file"), (put("notes", "x"), "notes isn't a transcript file"),
        (str(tmp_path), "is a folder"), (put("bad.json", "{oops"), "bad.json can't be read as JSON"),
        (put("wide.json", "{}", "utf-16"), "wide.json can't be read as JSON"),
        (put("other.json", '{"name": 1}'), 'needs a "segments" list'), (put("list.json", "[1]"), 'needs a "segments" list'),
        (put("whisper.json", whisper), "isn't a WhisperMerger transcript")]
    for source, why in cases:
        for act in (actions.get_transcript, actions.export, lambda s: actions.edit_lines(s, line=0, text="x"),
                    lambda s: actions.edit_lines(s, line=0, text="x", out=str(tmp_path / "copy.json"))):
            with pytest.raises(actions.ActionError, match=why):
                act(source)
    assert cli.main(["get-transcript", "no such.srt"]) == 1 and "there is no file" in capsys.readouterr().err
    with pytest.raises(ToolError, match="there is no file"):
        _mcp("get_transcript", {"source": "no such.srt"})


def test_a_json_with_a_byte_order_mark_opens(api, tmp_path):  # noqa: F811
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"segments": [LINE]}), "utf-8-sig")
    assert actions.get_transcript(str(p))["lines"][0]["text"] == "hi"
    copy = actions.edit_lines(str(p), line=0, text="ho", out=str(tmp_path / "c.json"))["file"]
    assert actions.get_transcript(copy)["lines"][0]["text"] == "ho"
    assert actions.export(str(p), formats=["txt"])["files"]


def test_a_job_id_keeps_working(api, two_stream_file, tmp_path, monkeypatch):  # noqa: F811
    job = actions.transcribe([str(two_stream_file)], wait=True)["job_id"]
    monkeypatch.chdir(tmp_path)
    (tmp_path / job).mkdir()                                 # a folder named after the job doesn't take its place
    assert actions.get_transcript(job)["lines"]
    assert actions.edit_lines(job, line=0, text="x")["changed_lines"] == 1
    with pytest.raises(actions.ActionError, match="404: unknown job"):
        actions.get_transcript("0" * 32)
