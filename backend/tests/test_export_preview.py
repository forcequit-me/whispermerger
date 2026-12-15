"""Export's preview (#45): a few lines of each format, cut out of the file as Export writes it, with
the same settings; which stretch it shows with one speaker and with two or more; and the CLI / MCP
`export --preview`, which writes nothing."""

import csv
import io
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import modelstore
from app.export import PREVIEW_JSON_LINES, preview_stretch
from app.main import create_app
from app.models import Segment

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402

FORMATS = ["srt", "txt", "csv", "json"]


@pytest.fixture
def api(monkeypatch):
    client = TestClient(create_app())

    def request(method, path, body=None, timeout=120, raw=False):
        r = client.request(method, path, json=body)
        if r.status_code >= 400:
            raise actions.ActionError(f"{r.status_code}: {r.json().get('detail')}")
        return r.content if raw else r.json()

    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    return client


def _line(speaker, start, text, **kw):
    """A transcribed line: its words evenly over one second per word."""
    words = [{"word": w, "start": start + i, "end": start + i + 0.8} for i, w in enumerate(text.split())]
    return {"speaker": speaker, "start": start, "end": words[-1]["end"], "text": text, "words": words,
            "flags": [], **kw}


def _talk() -> dict:
    """Eight lines of Ana alone, then Ana and Bruno taking turns (and a line Ana says only "Um."),
    then a long line that splits into several subtitles, an edited line and a line moved by hand."""
    segs, t = [], 0.0
    for k in range(8):
        segs.append(_line("Ana", t, f"Ana talks alone, line number {k} of the opening"))
        t += 10
    for k, spk in enumerate(["Bruno", "Ana", "Bruno", "Ana", "Bruno", "Ana"]):
        segs.append(_line(spk, t, "Um." if k == 3 else f"Um, a turn by {spk}, number {k}, yes"))
        t += 10
    segs.append(_line("Bruno", t, "This is a much longer line that will not fit on one subtitle and so it "
                                  "splits on word timing into several", safe_start=t - 0.2, safe_end=t + 25))
    t += 30
    edited = _line("Ana", t, "I said something else")
    edited.update(text="I changed these words entirely, yes", flags=["edited"])
    segs.append(edited)
    moved = _line("Bruno", t + 10, "Moved by hand")
    moved.update(start=t + 9.5, end=t + 14)
    segs.append(moved)
    return {"version": "1.0", "sources": [{"filename": "Show.mkv", "duration": 400.0, "tracks": []}],
            "languages": [{"speaker": "Ana", "language": "en"}, {"speaker": "Bruno", "language": "en"}],
            "segments": segs}


OPTION_SETS = [
    {},
    {"apply_limits": False},
    {"chars_per_line": 20, "max_lines": 1, "min_duration": 2.5},
    {"pad_seconds": 0.25, "safe_cut": True},
    {"show_speakers": False, "txt_timestamps": False},
    {"label_on_change": True, "edited_timing": "whole"},
    {"edited_timing": "even"},
]


def _preview(api, merged, formats, options=None, **kw):
    r = api.post("/api/export-preview", json={"merged": merged, "options": options or {}, "formats": formats, **kw})
    assert r.status_code == 200, r.text
    return {p["format"]: p for p in r.json()["previews"]}


def _written(api, tmp_path, merged, formats, options=None, **kw):
    folder = tmp_path / f"out{len(list(tmp_path.iterdir()))}"
    folder.mkdir()
    r = api.post("/api/export-to-folder", json={"merged": merged, "options": options or {}, "filename": "t",
                                                "folder": str(folder), "formats": formats, **kw})
    assert r.status_code == 200, r.text
    return {f: (folder / f"t.{f}").read_bytes().decode("utf-8") for f in formats}


def _segments_before(text: str, at: int) -> int:
    """How many lines of a written JSON file start before `at` (each starts "    {" in "segments")."""
    head = text[text.index('"segments": ['):at]
    return sum(ln == "    {" for ln in head.split("\n"))


