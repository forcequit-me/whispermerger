"""A line with no text survives a transcript file. A line added with "+" and left empty is written "Name: "
in SRT and TXT (trailing space and all), which reads back as just "Name:": it is that speaker with empty
text, not the speaker "Speaker" with the text "Name:". A subtitle whose whole text ends in a colon
("Listen:") stays text, so "Name:" is a speaker only when another line of the file has that name. The
page (parseSrt, parseTxt in app.js, run in Node) and the server's readers (the CLI and MCP read
transcript files through them) give the same lines. CSV and JSON carry an empty line as they always did."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
from app.export import ExportOptions, to_csv, to_json, to_srt, to_txt  # noqa: E402
from app.models import MergedOutput  # noqa: E402

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"


def _seg(speaker, start, end, text):
    return {"speaker": speaker, "start": start, "end": end, "text": text, "words": [], "flags": []}


# a "+" line left empty, between lines of the same two speakers; one line whose whole text ends in a colon
SEGS = [_seg("Host", 0.0, 1.5, "Welcome back"), _seg("Guest", 2.0, 3.0, "Thanks"),
        _seg("Host", 4.0, 6.0, ""), _seg("Guest", 7.0, 8.0, "Listen:"), _seg("Guest", 9.0, 10.0, "")]
MERGED = MergedOutput.model_validate({"segments": SEGS})


def _read(tmp_path, name, text):
    f = tmp_path / name
    f.write_text(text, "utf-8")
    return actions.get_transcript(str(f), full=True)["segments"]


def _who_what(segs):
    return [(s["speaker"], s["text"]) for s in segs]


WANT = [("Host", "Welcome back"), ("Guest", "Thanks"), ("Host", ""), ("Guest", "Listen:"), ("Guest", "")]


@pytest.mark.parametrize("fmt, opts", [
    ("srt", {}), ("srt", {"apply_limits": False}), ("txt", {}), ("txt", {"txt_timestamps": False}),
    ("csv", None), ("json", None)])
def test_an_empty_line_reads_back_as_its_speaker_with_no_text(tmp_path, fmt, opts):
    text = {"srt": lambda: to_srt(MERGED, ExportOptions(**(opts or {}))), "txt": lambda: to_txt(MERGED, ExportOptions(**(opts or {}))),
            "csv": lambda: to_csv(MERGED), "json": lambda: to_json(MERGED)}[fmt]()
    back = _read(tmp_path, f"t.{fmt}", text)
    assert _who_what(back) == WANT
    if fmt != "txt" or opts is None or opts.get("txt_timestamps", True):       # untimed text has no times to compare
        assert [(s["start"], s["end"]) for s in back] == [(s["start"], s["end"]) for s in SEGS]


def test_the_numbered_view_shows_the_speaker_and_an_empty_text(tmp_path):
    """What get-transcript (CLI) and get_transcript (MCP) answer for such a file: the speaker, not "Speaker",
    and "" for the text, not "Host:"; the lines are the same lines, in the same numbers and times."""
    f = tmp_path / "t.srt"
    f.write_text(to_srt(MERGED, ExportOptions()), "utf-8")
    t = actions.get_transcript(str(f))
    assert t["speakers"] == ["Guest", "Host"]
    assert [(ln["line"], ln["start"], ln["end"], ln["speaker"], ln["text"]) for ln in t["lines"]] == [
        (0, 0.0, 1.5, "Host", "Welcome back"), (1, 2.0, 3.0, "Guest", "Thanks"), (2, 4.0, 6.0, "Host", ""),
        (3, 7.0, 8.0, "Guest", "Listen:"), (4, 9.0, 10.0, "Guest", "")]


def test_a_name_alone_is_a_speaker_only_when_another_line_has_that_name(tmp_path):
    cue = lambda n, text: f"{n}\n00:00:0{n},000 --> 00:00:0{n},900\n{text}\n"
    # "Listen:" is no speaker's name anywhere: it is the subtitle's text, said by the speaker before it
    srt = "\n".join([cue(1, "Ana: hello"), cue(2, "Listen:"), cue(3, "Ana:")])
    assert _who_what(_read(tmp_path, "a.srt", srt)) == [("Ana", "hello"), ("Ana", "Listen:"), ("Ana", "")]
    # with a line spoken by someone called Listen, the other one is theirs too
    srt = "\n".join([cue(1, "Listen: hello"), cue(2, "Listen:")])
    assert _who_what(_read(tmp_path, "b.srt", srt)) == [("Listen", "hello"), ("Listen", "")]
    # a name that only ever stands alone isn't known as a speaker (the file doesn't say it is one)
    assert _who_what(_read(tmp_path, "c.srt", cue(1, "Ana:") + "\n" + cue(2, "Ana:"))) == [("Speaker", "Ana:")] * 2
    # not the default name either, unless some line is written with it
    assert _who_what(_read(tmp_path, "d.srt", cue(1, "hello") + "\n" + cue(2, "Speaker:"))) == [("Speaker", "hello"), ("Speaker", "Speaker:")]
    assert _who_what(_read(tmp_path, "e.srt", cue(1, "Speaker: hello") + "\n" + cue(2, "Speaker:"))) == [("Speaker", "hello"), ("Speaker", "")]
    # plain text lines, with and without times, and a Windows file
    txt = "[00:00:00,000 --> 00:00:01,000] Ana: hi\r\n[00:00:02,000 --> 00:00:03,000] Ana:\r\nBo: untimed\r\nBo:\r\nCy:\r\n"
    got = _read(tmp_path, "f.txt", txt)
    assert _who_what(got) == [("Ana", "hi"), ("Ana", ""), ("Bo", "untimed"), ("Bo", ""), ("Speaker", "Cy:")]
    assert [s["flags"] for s in got] == [[], [], ["no_timing"], ["no_timing"], ["no_timing"]]


# Each case through the page's own parseSrt and parseTxt (run in Node, the code as it is in app.js) and through
# the server's readers; both must give the same lines.
SRT_CASES = {
    "empty lines": "\n".join(f"{n}\n00:00:0{n},000 --> 00:00:0{n},900\n{t}\n" for n, t in enumerate(
        ["Host: hi", "Guest: yo", "Host:", "Listen:", "Guest:", "Nobody:", "10:30", "Host: ends in a colon:"], 1)),
    "only alone": "1\n00:00:01,000 --> 00:00:02,000\nHost:\n\n2\n00:00:03,000 --> 00:00:04,000\nHost:\n",
    "two text lines": "1\n00:00:01,000 --> 00:00:02,000\nHost: a\nb:\n\n2\n00:00:03,000 --> 00:00:04,000\nHost:\n",
    "windows": "1\r\n00:00:01,000 --> 00:00:02,000\r\nHost: a\r\n\r\n2\r\n00:00:03,000 --> 00:00:04,000\r\nHost: \r\n",
    # a break inside text written without spaces isn't a space; beside another script, or a space, it is one
    "no spaces": "".join(f"{k}\n00:00:0{k},000 --> 00:00:0{k},500\n{body}\n\n" for k, body in enumerate((
        "田中: 今日は説明しま\nす。明日", "资料整理好\n。", "ประชุมกันที่สำ\nนักงาน", "你好\nHello", "GPT\nを使う", "Host: hi\nthere", "는 다\n음"), 1)),
    "long name": "1\n00:00:01,000 --> 00:00:02,000\n" + "N" * 41 + ": a\n\n2\n00:00:03,000 --> 00:00:04,000\n" + "N" * 41 + ":\n",
}
TXT_CASES = {
    "timed": "[00:00:01,000 --> 00:00:02,000] Host: hi\n[00:00:03,000 --> 00:00:04,000] Host:\n[00:00:05,000 --> 00:00:06,000] Listen:\n",
    "untimed": "Host: hi\nHost:\nListen:\n\nGuest:\n",
    "mixed": "[00:00:01,000 --> 00:00:02,000] Host: hi\nHost:\n[00:00:03,000 --> 00:00:04,000]\n",
    "windows": "[00:00:01,000 --> 00:00:02,000] Host: hi\r\n[00:00:03,000 --> 00:00:04,000] Host: \r\n",
}


def _page(srt, txt):
    src = APP_JS.read_text("utf-8")
    code = src[src.index('// "HH:MM:SS,mmm" -> seconds'):src.index("// Minimal RFC-4180 reader")]
    script = (f"{code}\nconst SRT = {json.dumps(srt)}, TXT = {json.dumps(txt)};\n"
              "const out = { srt: {}, txt: {} };\n"
              "for (const [k, v] of Object.entries(SRT)) out.srt[k] = parseSrt(v);\n"
              "for (const [k, v] of Object.entries(TXT)) out.txt[k] = parseTxt(v);\n"
              "process.stdout.write(JSON.stringify(out));\n")
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(run.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_page_and_the_server_read_the_same_lines():
    page = _page(SRT_CASES, TXT_CASES)
    for name, text in SRT_CASES.items():
        assert page["srt"][name] == actions._parse_srt(text), name
    for name, text in TXT_CASES.items():
        assert page["txt"][name] == actions._parse_txt(text), name
    # and the reading is the one wanted, not two readings that agree on a wrong one
    assert _who_what(page["srt"]["empty lines"]) == [
        ("Host", "hi"), ("Guest", "yo"), ("Host", ""), ("Host", "Listen:"), ("Guest", ""), ("Guest", "Nobody:"),
        ("Guest", "10:30"), ("Host", "ends in a colon:")]
    assert _who_what(page["srt"]["only alone"]) == [("Speaker", "Host:")] * 2
    assert _who_what(page["srt"]["long name"]) == [("Speaker", "N" * 41 + ": a"), ("Speaker", "N" * 41 + ":")]
    assert _who_what(page["txt"]["timed"]) == [("Host", "hi"), ("Host", ""), ("Speaker", "Listen:")]
    assert _who_what(page["txt"]["untimed"]) == [("Host", "hi"), ("Host", ""), ("Speaker", "Listen:"), ("Speaker", "Guest:")]
