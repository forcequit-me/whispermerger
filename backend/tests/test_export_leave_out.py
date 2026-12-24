"""`export`'s leave_out_speakers: the same files and preview as the page's Export with those speakers
switched off (the page's own exportState, run in Node), and the transcript stays as it was."""

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from app import modelstore
from tests.test_actions import api  # noqa: F401  (api: the fixture)
from tests.test_export_preview import FORMATS, _line, _talk
from tests.test_fillers import APP_JS, _node, _page_fn

import actions
import cli

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")

# the action's options, and the same ones as the page sends them
OPTION_SETS = [
    ({}, {}),
    ({"max_chars": 20, "max_lines": 1, "min_duration": 2.5}, {"chars_per_line": 20, "max_lines": 1, "min_duration": 2.5}),
    ({"pad": 0.25, "safe_cut": True}, {"pad_seconds": 0.25, "safe_cut": True}),
    ({"show_speakers": False, "txt_timestamps": False}, {"show_speakers": False, "txt_timestamps": False}),
    ({"name_on_change": True, "edited_timing": "whole"}, {"label_on_change": True, "edited_timing": "whole"}),
]


def _three() -> dict:
    """Ana, Bruno and Carla, with flags, a filler-only line, tracks and recorded languages."""
    t = _talk()
    t["segments"].insert(9, _line("Carla", 85.0, "Carla cuts in here", flags=["overlap"]))
    t["segments"].insert(12, _line("Carla", 105.0, "(yeah)", flags=["backchannel"]))
    t["sources"][0]["tracks"] = [{"track_index": k, "speaker": s} for k, s in enumerate(["Ana", "Bruno", "Carla"])]
    t["languages"].append({"speaker": "Carla", "language": "en"})
    return t


def _page_sends(merged: dict, off: list[str]) -> dict:
    """The transcript the page's Export sends with the speakers `off` switched off."""
    sent = "{ ...merged, segments: segs }"
    assert f"const out = {sent}" in APP_JS.read_text("utf-8")
    return _node("const FILLERS = { on: false }, changedByHand = new WeakSet();\n"
                 + _page_fn("distinctSpeakers") + _page_fn("exportState")
                 + f"const merged = {json.dumps(merged)};\n"
                 f"const {{ segs }} = exportState({{ _disabled: new Set({json.dumps(off)}) }}, merged);\n"
                 f"process.stdout.write(JSON.stringify({sent}));")


def _same_as_the_page(client, source: str, merged: dict, off: list[str], out: Path, kw=None, options=None, **where):
    sent = _page_sends(merged, off)
    assert len(sent["segments"]) < len(merged["segments"])
    kw, options = kw or {}, options or {}
    files = actions.export(source, out=str(out), formats=FORMATS, filename="x", leave_out_speakers=off, **kw, **where)["files"]
    for fmt, f in zip(FORMATS, files):
        page = client.post(f"/api/export?format={fmt}", json={"merged": sent, "options": options, "filename": "x"})
        assert page.status_code == 200 and Path(f).read_bytes() == page.content, fmt
    shown = actions.export(source, formats=FORMATS, preview=True, leave_out_speakers=off, **kw, **where)["previews"]
    assert shown == client.post("/api/export-preview", json={"merged": sent, "options": options,
                                                             "formats": FORMATS}).json()["previews"]


@needs_node
@pytest.mark.parametrize("fillers_on", [False, True])
@pytest.mark.parametrize("kw, options", OPTION_SETS)
def test_a_transcript_file_as_the_page_exports_it(api, tmp_path, kw, options, fillers_on):
    actions.set_remove_fillers(fillers_on)
    assert modelstore.remove_fillers() is fillers_on
    src = tmp_path / "talk.json"
    src.write_text(json.dumps(_three()), "utf-8")
    before = src.read_bytes()
    for off in (["Bruno"], ["Ana", "Carla"]):
        _same_as_the_page(api, str(src), _three(), off, tmp_path / "out", kw, options)
    assert src.read_bytes() == before


