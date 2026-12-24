"""CLI + MCP actions (#36), run against the real app through FastAPI's TestClient (no port, no GPU)."""

import json
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import routes
from app.main import create_app

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402


def _stub_transcribe(_wav, **_kw):
    return {"segments": [{"start": 0.0, "end": 1.0, "text": "hello",
                          "words": [{"word": "hello", "start": 0.0, "end": 1.0}]}]}


@pytest.fixture
def api(monkeypatch):
    """Point the actions at an in-process app instead of the local server."""
    monkeypatch.setattr(routes.api, "transcribe_track", _stub_transcribe)
    client = TestClient(create_app())

    def request(method, path, body=None, timeout=120, raw=False):
        r = client.request(method, path, json=body)
        if r.status_code >= 400:
            raise actions.ActionError(f"{r.status_code}: {r.json().get('detail')}")
        return r.content if raw else r.json()

    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "_listening", lambda: True)
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    monkeypatch.setattr(actions.time, "sleep", lambda s: None)
    return client


def _held(monkeypatch) -> threading.Event:
    """Transcription waits until the test sets this, so a run can be controlled while it is running."""
    gate = threading.Event()

    def stub(_wav, **_kw):
        gate.wait(5)
        return _stub_transcribe(_wav)

    monkeypatch.setattr(routes.api, "transcribe_track", stub)
    monkeypatch.setattr(routes.api, "unload_models", lambda: None)
    return gate


def _until(check, seconds: float = 5) -> None:
    deadline = time.time() + seconds
    while not check() and time.time() < deadline:
        pass
    assert check()


def test_transcribe_edit_export(api, two_stream_file, tmp_path):
    job = actions.transcribe([str(two_stream_file)], names=["Host", "Guest"], out=str(tmp_path),
                             formats=["srt", "json"])
    assert job["status"] == "done" and len(job["files"]) == 2
    t = actions.get_transcript(job["job_id"])
    assert t["speakers"] == ["Guest", "Host"]

    actions.edit_lines(job["job_id"], rename_from="Host", rename_to="Presenter")
    actions.edit_lines(job["job_id"], line=0, text="fixed")
    t = actions.get_transcript(job["job_id"])
    assert "Presenter" in t["speakers"] and t["lines"][0]["text"] == "fixed"
    assert "edited" in t["lines"][0]["flags"]

    out = actions.export(job["job_id"], out=str(tmp_path), formats=["srt"], filename="cut")
    assert "Presenter: " in Path(out["files"][0]).read_text("utf-8")
    # a saved .json transcript exports too, next to itself by default
    saved = next(f for f in job["files"] if f.endswith(".json"))
    assert actions.export(saved, formats=["txt"])["files"][0].startswith(str(tmp_path))
    # TXT keeps "[start --> end]" by default; the switch drops it (and the names, with show_speakers off).
    # The saved file was written before the rename above, so it still says Host.
    txt = lambda **kw: Path(actions.export(saved, formats=["txt"], **kw)["files"][0]).read_text("utf-8")
    assert txt().startswith("[00:00:00,000 --> ")
    assert txt(txt_timestamps=False) == "Host: hello\nGuest: hello"
    assert txt(txt_timestamps=False, show_speakers=False) == "hello\nhello"

    with pytest.raises(actions.ActionError, match="no line 99: lines are numbered 0 to"):
        actions.edit_lines(job["job_id"], line=99, text="x")
    with pytest.raises(actions.ActionError, match=r"no speaker 'Nobody' \(speakers: Guest, Presenter\)"):
        actions.edit_lines(job["job_id"], rename_from="Nobody", rename_to="X")
    with pytest.raises(actions.ActionError, match="say what to change"):
        actions.edit_lines(job["job_id"], line=0)
    assert {m["id"].split(":")[0] for m in actions.list_models()["models"]} == {"whisper", "speech"}


def test_export_min_duration_and_edited_timing(api, tmp_path):
    """A line whose last word was edited: the three SRT timings for it, and the shortest subtitle."""
    words = [{"word": w, "start": s, "end": s + 1} for w, s in (("aaaa", 0), ("bbbb", 1), ("cccc", 8), ("dddd", 9))]
    src = tmp_path / "talk.json"
    src.write_text(json.dumps({"segments": [{"speaker": "A", "start": 0, "end": 10, "text": "aaaa bbbb cccc dddx",
                                             "words": words, "flags": ["edited"]}]}), "utf-8")

    def cues(**kw):
        out = actions.export(str(src), formats=["srt"], max_chars=9, max_lines=1, show_speakers=False, **kw)
        return [ln for ln in Path(out["files"][0]).read_text("utf-8").splitlines() if "-->" in ln]

    assert cues() == ["00:00:00,000 --> 00:00:02,000", "00:00:08,000 --> 00:00:10,000"]    # align: the default
    assert cues(edited_timing="even") == ["00:00:00,000 --> 00:00:05,000", "00:00:05,000 --> 00:00:10,000"]
    assert cues(edited_timing="whole") == ["00:00:00,000 --> 00:00:10,000"]
    assert cues(min_duration=3)[0] == "00:00:00,000 --> 00:00:03,000"
    with pytest.raises(actions.ActionError, match="edited_timing is one of align, even, whole"):
        cues(edited_timing="guess")
    a = cli.build_parser().parse_args(["export", "x.json", "--min-duration", "2.5", "--edited-timing", "whole"])
    assert a.min_duration == 2.5 and a.edited_timing == "whole"
    assert cli.build_parser().parse_args(["export", "x.json"]).edited_timing == "align"


def test_srt_txt_csv_transcripts_round_trip(api, tmp_path):
    """What export writes for each format reads back as the same lines (as Edit Transcript opens them)."""
    segs = [{"speaker": "Ana", "start": 0.0, "end": 1.5, "text": 'Hello, "world": it\'s 10:30',
             "words": [], "flags": ["overlap", "edited"]},
            {"speaker": "Speaker 2", "start": 3723.25, "end": 3725.0, "text": "Olá, então", "words": [], "flags": []}]
    src = tmp_path / "talk.json"
    src.write_text(json.dumps({"segments": segs}), "utf-8")
    plain = [{**s, "flags": []} for s in segs]                    # only CSV and JSON keep the flags

    def back(fmt, **kw):
        path = actions.export(str(src), out=str(tmp_path / "out"), formats=[fmt], **kw)["files"][0]
        return actions.get_transcript(path, full=True)["segments"]

    assert back("csv") == segs
    assert back("srt") == plain
    assert back("txt") == plain
    assert back("txt", txt_timestamps=False) == [{**s, "start": 0.0, "end": 0.0, "flags": ["no_timing"]} for s in segs]
    assert back("txt", txt_timestamps=False, show_speakers=False)[1]["speaker"] == "Speaker"   # no name written

    # the numbered view, and exporting on from such a file (next to it by default)
    srt = tmp_path / "out" / "talk.srt"
    t = actions.get_transcript(str(srt))
    assert t["speakers"] == ["Ana", "Speaker 2"] and t["lines"][1] == {
        "line": 1, "start": 3723.25, "end": 3725.0, "speaker": "Speaker 2", "text": "Olá, então", "flags": []}
    made = actions.export(str(srt), formats=["csv"], filename="again")["files"][0]
    assert Path(made) == tmp_path / "out" / "again.csv" and actions.get_transcript(made, full=True)["segments"] == plain
    before = srt.read_bytes()
    with pytest.raises(actions.ActionError, match="would write over talk.srt"):
        actions.export(str(srt))                                  # srt -> the same .srt
    assert srt.read_bytes() == before
    (tmp_path / "empty.txt").write_text(" \n", "utf-8")
    with pytest.raises(actions.ActionError, match="no transcript lines found in empty.txt"):
        actions.get_transcript(str(tmp_path / "empty.txt"))


def test_edit_lines_on_a_transcript_file(api, tmp_path):
    """A file is edited into a new .json, never over itself; a .json edit_lines wrote is edited in place."""
    words = [{"word": "hello", "start": 0.0, "end": 0.5}, {"word": "there", "start": 0.5, "end": 1.0}]
    src = tmp_path / "talk.json"
    src.write_text(json.dumps({"segments": [
        {"speaker": "Host", "start": 0.0, "end": 1.0, "text": "hello there", "words": words, "flags": ["overlap"]},
        {"speaker": "Ana", "start": 2.0, "end": 3.0, "text": "hi", "words": [], "flags": []}]}), "utf-8")
    actions.export(str(src), formats=["srt", "txt", "csv"])
    for fmt in ("json", "srt", "txt", "csv"):
        f = tmp_path / f"talk.{fmt}"
        before, copy = f.read_bytes(), tmp_path / "edits" / f"{fmt}.json"
        assert actions.edit_lines(str(f), line=1, text="hi all", out=str(copy)) == {
            "changed_lines": 1, "lines": 2, "file": str(copy.resolve())}
        assert f.read_bytes() == before
        t = actions.get_transcript(str(copy))
        assert t["speakers"] == ["Ana", "Host"] and t["lines"][1]["text"] == "hi all"
        assert t["lines"][1]["flags"] == ["edited"]                 # as on a job's line
    kept = actions.get_transcript(str(tmp_path / "edits" / "json.json"), full=True)["segments"][0]
    assert kept["words"] == words and kept["flags"] == ["overlap"]

    srt = tmp_path / "talk.srt"
    with pytest.raises(actions.ActionError, match="talk.srt is a transcript file: add out"):
        actions.edit_lines(str(srt), line=0, text="x")
    for same in (src, tmp_path / "TALK.JSON"):                    # paths compare case-insensitively on Windows
        with pytest.raises(actions.ActionError, match="would write over talk.json, the original"):
            actions.edit_lines(str(src), line=0, text="x", out=str(same))
    with pytest.raises(actions.ActionError, match="out must end in .json"):
        actions.edit_lines(str(srt), line=0, text="x", out=str(tmp_path / "talk2.srt"))
    with pytest.raises(actions.ActionError, match="out is only for a transcript file"):
        actions.edit_lines("some-job-id", line=0, text="x", out=str(tmp_path / "x.json"))
    assert not (tmp_path / "talk2.srt").exists() and not (tmp_path / "x.json").exists()

    # the copy carries the mark, so edits in a row go back into it: with out left out, or out the same file
    copy = tmp_path / "edits" / "srt.json"
    assert json.loads(copy.read_text("utf-8"))["edit_lines_copy"] is True
    actions.edit_lines(str(copy), rename_from="Host", rename_to="Presenter")
    actions.edit_lines(str(copy), line=1, delete=True, out=str(copy))
    t = actions.get_transcript(str(copy))
    assert t["speakers"] == ["Presenter"] and len(t["lines"]) == 1
    # and it reads and exports exactly like the same .json without the mark
    plain = tmp_path / "plain.json"
    plain.write_text(json.dumps({k: v for k, v in json.loads(copy.read_text("utf-8")).items()
                                 if k != "edit_lines_copy"}), "utf-8")
    assert actions.get_transcript(str(copy)) == actions.get_transcript(str(plain))
    a = actions.export(str(copy), out=str(tmp_path / "a"), filename="t", formats=["srt", "json"])["files"]
    b = actions.export(str(plain), out=str(tmp_path / "b"), filename="t", formats=["srt", "json"])["files"]
    assert [Path(f).read_bytes() for f in a] == [Path(f).read_bytes() for f in b]
    assert "Presenter: hello there" in Path(a[0]).read_text("utf-8")