def _check(p, files, fmt, opts):
    """`p`'s sample is the part of the written file that holds its lines, checked against the file
    read back in its own format (`files`: each format's file, JSON included)."""
    text, first, last = files[fmt], p["first_line"], p["last_line"]
    sample = p["sample"]
    assert sample and sample in text
    if fmt == "txt":
        assert sample == "\n".join(text.split("\n")[first - 1:last])
    elif fmt == "csv":
        rows = list(csv.reader(io.StringIO(text)))
        assert list(csv.reader(io.StringIO(sample))) == rows[first:last + 1]      # rows[0]: the header
        assert text.startswith(text.split(sample)[0]) and text.split(sample)[0].endswith("\r\n")
    elif fmt == "json":
        segs = json.loads(text)["segments"][first - 1:last]
        assert sample.startswith("    {\n") and _segments_before(text, text.index(sample)) == first - 1
        if p["cut_short"]:
            assert len(sample.split("\n")) == PREVIEW_JSON_LINES
        else:
            assert json.loads("[" + sample + "]") == segs
    else:   # srt: whole subtitles, numbered on from the file's, holding exactly the stretch's lines
        blocks = text.split("\n\n")
        mine = sample.split("\n\n")
        at = blocks.index(mine[0])
        assert [b.rstrip("\n") for b in blocks[at:at + len(mine)]] == mine   # the file's last ends in a newline
        texts = json.loads(files["json"])["segments"][first - 1:last]
        said = " ".join(" ".join(b.split("\n")[2:]) for b in mine).split()
        if not opts.get("show_speakers", True):
            assert said == " ".join(s["text"] for s in texts).split()
        elif not opts.get("label_on_change"):
            assert said[0] == texts[0]["speaker"] + ":"


@pytest.mark.parametrize("opts", OPTION_SETS)
def test_the_preview_is_the_stretch_of_the_written_file(api, tmp_path, opts):
    merged = _talk()
    files = _written(api, tmp_path, merged, FORMATS, opts)
    previews = _preview(api, merged, FORMATS, opts)
    assert list(previews) == FORMATS
    for fmt in FORMATS:
        _check(previews[fmt], files, fmt, opts)
    p = previews["srt"]
    # Ana alone for 8 lines, then Bruno: the first 6 lines where the speaker changes twice start at line 8.
    assert (p["first_line"], p["last_line"], p["lines"]) == (8, 13, 17)
    start = merged["segments"][7]["start"] - opts.get("pad_seconds", 0)
    at = f"From {int(start) // 60}:{int(start) % 60:02d}"
    assert all(previews[f]["from"] == f"{at} (lines 8-13)" for f in ("txt", "csv"))
    # SRT names the subtitles: the sample's first and last block numbers.
    blocks = [b.split("\n", 1)[0] for b in p["sample"].split("\n\n") if b.strip()]
    assert p["from"] == f"{at} (subtitles {blocks[0]}-{blocks[-1]})"


def test_hidden_speakers_and_filler_words_apply_as_in_the_file(api, tmp_path):
    merged = _talk()
    modelstore.set_remove_fillers(True)
    files = _written(api, tmp_path, merged, FORMATS)
    previews = _preview(api, merged, FORMATS)
    for fmt in FORMATS:
        _check(previews[fmt], files, fmt, {})
    assert previews["txt"]["lines"] == 16                  # the "Um." line is not written
    assert "Um" not in previews["txt"]["sample"]
    # Bruno hidden (the page leaves his lines out): Ana alone, so the preview starts at the top.
    ana = {**merged, "segments": [s for s in merged["segments"] if s["speaker"] == "Ana"]}
    files = _written(api, tmp_path, ana, FORMATS)
    previews = _preview(api, ana, FORMATS)
    for fmt in FORMATS:
        _check(previews[fmt], files, fmt, {})
    assert (previews["txt"]["first_line"], previews["txt"]["last_line"]) == (1, 6)
    assert previews["txt"]["from"] == "From 0:00 (lines 1-6)"
    # raw: the stored text, filler words kept
    raw = _preview(api, merged, ["txt"], raw=True)["txt"]
    assert raw["lines"] == 17 and "Um, a turn by Bruno" in raw["sample"]


def test_a_stretch_that_ends_on_the_last_line_stops_there(api, tmp_path):
    """A short transcript without word times: the six lines reach the last one, and the JSON sample
    stops at that line's end, before the rest of the file."""
    segs = [{"speaker": spk, "start": 10.0 * k, "end": 10.0 * k + 5, "text": f"Line {k} by {spk}", "flags": []}
            for k, spk in enumerate(["Ana", "Bruno", "Ana", "Bruno"])]
    merged = {**_talk(), "segments": segs}
    files = _written(api, tmp_path, merged, FORMATS)
    previews = _preview(api, merged, FORMATS)
    for fmt in FORMATS:
        _check(previews[fmt], files, fmt, {})
    assert (previews["json"]["first_line"], previews["json"]["last_line"]) == (1, 4)
    assert not previews["json"]["cut_short"] and "languages" not in previews["json"]["sample"]