@needs_node
def test_a_job_and_a_batch_file_as_the_page_exports_them(api, two_stream_file, tmp_path):
    job = actions.transcribe([str(two_stream_file)], names=["Host", "Guest"], wait=True)["job_id"]
    batch = actions.run_batch([str(two_stream_file)], names=["Host", "Guest"], out=str(tmp_path / "batch"),
                              wait=True)["batch_id"]
    joined = actions.run_batch([str(two_stream_file)], names=["Host", "Guest"], out=str(tmp_path / "joined"),
                               per_file=False, wait=True)["batch_id"]
    for source, where in ((job, {}), (batch, {"file": 1}), (joined, {"project": 1})):
        before = actions.get_transcript(source, full=True, raw=True, **where)
        assert {s["speaker"] for s in before["segments"]} == {"Host", "Guest"}
        _same_as_the_page(api, source, before, ["Guest"], tmp_path / "out", **where)
        assert "Guest" not in (tmp_path / "out" / "x.srt").read_text("utf-8")
        assert actions.get_transcript(source, full=True, raw=True, **where) == before


@pytest.mark.parametrize("fmt", ["srt", "txt", "csv"])
def test_a_transcript_file_of_another_kind(api, tmp_path, fmt):
    src, out = tmp_path / "talk.json", tmp_path / "out"
    src.write_text(json.dumps(_three()), "utf-8")
    other, = actions.export(str(src), out=str(tmp_path), formats=[fmt], filename="other")["files"]
    before = Path(other).read_bytes()
    assert b"Bruno" in before
    f, = actions.export(other, out=str(out), formats=["txt"], leave_out_speakers=["Bruno"])["files"]
    text = Path(f).read_text("utf-8")
    assert "Bruno:" not in text and "Ana:" in text and "Carla:" in text
    assert Path(other).read_bytes() == before


def test_the_safe_cut_note_counts_the_lines_that_are_written(api, tmp_path):
    src = tmp_path / "talk.json"
    src.write_text(json.dumps(_three()), "utf-8")
    for kw in ({"preview": True}, {"out": str(tmp_path / "out")}):
        note = actions.export(str(src), safe_cut=True, leave_out_speakers=["Bruno", "Carla"], **kw)["note"]
        assert note.startswith("12 of 12 lines have no safe cut times")


def test_a_name_no_line_has_and_every_speaker_are_refused_before_anything_is_written(api, tmp_path):
    src, out = tmp_path / "talk.json", tmp_path / "out"
    src.write_text(json.dumps(_three()), "utf-8")
    for kw in ({}, {"preview": True}):
        for name in ("Nobody", "bruno", " Bruno"):        # as remove_speaker: the name as the lines have it
            with pytest.raises(actions.ActionError) as e:
                actions.export(str(src), out=str(out), leave_out_speakers=["Ana", name], **kw)
            assert str(e.value) == f"no speaker {name!r} (speakers: Ana, Bruno, Carla)"
        with pytest.raises(actions.ActionError, match="every speaker is left out, so there is nothing to export"):
            actions.export(str(src), out=str(out), leave_out_speakers=["Ana", "Bruno", "Carla"], **kw)
    assert [p.name for p in tmp_path.iterdir()] == ["talk.json"]


def test_on_the_command_line_and_as_an_mcp_tool(api, tmp_path, capsys):
    import mcp_server
    src = tmp_path / "talk.json"
    src.write_text(json.dumps(_three()), "utf-8")
    assert cli.main(["export", str(src), "--out", str(tmp_path / "cli"), "--formats", "txt,json",
                     "--leave-out-speakers", "Bruno, Carla"]) == 0
    asyncio.run(mcp_server.server.call_tool("export", {"source": str(src), "out": str(tmp_path / "mcp"),
                                                       "formats": ["txt", "json"], "leave_out_speakers": ["Bruno", "Carla"]}))
    for name in ("talk.txt", "talk.json"):
        assert (tmp_path / "cli" / name).read_bytes() == (tmp_path / "mcp" / name).read_bytes()
    got = json.loads((tmp_path / "cli" / "talk.json").read_text("utf-8"))
    assert {s["speaker"] for s in got["segments"]} == {"Ana"}
    # as in the page's JSON, the tracks and recorded languages still name everyone
    assert [t["speaker"] for t in got["sources"][0]["tracks"]] == [x["speaker"] for x in got["languages"]] == ["Ana", "Bruno", "Carla"]
    capsys.readouterr()
    assert cli.main(["export", str(src), "--leave-out-speakers", "Nobody"]) == 1
    assert capsys.readouterr().err == "error: no speaker 'Nobody' (speakers: Ana, Bruno, Carla)\n"