def test_hand_written_srt_txt_csv_parse_like_the_app():
    # no cue number, "." before the milliseconds, a two-line cue, a cue with no name, junk between cues
    srt = "00:00:01.5 --> 00:00:02,250\nAna: one\ntwo\n\n\n7\n01:00:00,000 --> 01:00:01,000\nno name here\n\nnot a cue\n"
    assert [(s["speaker"], s["start"], s["end"], s["text"]) for s in actions._parse_srt(srt)] == [
        ("Ana", 1.5, 2.25, "one two"), ("Ana", 3600.0, 3601.0, "no name here")]      # the name before it: the first cue has one
    txt = actions._parse_txt("[00:00:01,000 --> 00:00:02,000] Ana: hi\n\n  just text\nBo: named, no time\n")
    assert [(s["speaker"], s["start"], s["text"], s["flags"]) for s in txt] == [
        ("Ana", 1.0, "hi", []), ("Speaker", 0.0, "just text", ["no_timing"]), ("Bo", 0.0, "named, no time", ["no_timing"])]
    # CSV: columns by header name in any order; without a header, in the export's order; blank rows skipped
    by_name = actions._parse_csv('start,end,text,speaker\n1,2.5,"a, ""b""\nc",Ana\n\n,,only text,\n')
    assert by_name == [
        {"speaker": "Ana", "start": 1.0, "end": 2.5, "text": 'a, "b"\nc', "words": [], "flags": []},
        {"speaker": "Speaker", "start": 0.0, "end": 0.0, "text": "only text", "words": [], "flags": []}]
    assert actions._parse_csv("0,1,Ana,hi,overlap| edited\n")[0] == {
        "speaker": "Ana", "start": 0.0, "end": 1.0, "text": "hi", "words": [], "flags": ["overlap", "edited"]}


# Made-up snippets in the layout DaVinci Resolve writes (FR-UI-6), and in the Descript and Premiere Pro
# layouts, which are no longer read as transcripts with times (2026-11-30).
RESOLVE = ("[01:00:00:00 - 01:00:00:20]\n (Door Opens)\n\n[01:00:00:20 - 01:00:02:10]\nSpeaker 1\n Morning, all.\n\n"
           "[01:00:03:00 - 01:00:04:00]\n No speaker on this one.\n")
RESOLVE_CUT = ("[01:00:01:06 - 01:00:03:12]\r\nSpeaker 1\r\n Hello there.\r\n\r\n"
               "[01:00:04:00 - 01:00:05:15]\r\nUnknown\r\n Second line\r\n goes on.\r\n")
DESCRIPT = "A Title\n===\n\n[00:00:01] Ana: Hi there.\n\n[00:00:04] Bo: Hello, Ana. How are\nyou?\n"
PREMIERE = "00:00:01:06 - 00:00:03:12\nSpeaker 1\nHello there.\n\n00:00:04:00 - 00:00:05:15\nUnknown\nSecond line.\n"


def _rows(segs):
    return [(s["speaker"], s["start"], s["end"], s["text"]) for s in segs]


def test_resolve_is_told_from_our_own_txt():
    assert actions._txt_layout(RESOLVE) == "resolve"
    for own in ("[00:00:01,000 --> 00:00:02,000] Ana: hi\n[00:00:02,000 --> 00:00:03,000] Bo: yo\n",
                "Ana: hi\nBo: no timestamps\n", "just text\n", "", DESCRIPT, PREMIERE):
        assert actions._txt_layout(own) is None
    # our own TXT export is read as before, whatever the layouts
    assert _rows(actions._parse_txt("[00:00:01.000 --> 00:00:02.500] Ana: hi\n")) == [("Ana", 1.0, 2.5, "hi")]


def test_descript_and_premiere_files_open_as_untimed_text(tmp_path):
    # like any other text without WhisperMerger's timestamps: each line at 0, flagged no_timing
    for name, text in (("d.txt", DESCRIPT), ("p.txt", PREMIERE)):
        f = tmp_path / name
        f.write_text(text, "utf-8")
        r = actions.get_transcript(str(f))
        want = [ln.strip() for ln in text.split("\n") if ln.strip()]
        assert [ln["text"] for ln in r["lines"]] == want
        assert all(ln["start"] == ln["end"] == 0 and ln["flags"] == ["no_timing"] for ln in r["lines"])
        assert "timeline_start" not in r


def test_resolve_lines_and_times():
    # the hour the first line is in is removed; a one-line block (a sound label) gets the speaker CC
    segs, start = actions._parse_layout(RESOLVE, 24)
    assert start == "01:00:00:00"
    assert _rows(segs) == [
        ("CC", 0.0, 0.833, "(Door Opens)"), ("Speaker 1", 0.833, 2.417, "Morning, all."),
        ("CC", 3.0, 4.0, "No speaker on this one.")]
    later, start = actions._parse_layout("[01:00:05:00 - 01:00:06:00]\nSpeaker 2\n Hi.\n", 24)
    assert _rows(later) == [("Speaker 2", 5.0, 6.0, "Hi.")] and start == "01:00:00:00"   # the hour, not the first line's start
    at_zero, start = actions._parse_layout("[00:00:05:12 - 00:00:06:00]\nSpeaker 2\n Hi.\n", 24)
    assert at_zero[0]["start"] == 5.5 and start == "00:00:00:00"
    no_bracket, _ = actions._parse_layout("[00:00:01:00 - 00:00:02:00\nAna\n hi\n\n[00:00:03:00 - 00:00:04:00]\nBo\n yo\n", 24)
    assert _rows(no_bracket) == [("Ana", 1.0, 2.0, "hi"), ("Bo", 3.0, 4.0, "yo")]   # a "]" lost by hand


def test_frame_times_at_several_rates():
    sec, zero = actions._frame_seconds, (0, 0, 0, 0)
    assert sec((0, 0, 1, 12, False), 24, zero) == 1.5
    assert sec((0, 0, 1, 12, False), 25, zero) == 1.48
    assert sec((0, 0, 1, 15, False), 30, zero) == 1.5
    assert sec((0, 0, 1, 30, False), 60, zero) == 1.5
    # 23.976 / 29.97 / 59.94 count 24 / 30 / 60 frames a labelled second, played slightly slower:
    assert sec((0, 0, 1, 6, False), 23.976, zero) == 1.251                     # frame 30 / 23.976
    assert sec((1, 0, 0, 0, False), 23.976, zero) == 3603.604                  # an hour of labels is 3.6 s longer
    assert sec((1, 0, 0, 0, False), 29.97, zero) == 3603.604
    assert sec((1, 0, 0, 0, False), 30, zero) == 3600.0
    assert sec((1, 0, 0, 0, False), 59.94, zero) == 3603.604
    # drop-frame (";") labels keep to the clock: frame numbers are skipped every minute but each tenth
    assert sec((1, 0, 0, 0, True), 29.97, zero) == 3600.0                      # 107892 frames
    assert sec((1, 0, 0, 0, True), 59.94, zero) == 3600.0                      # 215784 frames
    assert sec((0, 1, 0, 2, True), 29.97, zero) == 60.06                       # 00:01:00;02 is frame 1800
    assert sec((0, 10, 0, 0, True), 29.97, zero) == 600.0                      # frame 17982
    assert sec((1, 0, 0, 12, False), 24, (1, 0, 0, 0)) == 0.5                  # counted from the start given
    assert sec((1, 0, 0, 12, False), 24, (0, 59, 59, 12)) == 1.0
    dropped, start = actions._parse_layout("[00:00:59;29 - 00:01:00;02]\nAna\n hi\n", 29.97)
    assert _rows(dropped) == [("Ana", 60.027, 60.06, "hi")]                    # frames 1799 and 1800
    assert start == "00:00:00;00"                                              # the guess is written as the file counts


def test_frame_rate_through_the_actions_cli_and_mcp(api, tmp_path, capsys):
    from mcp.server.mcpserver.exceptions import ToolError
    src = tmp_path / "cut.txt"
    src.write_bytes(RESOLVE_CUT.encode("utf-8-sig"))
    starts = lambda r: [ln["start"] for ln in r["lines"]]
    assert starts(actions.get_transcript(str(src))) == [1.2, 4.0]               # the default, 30
    assert actions.FRAME_RATE == 30.0
    assert starts(actions.get_transcript(str(src), frame_rate=24)) == [1.25, 4.0]
    assert actions.get_transcript(str(src), frame_rate=25)["speakers"] == ["Speaker 1", "Unknown"]
    assert cli.main(["--json", "get-transcript", str(src), "--frame-rate", "24"]) == 0
    assert starts(json.loads(capsys.readouterr().out)) == [1.25, 4.0]
    _mcp("get_transcript", {"source": str(src), "frame_rate": 25})
    assert starts(actions.get_transcript(str(src), frame_rate=12.345)) == [1.46, 3.89]   # 18 and 48 frames, 12 a second
    for bad in (0, -1, float("nan"), float("inf")):                           # any positive number, nothing else
        with pytest.raises(actions.ActionError, match="^frame_rate must be a number above 0, such as 24, 25 or 29.97$"):
            actions.get_transcript(str(src), frame_rate=bad)
    with pytest.raises(ToolError, match="frame_rate must be a number above 0"):
        _mcp("get_transcript", {"source": str(src), "frame_rate": -1})
    with pytest.raises(ToolError):
        _mcp("get_transcript", {"source": str(src), "frame_rate": "fast"})
    assert cli.main(["get-transcript", str(src), "--frame-rate", "0"]) == 1
    assert "frame_rate must be a number above 0" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["get-transcript", str(src), "--frame-rate", "fast"])
    assert "invalid float value: 'fast'" in capsys.readouterr().err
    # export writes WhisperMerger's own formats: the TXT reads back as ours, at the times read
    out = actions.export(str(src), out=str(tmp_path / "out"), formats=["srt", "txt"], frame_rate=24)["files"]
    assert "00:00:01,250 --> 00:00:03,500" in Path(out[0]).read_text("utf-8")
    back = Path(out[1]).read_text("utf-8")
    assert actions._txt_layout(back) is None
    assert _rows(actions._parse_txt(back)) == _rows(actions._parse_layout(RESOLVE_CUT, 24)[0])
    # edit_lines: the copy keeps the times read at the rate given
    copy = actions.edit_lines(str(src), line=1, text="Changed.", out=str(tmp_path / "e.json"), frame_rate=24)["file"]
    assert [(s["start"], s["end"]) for s in actions.get_transcript(copy, full=True)["segments"]] == [(1.25, 3.5), (4.0, 5.625)]
    assert src.read_bytes() == RESOLVE_CUT.encode("utf-8-sig")


# Times of RESOLVE_CUT's two lines (01:00:01:06 - 01:00:03:12 and 01:00:04:00 - 01:00:05:15) by rate and start.
TIMELINE_TIMES = {
    (30, None): [(1.2, 3.4), (4.0, 5.5)], (30, "00:59:30:00"): [(31.2, 33.4), (34.0, 35.5)],
    (30, "01:00:01:06"): [(0.0, 2.2), (2.8, 4.3)], (30, "00:00:00:00"): [(3601.2, 3603.4), (3604.0, 3605.5)],
    (23.976, None): [(1.251, 3.504), (4.004, 5.631)], (23.976, "00:59:30:00"): [(31.281, 33.534), (34.034, 35.661)],
    (29.97, None): [(1.201, 3.403), (4.004, 5.506)], (29.97, "00:59:30:00"): [(31.231, 33.433), (34.034, 35.536)],
}