def test_a_long_json_stretch_is_cut_short(api, tmp_path):
    merged = _talk()
    for s in merged["segments"]:
        s["speaker"] = "Ana"
    files = _written(api, tmp_path, merged, ["json"])
    p = _preview(api, merged, ["json"])["json"]
    assert p["cut_short"] and len(p["sample"].split("\n")) == PREVIEW_JSON_LINES
    assert p["from"] == "From 0:00 (lines 1-6, the first part of their JSON)"
    assert _segments_before(files["json"], files["json"].index(p["sample"])) == 0


def test_which_stretch():
    seg = lambda spk: Segment(speaker=spk, start=0, end=1, text="x")
    assert preview_stretch([seg("A")] * 20) == (0, 6)                     # one speaker: the start
    assert preview_stretch([seg("A")] * 3) == (0, 3)                      # shorter than a preview
    assert preview_stretch([]) == (0, 0)
    one_change = [seg("A")] * 10 + [seg("B")] * 3
    assert preview_stretch(one_change) == (7, 13)                         # from the line before the change
    two = [seg("A")] * 10 + [seg("B"), seg("A")] + [seg("A")] * 5 + [seg("B"), seg("A"), seg("B")]
    assert preview_stretch(two) == (9, 15)                                # the speaker changes twice
    later = [seg("A")] * 10 + [seg("B")] * 10 + [seg("A"), seg("B")]
    assert preview_stretch(later) == (16, 22)                             # two changes, though later
    assert preview_stretch([seg("A"), seg("B")]) == (0, 2)


def test_one_line_and_no_lines(api):
    merged = {"segments": [_line("Ana", 3725, "Only one line here")]}
    p = _preview(api, merged, ["srt", "txt"])
    assert p["txt"]["from"] == "From 1:02:05 (line 1)"
    assert p["srt"]["sample"].startswith("1\n01:02:05,000 --> ")
    empty = _preview(api, {"segments": []}, ["csv"])["csv"]
    assert empty["from"] == "No lines to write" and empty["sample"] == "start,end,speaker,text,flags\r\n"


def test_refusals(api):
    assert api.post("/api/export-preview", json={"merged": _talk(), "formats": []}).status_code == 400
    r = api.post("/api/export-preview", json={"merged": _talk(), "formats": ["srt", "docx"]})
    assert r.status_code == 400 and "docx" in r.json()["detail"]


def test_export_preview_through_the_actions_cli_and_mcp(api, tmp_path, capsys):
    src = tmp_path / "talk.json"
    src.write_text(json.dumps(_talk()), "utf-8")
    out = tmp_path / "out"
    got = actions.export(str(src), out=str(out), formats=["txt", "srt"], preview=True, pad=0.5)
    assert not out.exists() and sorted(p.name for p in tmp_path.iterdir()) == ["talk.json"]   # nothing written
    assert [p["format"] for p in got["previews"]] == ["txt", "srt"]
    assert got["previews"][0]["sample"] == _preview(api, _talk(), ["txt"], {"pad_seconds": 0.5})["txt"]["sample"]
    written = actions.export(str(src), out=str(out), formats=["txt"], pad=0.5)
    assert got["previews"][0]["sample"] in Path(written["files"][0]).read_text("utf-8")
    with pytest.raises(actions.ActionError, match="unknown format docx"):
        actions.export(str(src), formats=["docx"], preview=True)

    assert cli.main(["export", str(src), "--formats", "txt,srt", "--preview"]) == 0
    text = capsys.readouterr().out
    assert text.startswith("TXT: From 1:10 (lines 8-13)\n[00:01:10,000 --> ")
    assert "\n\nSRT: From 1:10 (subtitles 8-13)\n8\n" in text
    assert cli.main(["--json", "export", str(src), "--preview"]) == 0
    assert json.loads(capsys.readouterr().out)["previews"][0]["format"] == "srt"

    # how many lines have no safe cut times: said as when the files are written, and only with safe_cut
    assert "note" not in got
    noted = actions.export(str(src), formats=["txt"], preview=True, safe_cut=True)
    assert noted["note"].startswith("16 of 17 lines have no safe cut times")
    assert noted["note"] == actions.export(str(src), out=str(out), formats=["txt"], safe_cut=True)["note"]
    assert cli.main(["export", str(src), "--formats", "txt", "--preview", "--safe-cut"]) == 0
    assert capsys.readouterr().out.endswith(f"\n\nnote: {noted['note']}\n")

    import asyncio
    import mcp_server
    tool = next(t for t in asyncio.run(mcp_server.server.list_tools()) if t.name == "export")
    assert "preview" in tool.input_schema["properties"]