def test_timeline_start_through_the_actions_cli_and_mcp(api, tmp_path, capsys):
    from mcp.server.mcpserver.exceptions import ToolError
    src = tmp_path / "cut.txt"
    src.write_text(RESOLVE_CUT, "utf-8")
    times = lambda **kw: [(s["start"], s["end"]) for s in actions.get_transcript(str(src), full=True, **kw)["segments"]]
    for (rate, start), want in TIMELINE_TIMES.items():
        assert times(frame_rate=rate, timeline_start=start) == want, (rate, start)
    # the result says which start was used: the guess by default, else the one given
    assert actions.get_transcript(str(src))["timeline_start"] == "01:00:00:00"
    assert actions.get_transcript(str(src), timeline_start=" 00:59:30:00 ")["timeline_start"] == "00:59:30:00"
    assert actions.get_transcript(str(src), full=True)["timeline_start"] == "01:00:00:00"
    assert cli.main(["--json", "get-transcript", str(src), "--timeline-start", "00:59:30:00", "--frame-rate", "29.97"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["timeline_start"] == "00:59:30:00" and [ln["start"] for ln in r["lines"]] == [31.23, 34.03]
    # refusals, one sentence each
    for bad in ("1:00", "01:00:00", "01:60:00:00", "01:00:00:xx", "soon", ""):
        with pytest.raises(actions.ActionError, match=r"^timeline_start must be a timecode such as 01:00:00:00 "
                                                      r"\(hours:minutes:seconds:frames\)$"):
            actions.get_transcript(str(src), timeline_start=bad)
    with pytest.raises(actions.ActionError, match="^timeline_start 01:00:01:07 is later than the first line, "
                                                  "which starts at 01:00:01:06$"):
        actions.get_transcript(str(src), timeline_start="01:00:01:07")
    with pytest.raises(ToolError, match="timeline_start must be a timecode"):
        _mcp("get_transcript", {"source": str(src), "timeline_start": "noon"})
    with pytest.raises(ToolError, match="is later than the first line"):
        _mcp("get_transcript", {"source": str(src), "timeline_start": "02:00:00:00"})
    assert cli.main(["get-transcript", str(src), "--timeline-start", "02:00:00:00"]) == 1
    assert "timeline_start 02:00:00:00 is later than the first line" in capsys.readouterr().err
    assert cli.main(["export", str(src), "--timeline-start", "x"]) == 1
    assert "timeline_start must be a timecode" in capsys.readouterr().err
    # through MCP, export and edit_lines
    res = _mcp("get_transcript", {"source": str(src), "timeline_start": "00:59:30:00", "frame_rate": 23.976})
    r = json.loads(res.content[0].text)
    assert r["timeline_start"] == "00:59:30:00" and [ln["start"] for ln in r["lines"]] == [31.28, 34.03]
    out = actions.export(str(src), out=str(tmp_path / "out"), formats=["srt"], timeline_start="00:59:30:00")["files"]
    assert "00:00:31,200 --> 00:00:33,400" in Path(out[0]).read_text("utf-8")
    copy = actions.edit_lines(str(src), line=0, text="Hi.", out=str(tmp_path / "e.json"),
                              timeline_start="00:59:30:00", frame_rate=23.976)["file"]
    edited = json.loads(Path(copy).read_text("utf-8"))
    assert "timeline_start" not in edited                                     # the copy's times are already counted from it
    assert [(s["start"], s["end"]) for s in edited["segments"]] == TIMELINE_TIMES[(23.976, "00:59:30:00")]
    # other files have no timeline start
    own = tmp_path / "own.txt"
    own.write_text("[00:00:01.000 --> 00:00:02.500] Ana: hi\n", "utf-8")
    assert "timeline_start" not in actions.get_transcript(str(own), timeline_start="01:00:00:00")


def test_batch_on_a_folder(api, two_stream_file, tmp_path):
    b = actions.run_batch([str(two_stream_file.parent)], out=str(tmp_path / "out"), formats=["txt"], wait=True)
    assert b["status"] == "done" and b["done"] == b["files"] >= 1
    assert list((tmp_path / "out").rglob("*.txt"))


def test_run_batch_and_get_batch_count_the_same_files(api, two_stream_file, tmp_path):
    """Both count source files. get_batch used to count its items, so two files joined into one
    transcript were 2 for run_batch and 1 for get_batch."""
    f = str(two_stream_file)
    started = actions.run_batch([f, f], out=str(tmp_path), formats=["txt"], per_file=False)
    assert started["files"] == 2
    _until(lambda: actions.get_batch(started["batch_id"])["status"] == "done")
    b = actions.get_batch(started["batch_id"])
    assert (b["files"], b["done"], len(b["items"])) == (2, 2, 1)


def test_cli_has_a_command_per_action_and_parses_lists(api, two_stream_file, capsys):
    parser = cli.build_parser()
    a = parser.parse_args(["transcribe", "a.mov", "b.mov", "--names", "Host,Guest", "--tracks", "1,2", "--wait"])
    assert a.paths == ["a.mov", "b.mov"] and a.names == ["Host", "Guest"] and a.tracks == [1, 2] and a.wait
    assert parser.parse_args(["export", "x.json", "--no-show-speakers"]).show_speakers is False
    assert parser.parse_args(["export", "x.json"]).txt_timestamps is True
    assert parser.parse_args(["export", "x.json", "--no-txt-timestamps"]).txt_timestamps is False
    names = {fn.__name__.replace("_", "-") for fn in actions.ACTIONS}
    assert names <= set(parser._subparsers._group_actions[0].choices)
    # --help prints for the whole CLI and every command (a "%" in a docstring used to crash it)
    assert "get-progress" in parser.format_help()
    for sub in parser._subparsers._group_actions[0].choices.values():
        sub.format_help()

    assert cli.main(["--json", "add-files", str(two_stream_file)]) == 0
    assert json.loads(capsys.readouterr().out)[0]["tracks"][1]["track"] == 2
    assert cli.main(["add-files", str(two_stream_file)]) == 0        # without --json: a line per track
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[1] == "  tracks:" and lines[2].startswith("    - track=1, speaker=") and "[" not in out
    assert lines[3].startswith("    - track=2, speaker=")
    assert cli.main(["edit-lines", "nope"]) == 1                     # refused: nothing to change


def test_languages_i_use_is_read_and_set(api, monkeypatch, tmp_path, capsys):
    from app import modelstore
    monkeypatch.setattr(modelstore, "SETTINGS_FILE", tmp_path / "settings.json")
    assert actions.list_models()["my_languages"] == []                        # default: not set
    assert actions.set_my_languages(["pt", "en"]) == {"my_languages": ["en", "pt"]}
    assert actions.list_models()["my_languages"] == ["en", "pt"]
    with pytest.raises(actions.ActionError, match="unknown language code xx"):
        actions.set_my_languages(["en", "xx"])
    assert actions.list_models()["my_languages"] == ["en", "pt"]              # a refused list changes nothing
    assert actions.set_my_languages([]) == {"my_languages": []}               # empty: no restriction

    parser = cli.build_parser()
    assert parser.parse_args(["set-my-languages", "--languages", "en, pt"]).languages == ["en", "pt"]
    assert parser.parse_args(["set-my-languages"]).languages == []
    assert cli.main(["--json", "set-my-languages", "--languages", "nl"]) == 0
    assert json.loads(capsys.readouterr().out) == {"my_languages": ["nl"]}
    assert cli.main(["set-my-languages", "--languages", "xx"]) == 1           # refused, with the reason
    assert "unknown language code xx" in capsys.readouterr().err
    assert cli.main(["set-my-languages"]) == 0 and actions.list_models()["my_languages"] == []


def test_portuguese_settings_are_read_and_set(api, monkeypatch, tmp_path, capsys):
    from app import modelstore
    monkeypatch.setattr(modelstore, "SETTINGS_FILE", tmp_path / "settings.json")
    m = actions.list_models()
    assert m["auto_portuguese"] is None and m["pt_punctuation"] is False       # defaults
    assert actions.set_auto_portuguese("pt-PT") == {"auto_portuguese": "pt-PT"}
    assert actions.set_pt_punctuation(True) == {"pt_punctuation": True}
    m = actions.list_models()
    assert m["auto_portuguese"] == "pt-PT" and m["pt_punctuation"] is True
    with pytest.raises(actions.ActionError, match='variant is "pt-PT" or "pt-BR"'):
        actions.set_auto_portuguese("pt")
    assert actions.list_models()["auto_portuguese"] == "pt-PT"                # a refused value changes nothing

    assert cli.main(["--json", "set-auto-portuguese", "--variant", "pt-BR"]) == 0
    assert json.loads(capsys.readouterr().out) == {"auto_portuguese": "pt-BR"}
    assert cli.main(["set-auto-portuguese"]) == 0 and actions.list_models()["auto_portuguese"] is None
    assert cli.main(["set-pt-punctuation", "--on"]) == 0 and actions.list_models()["pt_punctuation"] is True
    assert cli.main(["set-pt-punctuation"]) == 0 and actions.list_models()["pt_punctuation"] is False


def test_the_portugal_model_is_read_and_set(api, monkeypatch, tmp_path, capsys):
    import asyncio
    import mcp_server
    from app import modelstore
    monkeypatch.setattr(modelstore, "SETTINGS_FILE", tmp_path / "settings.json")
    assert actions.list_models()["pt_model"] == "large-v3"                    # the default
    assert actions.set_pt_model("camoes") == {"pt_model": "camoes"}
    assert actions.list_models()["pt_model"] == "camoes" and modelstore.portugal_model() == "camoes"
    with pytest.raises(actions.ActionError, match='model is "large-v3" or "camoes"'):
        actions.set_pt_model("medium")
    assert actions.list_models()["pt_model"] == "camoes"                      # a refused value changes nothing
    assert cli.main(["--json", "set-pt-model", "--model", "large-v3"]) == 0
    assert json.loads(capsys.readouterr().out) == {"pt_model": "large-v3"}
    assert cli.main(["set-pt-model", "--model", "camoes"]) == 0 and actions.list_models()["pt_model"] == "camoes"
    assert cli.main(["set-pt-model"]) == 0 and actions.list_models()["pt_model"] == "large-v3"   # no --model: the default
    out = asyncio.run(mcp_server.server.call_tool("set_pt_model", {"model": "camoes"}))
    assert "camoes" in str(out) and actions.list_models()["pt_model"] == "camoes"
    tools = {t.name: t.description for t in asyncio.run(mcp_server.server.list_tools())}
    assert "Portugal model" in tools["set_pt_model"] and "set_pt_model" in tools["set_pt_punctuation"]
    # what a pt-PT run needs on disk follows it: large-v3 alone by default, CAMÕES and (with
    # punctuation on) large-v3 when CAMÕES is chosen
    actions.set_pt_punctuation(True)
    assert api.get("/api/models").json()["variants"]["pt-PT"] == ["align:pt", "whisper:camoes", "whisper:large-v3"]
    actions.set_pt_model("large-v3")
    assert api.get("/api/models").json()["variants"]["pt-PT"] == ["align:pt", "whisper:large-v3"]
    assert actions.list_models()["pt_punctuation"] is True                    # kept, though it does nothing now


def test_model_downloads_are_cancelled_and_models_removed(api, monkeypatch, tmp_path):
    from app import modelstore
    monkeypatch.setattr(modelstore, "SETTINGS_FILE", tmp_path / "settings.json")   # speech model in use: large-v3
    monkeypatch.setattr(modelstore, "is_installed", lambda e: e.id == "whisper:large-v3")
    monkeypatch.setattr(modelstore, "has_partial", lambda e: e.id == "align:nl")
    monkeypatch.setattr(modelstore, "disk_free", lambda: 5_000_000_000)
    removed = []
    monkeypatch.setattr(modelstore, "remove", removed.append)                      # nothing leaves the disk here
    d = modelstore.Download("align:nl", status="downloading")
    monkeypatch.setitem(modelstore.downloads.downloads, "align:nl", d)

    m = actions.list_models(kind="all")
    assert m["disk_free_mb"] == 5000 and m["downloaded"].startswith("1 of ")
    assert [x["id"] for x in m["models"] if x["partial"]] == ["align:nl"]
    assert not any(x["partial"] for x in actions.list_models(installed_only=True)["models"])

    with pytest.raises(actions.ActionError, match="409: cancel the download first"):
        actions.remove_model("align:nl")
    assert actions.cancel_download("align:nl") == {"canceling": True} and d._cancel.is_set()
    d.status = "canceled"                                         # what the download thread does next
    assert actions.cancel_download("align:nl") == {"canceling": False}             # nothing running any more
    assert actions.remove_model("align:nl") == {"removed": True} and [e.id for e in removed] == ["align:nl"]
    with pytest.raises(actions.ActionError, match="409: that's the speech model in use"):
        actions.remove_model("whisper:large-v3")
    # an id outside the catalog names nothing to delete, whatever it looks like
    for bad in ("whisper:nope", "whisper:..", "align:zz", "nope"):
        for fn in (actions.cancel_download, actions.remove_model):
            with pytest.raises(actions.ActionError, match="404: unknown model"):
                fn(bad)
    assert len(removed) == 1
    assert cli.main(["remove-model", "align:nl"]) == 0 and len(removed) == 2
    assert cli.main(["cancel-download", "align:nl"]) == 0


def test_benchmark_runs_and_reports(api, monkeypatch, capsys):
    from app import modelstore
    row = {"test": "English", "model": "small", "load_s": 1.2, "transcribe_s": 0.5, "audio_s": 11.0,
           "speed_x": 22.0, "gpu_mb": 1062, "wer": 0.0, "heard": "Let's move the quarterly review"}
    english = {"test": "English", "source": "voice", "said": routes.api.benchmark.SENTENCE, "language": "en"}

    def run(progress, results, recording=None, info=None):          # no GPU, no voice
        info["tests"] = [english]
        results.append(row)
        return results
    monkeypatch.setattr(routes.api.benchmark, "run", run)
    monkeypatch.setattr(modelstore, "is_installed", lambda e: False)
    with pytest.raises(actions.ActionError, match="409: download a speech model first"):
        actions.run_benchmark()
    monkeypatch.setattr(modelstore, "is_installed", lambda e: True)

    done = actions.run_benchmark(wait=True)
    assert done["status"] == "done" and done["results"] == [row] and "quarterly review" in done["expected"]["English"]
    job_id = actions.run_benchmark()["job_id"]                    # not waiting: follow it, then read it
    deadline = time.time() + 5
    while actions.get_progress(job_id)["status"] != "done" and time.time() < deadline:
        pass
    assert actions.get_benchmark(job_id)["results"] == [row]
    with pytest.raises(actions.ActionError, match="404: unknown job"):
        actions.get_benchmark("nope")
    assert cli.main(["--json", "run-benchmark", "--wait"]) == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["gpu_mb"] == 1062


def test_get_benchmark_lists_fewest_word_errors_first_then_fastest(api, monkeypatch, capsys):
    """Within each test (kept in the order they ran), the fewest word errors come first and, among
    equal ones, the fastest; the page, get-benchmark and get_benchmark show the same order."""
    from app import modelstore
    def row(test, model, wer, speed):
        return {"test": test, "model": model, "load_s": 1.0, "transcribe_s": 0.5, "audio_s": 11.0,
                "speed_x": speed, "wer": wer, "heard": ""}
    timed = [row("English", "tiny", 0.2, 90.0), row("English", "small", 0.0, 20.0),
             row("European Portuguese", "camoes", 0.1, 10.0), row("English", "medium", 0.0, 30.0),
             row("European Portuguese", "large-v3", 0.05, 5.0), row("English", "base", 0.2, 60.0)]
    monkeypatch.setattr(routes.api.benchmark, "run", lambda progress, results, **kw: results.extend(timed))
    monkeypatch.setattr(modelstore, "is_installed", lambda e: True)
    order = [("English", "medium"), ("English", "small"), ("English", "tiny"), ("English", "base"),
             ("European Portuguese", "large-v3"), ("European Portuguese", "camoes")]
    job_id = actions.run_benchmark()["job_id"]
    _until(lambda: actions.get_progress(job_id)["status"] == "done")
    assert [(r["test"], r["model"]) for r in actions.get_benchmark(job_id)["results"]] == order
    assert cli.main(["--json", "get-benchmark", job_id]) == 0
    assert [(r["test"], r["model"]) for r in json.loads(capsys.readouterr().out)["results"]] == order
    assert [r["model"] for r in timed] == ["tiny", "small", "camoes", "medium", "large-v3", "base"]


def test_get_benchmark_refuses_the_id_of_a_transcription(api, two_stream_file):
    """A transcription job's id isn't read as a Benchmark run (its transcript as the "results")."""
    job = actions.transcribe([str(two_stream_file)], wait=True)["job_id"]
    with pytest.raises(actions.ActionError, match=f"404: {job} isn't a Benchmark run"):
        actions.get_benchmark(job)


def test_a_benchmark_canceled_or_failed_part_way_keeps_what_it_timed(api, monkeypatch, capsys):
    """The real benchmark.run with a fake model: the first model is timed, then the run is canceled
    (or the next model fails). get_benchmark has that first model and the run's status; --wait
    is an error that points at get_benchmark."""
    import numpy as np
    from app import benchmark, modelstore
    # Whisper's models only: a speech model beside Whisper would start its real engine
    monkeypatch.setattr(modelstore, "is_installed", lambda e: e.kind == "whisper")
    monkeypatch.setattr(benchmark, "_tests", lambda tmp, names: [
        benchmark._test("English", "voice", benchmark.SENTENCE, np.zeros(16000, dtype=np.float32), "en", names)])
    monkeypatch.setattr(benchmark, "unload_models", lambda: None)
    first = list(modelstore.WHISPER_MODELS)[0]
    reached, go, fail = threading.Event(), threading.Event(), []

    class Model:
        def __init__(self, name):
            self.name = name

        def __call__(self, chunks, *a, **k):
            return iter(())

        def transcribe(self, audio, batch_size, language):
            if self.name != first and fail:
                raise RuntimeError("model.bin is damaged")       # out of memory would skip it instead
            reached.set()
            go.wait(5)
            return {"segments": [{"text": " " + benchmark.SENTENCE}]}

    monkeypatch.setattr(benchmark, "_load_model", lambda name, *a: Model(name))
    monkeypatch.setattr(benchmark, "warm_up", lambda names, test: None)   # the first transcription is the first model's

    def first_model_then(stop):
        reached.clear(), go.clear()
        job_id = actions.run_benchmark()["job_id"]
        assert reached.wait(5)
        stop(job_id)
        go.set()
        _until(lambda: actions.get_progress(job_id)["status"] in ("canceled", "error"))
        return job_id, actions.get_benchmark(job_id)

    job_id, out = first_model_then(actions.cancel)
    assert out["status"] == "canceled" and [r["model"] for r in out["results"]] == [first]
    assert out["results"][0]["wer"] == 0.0
    assert [(r["id"], r["status"], r["models"]) for r in actions.list_benchmarks()["runs"]] == [(job_id, "canceled", 1)]

    fail.append(True)                                  # the second model fails: the first is kept too
    job_id, out = first_model_then(lambda job_id: None)
    assert out["status"] == "error" and [r["model"] for r in out["results"]] == [first]

    fail.clear()                                       # --wait on a run canceled meanwhile (from the app, say)
    reached.clear(), go.clear()

    def cancel_it():
        reached.wait(5)
        next(j for j in api.app.state.jobs._jobs.values() if j.status.value == "running").cancel()
        go.set()

    threading.Thread(target=cancel_it, daemon=True).start()
    assert cli.main(["run-benchmark", "--wait"]) == 1
    err = capsys.readouterr().err
    assert "job canceled" in err and "the models timed before that: get_benchmark " in err


def test_mcp_tools_match_the_actions_and_their_marks():
    import asyncio
    import mcp_server
    tools = {t.name: t.annotations for t in asyncio.run(mcp_server.server.list_tools())}
    assert set(tools) == {fn.__name__ for fn in actions.ACTIONS}
    assert {n for n, a in tools.items() if a.destructive_hint} == {"remove_model", "remove_benchmark", "clear_cache", "shutdown"}
    assert tools["get_benchmark"].read_only_hint and not tools["run_benchmark"].read_only_hint
    assert tools["list_benchmarks"].read_only_hint and tools["get_benchmark_recording"].read_only_hint
    assert not tools["set_benchmark_recording"].read_only_hint and not tools["clear_benchmark_recording"].read_only_hint
    assert not tools["cancel_download"].read_only_hint and not tools["set_auto_portuguese"].read_only_hint


def test_save_result_needs_a_finished_job(api):
    assert api.put("/api/result/unknown", json={"segments": []}).status_code == 404


def test_a_waiting_job_says_so_and_takes_an_answer(api, two_stream_file, monkeypatch, tmp_path):
    """A run that stops to ask doesn't hang a waiting CLI / MCP call: it returns the question and
    how to answer; `answer` lets it carry on."""
    from app.transcribe import ASK_CHOICES, _asker

    def asking_stub(_wav, **_kw):
        _asker.fn({"language": "nn", "text": "big download?", "choices": ASK_CHOICES})
        return _stub_transcribe(_wav)

    monkeypatch.setattr(routes.api, "transcribe_track", asking_stub)
    monkeypatch.setattr(routes.api, "unload_models", lambda: None)
    job = actions.transcribe([str(two_stream_file)], tracks=[1], wait=True)
    assert job["status"] == "waiting for your answer" and job["question"]["text"] == "big download?"
    assert set(job["question"]["choices"]) == {"download", "skip", "language"} and "answer" in job["next"]
    p = actions.get_progress(job["job_id"])
    assert p["status"] == "running" and p["question"] and p["message"].startswith("waiting for your answer")

    with pytest.raises(actions.ActionError, match="unknown language code"):
        actions.answer(job["job_id"], "language", "xx")
    assert actions.answer(job["job_id"], "skip") == {"answered": True}
    deadline = time.time() + 5
    while actions.get_progress(job["job_id"])["status"] != "done" and time.time() < deadline:
        pass
    assert "question" not in actions.get_progress(job["job_id"])

    # a batch: the same, through the same action
    b = actions.run_batch([str(two_stream_file)], out=str(tmp_path / "out"), formats=["txt"], wait=True)
    assert b["status"] == "running" and b["question"]["item"] == two_stream_file.name
    batch_id = next(iter(api.app.state.batches._batches))
    assert actions.answer(batch_id, "download") == {"answered": True}
    deadline = time.time() + 5
    while actions.get_batch(batch_id)["status"] != "done" and time.time() < deadline:
        pass
    assert actions.get_batch(batch_id)["done"] == 1
    assert "answer" in {a.__name__ for a in actions.ACTIONS}


def test_a_job_pauses_resumes_and_cancels(api, two_stream_file, monkeypatch):
    gate = _held(monkeypatch)
    job_id = actions.transcribe([str(two_stream_file)], tracks=[1])["job_id"]
    assert actions.pause(job_id) == {"pausing": True}
    assert actions.get_progress(job_id)["paused"]                    # "pausing: ..." then "GPU released"
    assert actions.resume(job_id) == {"resuming": True}
    assert "paused" not in actions.get_progress(job_id)
    assert actions.cancel(job_id) == {"canceling": True}
    gate.set()
    _until(lambda: actions.get_progress(job_id)["status"] == "canceled")
    for act in (actions.pause, actions.resume, actions.cancel):
        with pytest.raises(actions.ActionError, match="404"):
            act("nope")


def test_transcribe_wait_fails_when_its_job_is_canceled(api, two_stream_file, monkeypatch, capsys):
    gate, rc = _held(monkeypatch), []
    run = threading.Thread(target=lambda: rc.append(
        cli.main(["transcribe", str(two_stream_file), "--tracks", "1", "--wait"])))
    run.start()
    jobs = api.app.state.jobs._jobs
    _until(lambda: jobs)
    assert actions.cancel(next(iter(jobs))) == {"canceling": True}
    gate.set()
    run.join(10)
    assert rc == [1] and "error: job canceled" in capsys.readouterr().err


def test_a_batch_is_controlled_by_project_and_file_number(api, two_stream_file, monkeypatch, tmp_path):
    gate, f = _held(monkeypatch), str(two_stream_file)
    done = lambda bid, status="done": _until(lambda: actions.get_batch(bid)["status"] == status)
    rows = lambda bid: [(i["project"], i.get("file"), i["status"]) for i in actions.get_batch(bid)["items"]]

    # one project, a transcript per file: cancel file 2 while file 1 runs, pause and resume the batch
    bid = actions.run_batch([f, f], out=str(tmp_path / "a"), formats=["txt"])["batch_id"]
    assert actions.get_batch(bid)["batch_id"] == bid
    assert actions.cancel(bid, file=2) == {"canceling": True}
    assert actions.pause(bid) == {"pausing": True} and actions.get_batch(bid)["paused"]
    assert actions.resume(bid) == {"resuming": True} and "paused" not in actions.get_batch(bid)
    gate.set()
    done(bid)
    assert rows(bid) == [(1, 1, "done"), (1, 2, "canceled")]

    # that file again, then the whole (finished) project; with nothing failed, a plain retry is refused
    assert actions.retry_batch(bid, file=2)["batch_id"] == bid
    done(bid)
    assert rows(bid) == [(1, 1, "done"), (1, 2, "done")]
    with pytest.raises(actions.ActionError, match="nothing failed or canceled"):
        actions.retry_batch(bid)
    with pytest.raises(actions.ActionError, match="file goes with one project"):
        actions.retry_batch(bid, projects=[1, 2], file=1)
    with pytest.raises(actions.ActionError, match="404"):
        actions.cancel(bid, project=9)
    actions.retry_batch(bid, projects=[1])
    done(bid)

    # one merged project: cancel it alone (its only project canceled, so the batch ends "canceled"),
    # retry what was canceled
    gate.clear()
    bid = actions.run_batch([f], out=str(tmp_path / "b"), formats=["txt"], per_file=False)["batch_id"]
    assert actions.cancel(bid, project=1) == {"canceling": True}
    gate.set()
    done(bid, "canceled")
    assert rows(bid) == [(1, None, "canceled")]
    actions.retry_batch(bid)
    done(bid)
    assert rows(bid) == [(1, None, "done")]

    # the whole batch
    gate.clear()
    bid = actions.run_batch([f], out=str(tmp_path / "c"), formats=["txt"])["batch_id"]
    assert actions.cancel(bid) == {"canceling": True}
    gate.set()
    done(bid, "canceled")

    parser = cli.build_parser()
    a = parser.parse_args(["cancel", "x", "--project", "2", "--file", "3"])
    assert (a.run_id, a.project, a.file) == ("x", 2, 3)
    a = parser.parse_args(["retry-batch", "x", "--projects", "1,2"])
    assert (a.batch_id, a.projects, a.file) == ("x", [1, 2], None)
    assert parser.parse_args(["pause", "x"]).run_id == parser.parse_args(["resume", "x"]).run_id == "x"


def test_batch_projects_keep_their_own_settings_and_open_by_number(api, two_stream_file, tmp_path):
    f = str(two_stream_file)
    b = actions.run_batch(
        [f], out=str(tmp_path), formats=["txt"], name="One", names=["Host", "Guest"], tracks=[1],
        txt_timestamps=False, wait=True,
        projects=[{"name": "Two", "paths": [f, f], "per_file": False, "names": ["Ana", "Bo"], "tracks": None,
                   "formats": ["srt"], "show_speakers": False},
                  {"paths": [f]}])
    bid = b["batch_id"]
    assert b["status"] == "done" and b["files"] == b["done"] == 4    # source files: "Two" joins two into one item
    assert [(i["project"], i.get("file"), i["name"]) for i in b["items"]] == [
        (1, 1, two_stream_file.name), (2, None, "Two"), (3, 1, two_stream_file.name)]
    written = lambda folder, ext: next((tmp_path / folder).glob(f"*.{ext}")).read_text("utf-8")
    assert written("One", "txt") == "Host: hello"                   # the batch's own settings
    assert "hello" in written("Two", "srt") and "Ana" not in written("Two", "srt")   # its own
    assert written("Project 3", "txt") == "Host: hello"             # nothing of its own: the batch's

    # read, edit and export a batch result by its numbers
    assert actions.get_transcript(bid, file=1)["speakers"] == ["Host"]
    assert actions.get_transcript(bid, project=2)["speakers"] == ["Ana", "Bo"]
    with pytest.raises(actions.ActionError, match="one transcript per file"):
        actions.get_transcript(bid, project=1)
    with pytest.raises(actions.ActionError, match="404"):
        actions.get_transcript(bid, project=2, file=1)
    actions.edit_lines(bid, project=2, rename_from="Ana", rename_to="Anna")
    actions.edit_lines(bid, file=1, line=0, text="fixed")
    assert actions.get_transcript(bid, project=2)["speakers"] == ["Anna", "Bo"]
    out = actions.export(bid, out=str(tmp_path / "x"), formats=["txt"], project=3, file=1)
    assert Path(out["files"][0]).read_text("utf-8").endswith("Host: hello")
    out = actions.export(bid, out=str(tmp_path / "x"), formats=["txt"], file=1, txt_timestamps=False, filename="cut")
    assert Path(out["files"][0]).read_text("utf-8") == "Host: fixed"
    assert api.put("/api/batch/nope/project/0/result", json={"segments": []}).status_code == 404

    # only `projects`, and what is refused
    b = actions.run_batch([], out=str(tmp_path / "only"), formats=["txt"], projects=[{"paths": [f]}], wait=True)
    assert b["status"] == "done" and list((tmp_path / "only" / "Project 1").glob("*.txt"))
    for bad in ([{"paths": [f], "nmae": "x"}], [{"name": "no files"}], ["a.mov"]):
        with pytest.raises(actions.ActionError, match='project 2: give an object with "paths"'):
            actions.run_batch([f], projects=bad)
    with pytest.raises(actions.ActionError, match="nothing to run"):
        actions.run_batch([])


def test_cli_takes_projects_as_json_and_numbers_for_batch_results(tmp_path):
    parser = cli.build_parser()
    a = parser.parse_args(["run-batch", "D:\\rec", "--out", "D:\\subs", "--formats", "srt,txt", "--wait"])
    assert a.paths == ["D:\\rec"] and a.formats == ["srt", "txt"] and a.wait and a.projects is None
    a = parser.parse_args(["run-batch", "--projects", '[{"paths": ["a.mov"], "names": ["Host"]}]',
                           "--names", "A,B", "--tracks", "2", "--max-chars", "30", "--no-show-speakers"])
    assert a.paths == [] and a.projects == [{"paths": ["a.mov"], "names": ["Host"]}]
    assert (a.names, a.tracks, a.max_chars, a.show_speakers) == (["A", "B"], [2], 30, False)
    saved = tmp_path / "batch.json"
    saved.write_text('[{"name": "Ep 1", "paths": ["a.mov"]}]', "utf-8-sig")       # a file, with or without a BOM
    assert parser.parse_args(["run-batch", "--projects", str(saved)]).projects == [{"name": "Ep 1", "paths": ["a.mov"]}]
    a = parser.parse_args(["transcript", "x", "--project", "2", "--file", "3"])
    assert (a.source, a.project, a.file) == ("x", 2, 3)
    assert parser.parse_args(["export", "x", "--file", "3"]).file == 3
    assert parser.parse_args(["edit-lines", "x", "--project", "2", "--line", "0", "--delete"]).project == 2


def test_merge_options_reach_a_job_and_each_batch_project(api, two_stream_file, tmp_path, monkeypatch):
    """Both tracks say "hello" at the same moment, which the merge flags as bleed unless told otherwise."""
    f = str(two_stream_file)
    flags = lambda t: [ln["flags"] for ln in t["lines"]]
    run = lambda **kw: flags(actions.get_transcript(actions.transcribe([f], wait=True, **kw)["job_id"]))
    assert all("bleed_suspected" in fl for fl in run())
    assert run(detect_conflicts=False) == [[], []]
    assert run(bleed_window_seconds=-1.0) == run(bleed_similarity=1.1) == [[], ["backchannel"]]   # no bleed: a backchannel
    assert run(bleed_similarity=1.1, backchannel_render="skip") == [[]]                           # ... left out
    assert run(bleed_similarity=1.1, backchannel_max_words=1) == [[], []]                         # too long for one
    assert run(bleed_similarity=1.1, backchannel_max_words=1, overlap_min_seconds=0.5) == [["overlap"], ["overlap"]]

    sent = []
    with monkeypatch.context() as m:           # its own scope: undoing the fixture's patches would reach a real server
        m.setattr(routes.api, "run_merge_pipeline",
                  lambda *a, options, **k: sent.append(options) or routes.api.MergedOutput(segments=[]))
        actions.transcribe([f], wait=True, backchannel_render="skip", backchannel_max_words=2,
                           overlap_min_seconds=3.5, bleed_prefer_ratio=4.0)
    o = sent[0]
    assert (o.backchannel_render.value, o.backchannel_max_words, o.overlap_min_seconds, o.bleed_prefer_ratio,
            o.detect_conflicts, o.bleed_window_seconds, o.bleed_similarity) == ("skip", 2, 3.5, 4.0, True, 2.0, 0.7)
    with pytest.raises(actions.ActionError, match="backchannel_render is one of"):
        actions.transcribe([f], backchannel_render="loud")

    b = actions.run_batch([f], out=str(tmp_path), formats=["json"], per_file=False, detect_conflicts=False,
                          projects=[{"paths": [f], "per_file": False, "detect_conflicts": True}], wait=True)
    assert flags(actions.get_transcript(b["batch_id"], project=1)) == [[], []]
    assert all("bleed_suspected" in fl for fl in flags(actions.get_transcript(b["batch_id"], project=2)))

    a = cli.build_parser().parse_args(["transcribe", "a.mov", "--no-detect-conflicts", "--backchannel-render", "skip",
                                       "--backchannel-max-words", "2", "--overlap-min-seconds", "3",
                                       "--bleed-window-seconds", "0.5", "--bleed-similarity", "0.9",
                                       "--bleed-prefer-ratio", "3"])
    assert (a.detect_conflicts, a.backchannel_render, a.backchannel_max_words, a.overlap_min_seconds,
            a.bleed_window_seconds, a.bleed_similarity, a.bleed_prefer_ratio) == (False, "skip", 2, 3.0, 0.5, 0.9, 3.0)
    assert cli.build_parser().parse_args(["run-batch", "d", "--backchannel-render", "separate"]).backchannel_render == "separate"


def test_the_bleed_window_defaults_to_two_seconds_everywhere():
    import inspect
    from app.merge import MergeOptions
    assert MergeOptions().bleed_window_seconds == routes.api.MergeOptionsIn().bleed_window_seconds == 2.0
    for fn in (actions.transcribe, actions.run_batch):
        assert inspect.signature(fn).parameters["bleed_window_seconds"].default == 2.0
    for cmd in (["transcribe", "a.mov"], ["run-batch", "d"]):
        assert cli.build_parser().parse_args(cmd).bleed_window_seconds == 2.0


def test_the_bleed_loudness_ratio_defaults_to_one_and_a_half_everywhere():
    import inspect
    from app.merge import MergeOptions
    assert MergeOptions().bleed_prefer_ratio == routes.api.MergeOptionsIn().bleed_prefer_ratio == 1.5
    for fn in (actions.transcribe, actions.run_batch):
        assert inspect.signature(fn).parameters["bleed_prefer_ratio"].default == 1.5
    for cmd in (["transcribe", "a.mov"], ["run-batch", "d"]):
        assert cli.build_parser().parse_args(cmd).bleed_prefer_ratio == 1.5


def test_a_batch_carries_every_export_option(api, two_stream_file, tmp_path, monkeypatch):
    """The two newest export options too: for the batch, and for one project."""
    f, sent, real = str(two_stream_file), [], actions._api
    monkeypatch.setattr(actions, "_api", lambda method, path, body=None, **kw: (
        sent.append(body) if path == "/api/batch" else None, real(method, path, body, **kw))[1])
    b = actions.run_batch([f], out=str(tmp_path), formats=["srt"], min_duration=2.0, edited_timing="whole",
                          projects=[{"paths": [f], "edited_timing": "even"}], wait=True)
    assert b["status"] == "done"
    one, two = (p["export"] for p in sent[0]["projects"])
    assert (one["min_duration"], one["edited_timing"]) == (2.0, "whole")
    assert (two["min_duration"], two["edited_timing"]) == (2.0, "even")
    assert set(one) == set(routes.api.ExportOptionsIn.model_fields)             # nothing the route has is left out
    assert set(sent[0]["projects"][0]["options"]) == set(routes.api.MergeOptionsIn.model_fields)
    with pytest.raises(actions.ActionError, match="edited_timing is one of"):
        actions.run_batch([f], projects=[{"paths": [f], "edited_timing": "nope"}])
    a = cli.build_parser().parse_args(["run-batch", "d", "--min-duration", "2", "--edited-timing", "whole"])
    assert (a.min_duration, a.edited_timing) == (2.0, "whole")


def test_word_timing_option_reaches_a_job_and_each_batch_project(api, two_stream_file, tmp_path, monkeypatch):
    """#39: on unless asked otherwise; off is passed down and the result says so."""
    f, seen = str(two_stream_file), []

    def stub(_wav, word_timing=True, **_kw):
        seen.append(word_timing)
        return {**_stub_transcribe(_wav), "language": "en", **({} if word_timing else {"word_timing": False})}

    with monkeypatch.context() as m:           # its own scope: undoing the fixture's patches would reach a real server
        m.setattr(routes.api, "transcribe_track", stub)
        done = actions.transcribe([f], wait=True)
        assert seen == [True, True] and "language" not in done          # default: as before
        seen.clear()
        done = actions.transcribe([f], wait=True, word_timing=False)
        assert seen == [False, False] and done["language"] == "English (no word timing)"
        assert actions.get_progress(done["job_id"])["message"].endswith("English (no word timing)")
        full = actions.get_transcript(done["job_id"], full=True)
        assert [t["word_timing"] for t in full["languages"]] == [False, False]

        seen.clear()                           # a batch: the call's setting, and a project's own over it
        b = actions.run_batch([f], out=str(tmp_path), formats=["json"], per_file=False, word_timing=False,
                              projects=[{"paths": [f], "per_file": False, "word_timing": True},
                                        {"paths": [f], "per_file": False}], wait=True)
        assert seen == [False, False, True, True, False, False]
        assert [i["message"].endswith("(no word timing)") for i in b["items"]] == [True, False, True]
        seen.clear()
        actions.run_batch([f], out=str(tmp_path), formats=["json"], wait=True)
        assert seen == [True, True]

    parser = cli.build_parser()
    assert parser.parse_args(["transcribe", "a.mov"]).word_timing is True
    assert parser.parse_args(["transcribe", "a.mov", "--no-word-timing"]).word_timing is False
    assert parser.parse_args(["run-batch", "d"]).word_timing is True
    assert parser.parse_args(["run-batch", "d", "--no-word-timing"]).word_timing is False


def _mcp(name: str, args: dict):
    """A tool called the way an MCP client calls it; a refusal comes back as ToolError."""
    import asyncio
    import mcp_server
    return asyncio.run(mcp_server.server.call_tool(name, args))


def test_a_batch_id_alone_says_what_to_add(api, two_stream_file, tmp_path, capsys):
    from mcp.server.mcpserver.exceptions import ToolError
    f = str(two_stream_file)
    b = actions.run_batch([f, f], out=str(tmp_path), formats=["txt"], name="Talks", wait=True,
                          projects=[{"paths": [f], "name": "Joined", "per_file": False}])
    hint = (f'is a batch id: add project, and file for a project with one transcript per file '
            f'(numbers as get_batch shows them). Its projects: project 1 "Talks" (files: 1 two_stream.mkv, '
            f'2 two_stream.mkv); project 2 "Joined"')
    for act in (lambda: actions.get_transcript(b["batch_id"]), lambda: actions.export(b["batch_id"], out=str(tmp_path)),
                lambda: actions.edit_lines(b["batch_id"], line=0, delete=True)):
        with pytest.raises(actions.ActionError) as e:
            act()
        assert hint in str(e.value)
    with pytest.raises(ToolError, match="is a batch id"):
        _mcp("get_transcript", {"source": b["batch_id"]})
    assert cli.main(["get-transcript", b["batch_id"]]) == 1 and hint in capsys.readouterr().err
    with pytest.raises(actions.ActionError, match="404: unknown job"):   # neither a job nor a batch
        actions.get_transcript("nope")
    assert actions.get_transcript(b["batch_id"], project=2)["lines"]


def test_a_wrong_backchannel_render_names_the_valid_ones(api, two_stream_file, capsys):
    from mcp.server.mcpserver.exceptions import ToolError
    f, msg = str(two_stream_file), "backchannel_render is one of parenthetical, separate, skip"
    with pytest.raises(actions.ActionError, match=msg):
        actions.transcribe([f], backchannel_render="inline")
    with pytest.raises(actions.ActionError, match=msg):
        actions.run_batch([f], backchannel_render="inline")
    with pytest.raises(actions.ActionError, match=msg):
        actions.run_batch([f], projects=[{"paths": [f], "backchannel_render": "inline"}])
    for tool, args in (("transcribe", {"paths": [f], "backchannel_render": "inline"}),
                       ("run_batch", {"paths": [f], "backchannel_render": "inline"})):
        with pytest.raises(ToolError, match=msg):
            _mcp(tool, args)
    assert cli.main(["transcribe", f, "--backchannel-render", "inline"]) == 1 and msg in capsys.readouterr().err
    assert not api.app.state.batches._batches and not api.app.state.jobs._jobs   # nothing was started


def test_retry_refuses_a_project_still_running_or_queued(api, two_stream_file, monkeypatch, tmp_path):
    from mcp.server.mcpserver.exceptions import ToolError
    gate, f = _held(monkeypatch), str(two_stream_file)
    bid = actions.run_batch([f], out=str(tmp_path), formats=["txt"], per_file=False, name="First",
                            projects=[{"paths": [f], "per_file": False, "name": "Second"}])["batch_id"]
    _until(lambda: actions.get_batch(bid)["items"][0]["status"] == "running")
    with pytest.raises(actions.ActionError, match='409: project 1 "First" is still running: wait for it'):
        actions.retry_batch(bid, projects=[1])
    with pytest.raises(ToolError, match='project 2 "Second" is still queued'):
        _mcp("retry_batch", {"batch_id": bid, "projects": [2]})
    r = api.post(f"/api/batch/{bid}/retry", json={"projects": [0, 1]})       # the app's route: the same
    assert r.status_code == 409 and "still running" in r.json()["detail"]
    gate.set()
    _until(lambda: actions.get_batch(bid)["status"] == "done")
    assert actions.retry_batch(bid, projects=[1, 2])["batch_id"] == bid       # finished: runs again
    _until(lambda: actions.get_batch(bid)["status"] == "done")


def test_a_canceled_batch_leaves_no_file_queued(api, two_stream_file, monkeypatch, tmp_path):
    """The files of a project that never started end canceled too, not queued."""
    turns, f = threading.Semaphore(0), str(two_stream_file)

    def stub(_wav, **_kw):                     # each transcription waits for its own turn
        turns.acquire(timeout=5)
        return _stub_transcribe(_wav)

    with monkeypatch.context() as m:
        m.setattr(routes.api, "transcribe_track", stub)
        m.setattr(routes.api, "unload_models", lambda: None)
        rows = lambda bid: [(i["project"], i["status"]) for i in actions.get_batch(bid)["items"]]

        bid = actions.run_batch([f], out=str(tmp_path / "a"), formats=["txt"], tracks=[1],
                                projects=[{"paths": [f, f]}])["batch_id"]   # project 2: a transcript per file
        _until(lambda: rows(bid)[0][1] == "running")
        actions.cancel(bid)
        turns.release()
        _until(lambda: actions.get_batch(bid)["status"] == "canceled")
        assert rows(bid) == [(1, "canceled"), (2, "canceled"), (2, "canceled")]


def test_a_run_canceled_part_way_says_how_far_it_got(api, two_stream_file, monkeypatch, tmp_path):
    """get_progress and get_batch (so the CLI and MCP) carry the canceled message: how many tracks
    were transcribed, and kept for a retry. A job canceled before any track finished stays "canceled"."""
    from app import transcribe
    gate, calls, hold = threading.Event(), [], [2]

    def stub(_wav, **_kw):                         # call `hold` waits for the test, then a chunk
        calls.append(_wav)                         # report (the job's checkpoint) comes in
        if len(calls) == hold[0]:
            gate.wait(5)
            if transcribe._chunk.fn:
                transcribe._chunk.fn(0.5)
        return _stub_transcribe(_wav)

    monkeypatch.setattr(routes.api, "transcribe_track", stub)
    monkeypatch.setattr(routes.api, "unload_models", lambda: None)
    kept = "canceled · {} of 2 tracks transcribed, kept for a retry"

    # a job, canceled during its second track: that track stops at the next chunk
    job_id = actions.transcribe([str(two_stream_file)], tracks=[1, 2])["job_id"]
    _until(lambda: len(calls) == 2)
    actions.cancel(job_id)
    gate.set()
    _until(lambda: actions.get_progress(job_id)["status"] == "canceled")
    assert actions.get_progress(job_id)["message"] == kept.format(1)

    # canceled during its first track: nothing finished
    gate.clear()
    calls.clear()
    hold[0] = 1
    job_id = actions.transcribe([str(two_stream_file)], tracks=[1, 2])["job_id"]
    _until(lambda: len(calls) == 1)
    actions.cancel(job_id)
    gate.set()
    _until(lambda: actions.get_progress(job_id)["status"] == "canceled")
    assert actions.get_progress(job_id)["message"] == "canceled"

    # a batch file, canceled during its last track: that track stops at the next chunk, nothing is written
    gate.clear()
    calls.clear()
    hold[0] = 2
    bid = actions.run_batch([str(two_stream_file)], out=str(tmp_path), formats=["txt"])["batch_id"]
    _until(lambda: len(calls) == 2)
    actions.cancel(bid, file=1)
    gate.set()
    _until(lambda: actions.get_batch(bid)["status"] == "canceled")      # its only file was canceled
    item = actions.get_batch(bid)["items"][0]
    assert (item["status"], item["message"]) == ("canceled", kept.format(1))


def test_a_plain_retry_reruns_the_canceled_or_failed_files_of_finished_projects(api, two_stream_file, monkeypatch,
                                                                                 tmp_path):
    """One transcript per file: file 1 canceled (or failed), file 2 done, so the project and the batch
    finished "done". A plain retry_batch runs file 1 again and leaves file 2 alone."""
    f, calls, gate, fail = str(two_stream_file), [], threading.Event(), []

    def stub(_wav, **_kw):
        calls.append(_wav)
        gate.wait(5)
        if fail and len(calls) == 1:
            raise RuntimeError("boom")
        return _stub_transcribe(_wav)

    monkeypatch.setattr(routes.api, "transcribe_track", stub)
    monkeypatch.setattr(routes.api, "unload_models", lambda: None)
    done = lambda bid: _until(lambda: actions.get_batch(bid)["status"] == "done")
    rows = lambda bid: [(i.get("file"), i["status"]) for i in actions.get_batch(bid)["items"]]

    bid = actions.run_batch([f, f], out=str(tmp_path / "a"), formats=["txt"], tracks=[1])["batch_id"]
    _until(lambda: calls)
    actions.cancel(bid, file=1)                    # while file 1 runs
    gate.set()
    done(bid)
    assert rows(bid) == [(1, "canceled"), (2, "done")] and len(calls) == 2
    actions.retry_batch(bid)                       # no projects, no file
    done(bid)
    assert rows(bid) == [(1, "done"), (2, "done")] and len(calls) == 3     # only file 1 ran again
    with pytest.raises(actions.ActionError, match="400: nothing failed or canceled to retry"):
        actions.retry_batch(bid)

    calls.clear()
    fail.append(True)                              # file 1 fails, file 2 is done
    bid = actions.run_batch([f, f], out=str(tmp_path / "b"), formats=["txt"], tracks=[1])["batch_id"]
    done(bid)
    assert rows(bid) == [(1, "error"), (2, "done")]
    fail.clear()
    actions.retry_batch(bid)
    done(bid)
    assert rows(bid) == [(1, "done"), (2, "done")] and len(calls) == 3


def test_a_project_with_a_failed_and_a_canceled_file_counts_its_files(api, two_stream_file, monkeypatch,
                                                                       tmp_path):
    """One transcript per file: file 1 fails, file 2 is canceled, file 3 is done. The project still
    ends "done", but the page's /api/batch says how many of its files ended each way, get_batch (so
    the CLI and MCP) counts them in "failed" and "canceled", and a plain retry runs files 1 and 2
    again, not 3. A project joined into one transcript counts as every file in it."""
    f, calls, gate = str(two_stream_file), [], threading.Event()

    def stub(_wav, **_kw):
        calls.append(_wav)
        if len(calls) == 1:
            raise RuntimeError("boom")
        if len(calls) == 2:
            gate.wait(5)
        return _stub_transcribe(_wav)

    monkeypatch.setattr(routes.api, "transcribe_track", stub)
    monkeypatch.setattr(routes.api, "unload_models", lambda: None)
    done = lambda bid: _until(lambda: actions.get_batch(bid)["status"] == "done")
    counts = lambda bid: {k: v for k, v in actions.get_batch(bid).items() if k in ("files", "done", "failed", "canceled")}
    project = lambda bid: {k: v for k, v in api.get(f"/api/batch/{bid}").json()["projects"][0].items()
                           if k in ("status", "sources", "files_done", "files_failed", "files_canceled")}

    bid = actions.run_batch([f, f, f], out=str(tmp_path / "a"), formats=["txt"], tracks=[1])["batch_id"]
    _until(lambda: len(calls) == 2)
    actions.cancel(bid, file=2)                    # while file 2 runs
    gate.set()
    done(bid)
    assert [(i["file"], i["status"]) for i in actions.get_batch(bid)["items"]] == [
        (1, "error"), (2, "canceled"), (3, "done")]
    assert project(bid) == {"status": "done", "sources": 3, "files_done": 1, "files_failed": 1, "files_canceled": 1}
    assert counts(bid) == {"files": 3, "done": 1, "failed": 1, "canceled": 1}
    actions.retry_batch(bid)
    done(bid)
    assert len(calls) == 5                         # files 1 and 2 ran again, file 3 did not
    assert project(bid) == {"status": "done", "sources": 3, "files_done": 3, "files_failed": 0, "files_canceled": 0}
    assert counts(bid) == {"files": 3, "done": 3, "failed": 0, "canceled": 0}

    calls.clear()                                  # joined: its one failure is both of its files
    bid = actions.run_batch([f, f], out=str(tmp_path / "b"), per_file=False, formats=["txt"], tracks=[1])["batch_id"]
    _until(lambda: actions.get_batch(bid)["status"] == "done")
    assert project(bid) == {"status": "error", "sources": 2, "files_done": 0, "files_failed": 2, "files_canceled": 0}
    assert counts(bid) == {"files": 2, "done": 0, "failed": 2, "canceled": 0}


def _scripted(monkeypatch, plan):
    """Transcription by plan: plan(n) for the n-th call (from 1) is "fail", "hold" (wait for the
    returned gate) or anything else (succeed). Returns (calls, gate)."""
    calls, gate = [], threading.Event()

    def stub(_wav, **_kw):
        calls.append(_wav)
        step = plan(len(calls))
        if step == "fail":
            raise RuntimeError("boom")
        if step == "hold":
            gate.wait(5)
        return _stub_transcribe(_wav)

    monkeypatch.setattr(routes.api, "transcribe_track", stub)
    monkeypatch.setattr(routes.api, "unload_models", lambda: None)
    return calls, gate


def _project(api, bid, n=0):
    keys = ("status", "message", "error", "files_done", "files_failed", "files_canceled")
    return {k: v for k, v in api.get(f"/api/batch/{bid}").json()["projects"][n].items() if k in keys}


def test_a_per_file_project_whose_files_all_failed_reads_error(api, two_stream_file, monkeypatch, tmp_path, capsys):
    """Every file failed: the project is "error" (nothing was written), its error names how many, and
    the batch still ends "done". get_batch (CLI and MCP alike) lists the same items and counts as
    before. A plain retry runs each of the three files once, and the project then ends "done"."""
    f, fail = str(two_stream_file), [True]
    calls, _ = _scripted(monkeypatch, lambda n: "fail" if fail else "ok")
    done = lambda bid: _until(lambda: actions.get_batch(bid)["status"] == "done")

    bid = actions.run_batch([f, f, f], out=str(tmp_path), formats=["txt"], tracks=[1])["batch_id"]
    done(bid)
    assert _project(api, bid) == {"status": "error", "message": "3 failed",
                                  "error": "No file was transcribed: 3 failed",
                                  "files_done": 0, "files_failed": 3, "files_canceled": 0}
    b = actions.get_batch(bid)
    assert {k: v for k, v in b.items() if k != "percent"} == {
        "batch_id": bid, "status": "done", "files": 3, "done": 0, "failed": 3, "canceled": 0,
        "items": [{"project": 1, "file": m, "name": "two_stream.mkv", "status": "error", "percent": 0,
                   "message": "error", "output_dir": None, "error": "boom"} for m in (1, 2, 3)]}
    assert b["percent"] < 100                      # nothing of it was transcribed
    assert json.loads(_mcp("get_batch", {"batch_id": bid}).content[0].text) == b
    capsys.readouterr()
    assert cli.main(["--json", "get-batch", bid]) == 0 and json.loads(capsys.readouterr().out) == b
    assert not list(tmp_path.rglob("*.txt"))      # nothing written
    r = api.post(f"/api/batch/{bid}/project/0/open-folder")
    assert r.status_code == 409                    # so no folder to open
    assert api.get(f"/api/batch/{bid}/project/0/result").status_code >= 400

    fail.clear()
    calls.clear()
    actions.retry_batch(bid)
    done(bid)
    assert len(calls) == 3                         # each file once
    assert _project(api, bid) == {"status": "done", "message": "3 done", "error": None,
                                  "files_done": 3, "files_failed": 0, "files_canceled": 0}
    assert actions.get_batch(bid)["percent"] == 100


def test_failed_and_canceled_files_with_none_done_read_error(api, two_stream_file, monkeypatch, tmp_path):
    """File 1 fails, file 2 is canceled while it runs: none done and one failed, so "error"."""
    f = str(two_stream_file)
    calls, gate = _scripted(monkeypatch, lambda n: {1: "fail", 2: "hold"}.get(n, "ok"))
    done = lambda bid: _until(lambda: actions.get_batch(bid)["status"] == "done")

    bid = actions.run_batch([f, f], out=str(tmp_path), formats=["txt"], tracks=[1])["batch_id"]
    _until(lambda: len(calls) == 2)
    actions.cancel(bid, file=2)
    gate.set()
    done(bid)
    assert _project(api, bid) == {"status": "error", "message": "1 failed · 1 canceled",
                                  "error": "No file was transcribed: 1 failed · 1 canceled",
                                  "files_done": 0, "files_failed": 1, "files_canceled": 1}
    assert [i["status"] for i in actions.get_batch(bid)["items"]] == ["error", "canceled"]
    actions.retry_batch(bid)
    done(bid)
    assert len(calls) == 4                         # both files once more
    assert _project(api, bid)["status"] == "done"


def test_a_per_file_project_whose_files_were_all_canceled_still_reads_canceled(api, two_stream_file, monkeypatch,
                                                                               tmp_path):
    f = str(two_stream_file)
    calls, gate = _scripted(monkeypatch, lambda n: "hold" if n == 1 else "ok")
    bid = actions.run_batch([f, f], out=str(tmp_path), formats=["txt"], tracks=[1])["batch_id"]
    _until(lambda: calls)
    actions.cancel(bid, file=2)                    # still queued
    actions.cancel(bid, file=1)                    # running
    gate.set()
    _until(lambda: actions.get_batch(bid)["status"] == "canceled")
    assert _project(api, bid) == {"status": "canceled", "message": "2 canceled", "error": None,
                                  "files_done": 0, "files_failed": 0, "files_canceled": 2}
    actions.retry_batch(bid)
    _until(lambda: actions.get_batch(bid)["status"] == "done")
    assert len(calls) == 3 and _project(api, bid)["status"] == "done"


def test_a_canceled_batch_keeps_its_all_failed_project_failed(api, two_stream_file, monkeypatch, tmp_path):
    """Project 1's files all fail; the batch is canceled while project 2 runs. The batch reads
    "canceled", project 1 stays "error", and a plain retry runs both projects' files."""
    f = str(two_stream_file)
    calls, gate = _scripted(monkeypatch, lambda n: {1: "fail", 2: "fail", 3: "hold"}.get(n, "ok"))
    bid = actions.run_batch([f, f], out=str(tmp_path), formats=["txt"], tracks=[1],
                            projects=[{"paths": [f]}])["batch_id"]
    _until(lambda: len(calls) == 3)
    actions.cancel(bid)
    gate.set()
    _until(lambda: actions.get_batch(bid)["status"] == "canceled")
    assert _project(api, bid)["status"] == "error"
    assert _project(api, bid, 1)["status"] == "canceled"
    actions.retry_batch(bid)
    _until(lambda: actions.get_batch(bid)["status"] == "done")
    assert len(calls) == 6                         # project 1's two files and project 2's one, once each
    assert [_project(api, bid, n)["status"] for n in (0, 1)] == ["done", "done"]


def test_get_batch_shows_paused_on_the_item_in_progress(api, two_stream_file, monkeypatch, tmp_path):
    gate = _held(monkeypatch)
    bid = actions.run_batch([str(two_stream_file)], out=str(tmp_path), formats=["txt"])["batch_id"]
    actions.pause(bid)                             # lands after the track that is running
    gate.set()
    _until(lambda: actions.get_batch(bid).get("paused") == "GPU released")
    assert actions.get_batch(bid)["items"][0]["message"] == "paused"
    actions.resume(bid)
    _until(lambda: actions.get_batch(bid)["status"] == "done")
    assert actions.get_batch(bid)["items"][0]["message"] != "paused"


def test_an_ended_run_shows_no_pause_and_the_wording_fits_every_run(api, two_stream_file, monkeypatch, tmp_path):
    """Paused, then canceled before the pause landed: canceled, and no "pausing" left behind, in
    get_progress / get_batch (CLI and MCP) and in the routes the app reads."""
    gate = _held(monkeypatch)
    job_id = actions.transcribe([str(two_stream_file)], tracks=[1])["job_id"]
    # Pause only once the track is held: asked any earlier, the pause can land before it ("GPU released").
    _until(lambda: actions.get_progress(job_id)["message"].startswith("Transcribing track"))
    actions.pause(job_id)
    assert actions.get_progress(job_id)["paused"] == ("pausing: the track being transcribed (Label Track: "
                                                      "the speaker, Benchmark: the model) finishes first")
    actions.cancel(job_id)
    gate.set()
    _until(lambda: actions.get_progress(job_id)["status"] == "canceled")
    assert "paused" not in actions.get_progress(job_id)
    assert api.get(f"/api/progress/{job_id}").json()["paused"] is False

    gate.clear()
    bid = actions.run_batch([str(two_stream_file)], out=str(tmp_path), formats=["txt"])["batch_id"]
    _until(lambda: actions.get_batch(bid)["items"][0]["message"].startswith("track "))   # held, as above
    actions.pause(bid)
    assert actions.get_batch(bid)["paused"] == "pausing: the track being transcribed finishes first"
    actions.cancel(bid)
    gate.set()
    _until(lambda: actions.get_batch(bid)["status"] == "canceled")
    assert "paused" not in actions.get_batch(bid)
    assert api.get(f"/api/batch/{bid}").json()["paused"] is False


def test_a_retry_while_a_canceled_batch_is_stopping_is_refused(api, two_stream_file, monkeypatch, tmp_path):
    """Right after a cancel, while the track in progress is still finishing, every way to run part of
    the batch again (CLI, MCP, the app's routes) is refused with the same message, and nothing is
    left queued; once the batch has stopped, a retry runs."""
    from mcp.server.mcpserver.exceptions import ToolError
    f, calls, gate = str(two_stream_file), [], threading.Event()

    def stub(_wav, **_kw):                         # project 2's track is held, as word timing is
        calls.append(_wav)
        if len(calls) == 2:
            gate.wait(5)
        return _stub_transcribe(_wav)

    monkeypatch.setattr(routes.api, "transcribe_track", stub)
    monkeypatch.setattr(routes.api, "unload_models", lambda: None)
    rows = lambda bid: [(i["project"], i.get("file"), i["status"]) for i in actions.get_batch(bid)["items"]]
    bid = actions.run_batch([f], out=str(tmp_path), formats=["txt"], tracks=[1],
                            projects=[{"paths": [f], "per_file": False, "name": "Second"}])["batch_id"]
    _until(lambda: len(calls) == 2)
    actions.cancel(bid)
    msg = "the batch is still stopping; try again in a moment"
    for retry in (lambda: actions.retry_batch(bid), lambda: actions.retry_batch(bid, projects=[1]),
                  lambda: actions.retry_batch(bid, file=1)):
        with pytest.raises(actions.ActionError, match=f"409: {msg}"):
            retry()
    for args in ({"batch_id": bid}, {"batch_id": bid, "file": 1}):
        with pytest.raises(ToolError, match=msg):
            _mcp("retry_batch", args)
    for path, body in ((f"/api/batch/{bid}/retry", {}), (f"/api/batch/{bid}/project/0/file/0/restart", None)):
        r = api.post(path, json=body)              # the app's Retry and Restart buttons
        assert r.status_code == 409 and r.json()["detail"] == msg
    gate.set()
    _until(lambda: actions.get_batch(bid)["status"] == "canceled")
    assert rows(bid) == [(1, 1, "done"), (2, None, "canceled")]
    actions.retry_batch(bid)                       # once it has stopped: the canceled project runs
    _until(lambda: actions.get_batch(bid)["status"] == "done")
    assert rows(bid) == [(1, 1, "done"), (2, None, "done")] and len(calls) == 3


def test_edit_lines_adds_a_line_after_another(api, tmp_path, capsys):
    """add_after places a new line where the line before it ends, 2 s long or up to the next line."""
    from mcp.server.mcpserver.exceptions import ToolError
    src = tmp_path / "talk.json"
    src.write_text(json.dumps({"segments": [
        {"speaker": "Ana", "start": 0.0, "end": 5.0, "text": "a", "words": [], "flags": []},
        {"speaker": "Bo", "start": 4.0, "end": 9.0, "text": "b", "words": [], "flags": []},    # overlaps Ana
        {"speaker": "Ana", "start": 10.0, "end": 12.0, "text": "c", "words": [], "flags": []},
        {"speaker": "Bo", "start": 12.5, "end": 14.0, "text": "d", "words": [], "flags": []},
        {"speaker": "Ana", "start": 14.0, "end": 15.0, "text": "e", "words": [], "flags": []}]}), "utf-8")
    copy = tmp_path / "e.json"
    lines = lambda: actions.get_transcript(str(copy))["lines"]
    times = lambda n: (lines()[n]["start"], lines()[n]["end"])

    # a large gap: 2 s, not the whole gap. Bo's line, under way at 5 s, doesn't hold it back.
    r = actions.edit_lines(str(src), add_after=0, out=str(copy))
    assert r == {"changed_lines": 1, "lines": 6, "added_line": 1, "file": str(copy.resolve())}
    assert lines()[1] == {"line": 1, "start": 5.0, "end": 7.0, "speaker": "Ana", "text": "", "flags": []}
    assert lines()[2]["text"] == "b"                                        # later lines move down one
    # a small gap fills exactly: Ana's 10-12 is now line 3, Bo starts at 12.5
    actions.edit_lines(str(copy), add_after=3, text="hm", speaker="Bo")
    assert times(4) == (12.0, 12.5) and lines()[4]["speaker"] == "Bo" and lines()[4]["text"] == "hm"
    # no room: Bo's line ends at 14, Ana starts at 14; given times are used as given, overlapping her
    with pytest.raises(actions.ActionError, match="no room"):
        actions.edit_lines(str(copy), add_after=5)
    actions.edit_lines(str(copy), add_after=5, start=14.0, end=16.0)
    assert times(6) == (14.0, 16.0) and lines()[6]["speaker"] == "Bo"
    # after the last line: 2 s
    r = actions.edit_lines(str(copy), add_after=7)
    assert r["added_line"] == 8 and times(8) == (15.0, 17.0)
    # explicit start and end win; a start alone is placed by the same rule from there
    actions.edit_lines(str(copy), add_after=0, start=1.0, end=1.5)
    assert times(1) == (1.0, 1.5)
    actions.edit_lines(str(copy), add_after=0, start=3.0)
    assert times(1) == (3.0, 4.0)                                           # Bo starts at 4
    # before the first line: Ana starts at 0, so no room; make-room moves her start (there is no line before)
    r = actions.edit_lines(str(copy), add_after=-1, text="intro", no_room="make-room")
    assert r["added_line"] == 0 and lines()[0]["text"] == "intro" and times(0) == (0.0, 1.0)
    assert r["moved_lines"] == [{"line": 1, "start": 1.0, "end": 5.0}]
    assert lines()[0]["speaker"] == "Ana" and len(lines()) == 12

    # refusals
    for kw, msg in (({"line": 0}, "give line .* or add_after .*, not both"),
                    ({"delete": True}, "not both"),
                    ({"add_after": 99}, "^no line 99: add_after is a line number from 0 to 11, or -1"),
                    ({"add_after": -2}, "no line -2"),
                    ({"start": 5.0, "end": 4.0}, r"the new line's end \(4.0\) must come after its start \(5.0\)")):
        with pytest.raises(actions.ActionError, match=msg):
            actions.edit_lines(str(copy), **{"add_after": 0, **kw})
    assert len(lines()) == 12

    # no timing: the new line has none either, until times are given
    untimed = tmp_path / "plain.txt"
    untimed.write_text("Ana: hello\nBo: hi", "utf-8")
    plain = tmp_path / "plain.json"
    actions.edit_lines(str(untimed), add_after=0, out=str(plain))
    t = actions.get_transcript(str(plain))["lines"]
    assert t[1] == {"line": 1, "start": 0.0, "end": 0.0, "speaker": "Ana", "text": "", "flags": ["no_timing"]}
    actions.edit_lines(str(plain), add_after=2, start=4.0)
    assert actions.get_transcript(str(plain))["lines"][3]["flags"] == [] and \
        actions.get_transcript(str(plain))["lines"][3]["end"] == 6.0

    # an empty transcript gets a first line at 0
    assert actions._new_line_end([], 0.0) == 2.0 and actions.NEW_LINE_SECONDS == 2.0

    # the CLI and the MCP server
    assert cli.main(["--json", "edit-lines", str(copy), "--add-after", "-1", "--text", "cli", "--speaker", "Cy",
                     "--start", "0", "--end", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["added_line"] == 0
    assert lines()[0]["text"] == "cli" and lines()[0]["speaker"] == "Cy"
    a = cli.build_parser().parse_args(["edit-lines", "x", "--add-after", "3", "--start", "1.5", "--end", "2"])
    assert (a.add_after, a.start, a.end) == (3, 1.5, 2.0)
    _mcp("edit_lines", {"source": str(copy), "add_after": 12, "text": "mcp"})
    assert lines()[13]["text"] == "mcp" and times(13) == (17.0, 19.0)
    with pytest.raises(ToolError, match="not both"):
        _mcp("edit_lines", {"source": str(copy), "add_after": 0, "line": 1})
    assert cli.main(["edit-lines", str(copy), "--add-after", "0", "--delete"]) == 1
    assert "not both" in capsys.readouterr().err


def test_a_declared_bleed_source_reaches_the_merge_on_every_path(api, two_stream_file, tmp_path, capsys):
    """Both tracks say "hello" at once (a bleed) and are about as loud: by loudness neither line is
    preferred; told that track 2 picks up track 1, track 1's line is."""
    from mcp.server.mcpserver.exceptions import ToolError
    f = str(two_stream_file)
    pref = lambda t: [ln["speaker"] for ln in t["lines"] if "preferred" in ln["flags"]]
    run = lambda **kw: actions.get_transcript(actions.transcribe([f], wait=True, **kw)["job_id"])
    plain = run()
    assert pref(plain) == [] and all("bleed_suspected" in ln["flags"] for ln in plain["lines"])
    assert pref(run(bleed_from=["2:1"])) == ["Speaker 1"]
    assert pref(run(bleed_from=["1:2"], names=["Host", "Guest"])) == ["Guest"]
    assert pref(run(bleed_from=["1:2", "2:1"])) == []                     # both ways: loudness decides
    assert len(run(bleed_from=["2:1"])["lines"]) == 2                     # flag only, nothing removed

    # the transcript records it on the track, in the file's own track numbers (track_index), and only there
    full = actions.get_transcript(actions.transcribe([f], wait=True, bleed_from=["2:1"])["job_id"], full=True)
    assert [t.get("bleed_from") for t in full["sources"][0]["tracks"]] == [None, [0]]
    full = actions.get_transcript(actions.transcribe([f], wait=True)["job_id"], full=True)
    assert all("bleed_from" not in t for t in full["sources"][0]["tracks"])

    # refusals, in one sentence each, before anything starts
    for bad, msg in ((["2:2"], "bleed_from 2:2 names one track twice: a track can't pick up bleed from itself"),
                     (["3:1"], "bleed_from 3:1 names track 3, but two_stream.mkv has 2 tracks"),
                     (["2:3"], "bleed_from 2:3 names track 3, but two_stream.mkv has 2 tracks"),
                     (["2-1"], "bleed_from '2-1' isn't TRACK:SOURCE")):
        with pytest.raises(actions.ActionError, match=msg):
            actions.transcribe([f], bleed_from=bad)
        with pytest.raises(actions.ActionError, match=msg):
            actions.run_batch([f], projects=[{"paths": [f], "bleed_from": bad}])
        with pytest.raises(ToolError, match=msg):
            _mcp("transcribe", {"paths": [f], "bleed_from": bad})
        with pytest.raises(ToolError, match=msg):
            _mcp("run_batch", {"paths": [f], "bleed_from": bad})
    assert cli.main(["transcribe", f, "--bleed-from", "3:1"]) == 1
    assert "bleed_from 3:1 names track 3" in capsys.readouterr().err
    assert not api.app.state.batches._batches

    # the batch-wide statement, a project's own over it, and the projects without
    b = actions.run_batch([f], out=str(tmp_path), formats=["json"], bleed_from=["2:1"], wait=True,
                          projects=[{"paths": [f], "bleed_from": ["1:2"]}, {"paths": [f], "per_file": False},
                                    {"paths": [f], "bleed_from": None}])
    assert [pref(actions.get_transcript(b["batch_id"], project=1, file=1)),
            pref(actions.get_transcript(b["batch_id"], project=2, file=1)),
            pref(actions.get_transcript(b["batch_id"], project=3)),
            pref(actions.get_transcript(b["batch_id"], project=4, file=1))] == [
        ["Speaker 1"], ["Speaker 2"], ["Speaker 1"], []]
    written = json.loads(next(tmp_path.rglob("*.json")).read_text("utf-8"))
    assert any(t.get("bleed_from") for t in written["sources"][0]["tracks"])
    # a retry runs the merge again with the same statement
    actions.retry_batch(b["batch_id"], projects=[2], file=1)
    _until(lambda: actions.get_batch(b["batch_id"])["status"] == "done")
    assert pref(actions.get_transcript(b["batch_id"], project=2, file=1)) == ["Speaker 2"]

    # MCP and the CLI take the same thing
    job = _mcp("transcribe", {"paths": [f], "bleed_from": ["2:1"], "wait": True})
    assert pref(actions.get_transcript(json.loads(job.content[0].text)["job_id"])) == ["Speaker 1"]
    parser = cli.build_parser()
    assert parser.parse_args(["transcribe", f, "--bleed-from", "2:1,3:1"]).bleed_from == ["2:1", "3:1"]
    assert parser.parse_args(["transcribe", f]).bleed_from is None
    assert parser.parse_args(["run-batch", "d", "--bleed-from", "2:1"]).bleed_from == ["2:1"]
    assert "TRACK:SOURCE" in parser._subparsers._group_actions[0].choices["transcribe"].format_help()


def test_a_changed_bleed_source_is_merged_again_from_cached_transcriptions(api, two_stream_file, tmp_path,
                                                                           monkeypatch):
    """Only the transcriptions are cached, never the merged result, so a changed statement is never stale."""
    from app.cache import Cache, cache_key
    api.app.state.cache = Cache(tmp_path / "cache")
    fresh = []

    def cached(wav, cache=None, **_kw):
        key = cache_key(wav, "stub", "stub")
        if (hit := cache.get(key)) is not None:
            return hit
        fresh.append(wav)
        cache.put(key, _stub_transcribe(wav))
        return _stub_transcribe(wav)

    monkeypatch.setattr(routes.api, "transcribe_track", cached)
    f = str(two_stream_file)
    pref = lambda **kw: [ln["speaker"] for ln in actions.get_transcript(
        actions.transcribe([f], wait=True, **kw)["job_id"])["lines"] if "preferred" in ln["flags"]]
    assert pref() == [] and len(fresh) == 2
    assert pref(bleed_from=["2:1"]) == ["Speaker 1"]
    assert pref(bleed_from=["1:2"]) == ["Speaker 2"]
    assert pref() == []
    assert len(fresh) == 2                                     # every later run came from the cache
