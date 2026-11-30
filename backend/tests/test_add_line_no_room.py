"""An added line where the next line starts less than 0.25 seconds later: refused by default, or room made
by moving the line before and the next line apart (no_room "make-room"). The page's rule (newLineEnd,
makeRoom and addLineAfter in app.js, run in Node) and edit_lines give the same lines."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"


def _seg(speaker, start, end, **kw):
    return {"speaker": speaker, "start": start, "end": end, "text": speaker.lower(), "words": [], "flags": [], **kw}


# name: (lines, line to add after, no_room)
CASES = {
    "both give": ([_seg("Ana", 0.0, 5.0), _seg("Bo", 5.0, 9.0)], 0, "make-room"),
    "one cannot give": ([_seg("Ana", 0.0, 1.2), _seg("Bo", 1.2, 6.0)], 0, "make-room"),
    "next cannot give": ([_seg("Ana", 0.0, 6.0), _seg("Bo", 6.0, 6.5)], 0, "make-room"),
    "too short to give": ([_seg("Ana", 0.0, 1.2), _seg("Bo", 1.2, 1.5)], 0, "make-room"),
    "tiny gap": ([_seg("Ana", 0.0, 5.0), _seg("Bo", 5.05, 9.0)], 0, "make-room"),
    "tiny gap refused": ([_seg("Ana", 0.0, 5.0), _seg("Bo", 5.05, 9.0)], 0, "refuse"),
    "no gap refused": ([_seg("Ana", 0.0, 5.0), _seg("Bo", 5.0, 9.0)], 0, "refuse"),
    "a 1 s gap is room": ([_seg("Ana", 0.0, 5.0), _seg("Bo", 6.0, 9.0)], 0, "refuse"),
    "a 0.25 s gap is room": ([_seg("Ana", 0.0, 5.0), _seg("Bo", 5.25, 9.0)], 0, "refuse"),
    "a 0.2 s gap refused": ([_seg("Ana", 0.0, 5.0), _seg("Bo", 5.2, 9.0)], 0, "refuse"),
    "a 0.2 s gap opened": ([_seg("Ana", 0.0, 5.0), _seg("Bo", 5.2, 9.0)], 0, "make-room"),
    "last line": ([_seg("Ana", 0.0, 5.0), _seg("Bo", 5.0, 9.0)], 1, "refuse"),
    "under way doesn't count": ([_seg("Ana", 0.0, 5.0), _seg("Bo", 4.0, 9.0), _seg("Cy", 5.2, 8.0)], 0, "make-room"),
    "next is earlier in the list": ([_seg("Bo", 5.2, 9.0), _seg("Ana", 0.0, 5.0)], 1, "make-room"),
    "before the first line": ([_seg("Ana", 0.2, 5.0)], -1, "make-room"),
}


def _backend(lines, after, no_room, tmp_path):
    src = tmp_path / "t.json"
    src.write_text(json.dumps({"segments": lines}), "utf-8")
    out = tmp_path / "e.json"
    try:
        r = actions.edit_lines(str(src), add_after=after, no_room=no_room, out=str(out))
    except actions.ActionError as e:
        return {"refused": str(e)}
    return {"result": r, "segments": json.loads(out.read_text("utf-8"))["segments"]}


def _page(cases):
    """Each case through the page's own addLineAfter, in Node (the code is taken from app.js as it is)."""
    src = APP_JS.read_text("utf-8")
    code = src[src.index("const NEW_LINE_SECONDS"):src.index("// A refused add says why")]
    script = ("const SAVED = {}; const CUT_FLAGS = ['unsafe_cut_start', 'unsafe_cut_end'];\n" + code +
              "\nconst out = {};\nfor (const [name, [lines, after, mode]] of Object.entries(CASES)) {\n"
              "  SAVED[NO_ROOM_KEY] = mode; const merged = { segments: JSON.parse(JSON.stringify(lines)) };\n"
              "  const r = addLineAfter(merged, after, after >= 0 ? lines[after].speaker : lines[0].speaker);\n"
              "  out[name] = typeof r === 'string' ? { refused: r } : { segments: merged.segments };\n}\n"
              "process.stdout.write(JSON.stringify(out));\n")
    script = script.replace("const out = {};", f"const CASES = {json.dumps(cases)};\nconst out = {{}};", 1)
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(run.stdout)


def _times(segs):
    return [(s["speaker"], round(s["start"], 3), round(s["end"], 3)) for s in segs]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_page_and_edit_lines_add_the_same_line(tmp_path):
    page = _page(CASES)
    for name, (lines, after, no_room) in CASES.items():
        back = _backend(lines, after, no_room, tmp_path)
        assert ("refused" in page[name]) == ("refused" in back), name
        if "refused" not in back:
            # the same times to the millisecond (in fact to the last bit: the same arithmetic in the same order)
            assert [(s["start"], s["end"]) for s in page[name]["segments"]] == \
                [(s["start"], s["end"]) for s in back["segments"]], name
            assert [s["flags"] for s in page[name]["segments"]] == [s["flags"] for s in back["segments"]], name


def test_make_room_splits_the_time_between_the_two_lines(tmp_path):
    t = lambda name: _times(_backend(*CASES[name], tmp_path)["segments"])
    # half a second from each: the new line gets 1 second
    assert t("both give") == [("Ana", 0.0, 4.5), ("Ana", 4.5, 5.5), ("Bo", 5.5, 9.0)]
    # Ana can give only 0.2 s (she keeps 1 second), so Bo gives the other 0.8
    assert t("one cannot give") == [("Ana", 0.0, 1.0), ("Ana", 1.0, 2.0), ("Bo", 2.0, 6.0)]
    assert t("next cannot give") == [("Ana", 0.0, 5.0), ("Ana", 5.0, 6.0), ("Bo", 6.0, 6.5)]
    # a 0.05 s gap is no room either: 0.475 s from each side
    assert t("tiny gap") == [("Ana", 0.0, 4.525), ("Ana", 4.525, 5.525), ("Bo", 5.525, 9.0)]
    # Bo's line under way at 5 s is left alone; Cy's, the next to start, gives
    assert t("under way doesn't count") == [("Ana", 0.0, 4.6), ("Ana", 4.6, 5.6), ("Bo", 4.0, 9.0), ("Cy", 5.6, 8.0)]
    # before the first line there is no line before: the first line gives it all
    assert t("before the first line") == [("Ana", 0.0, 1.0), ("Ana", 1.0, 5.0)]
    # a gap of 0.25 s or more is room, and the new line fills it; the last line always has room
    assert t("a 1 s gap is room") == [("Ana", 0.0, 5.0), ("Ana", 5.0, 6.0), ("Bo", 6.0, 9.0)]
    assert t("a 0.25 s gap is room") == [("Ana", 0.0, 5.0), ("Ana", 5.0, 5.25), ("Bo", 5.25, 9.0)]
    # under 0.25 s: make-room opens it to 1 second, 0.4 s from each side
    assert t("a 0.2 s gap opened") == [("Ana", 0.0, 4.6), ("Ana", 4.6, 5.6), ("Bo", 5.6, 9.0)]
    assert t("last line") == [("Ana", 0.0, 5.0), ("Bo", 5.0, 9.0), ("Bo", 9.0, 11.0)]


def test_the_next_line_earlier_in_the_list_is_moved_and_reported(tmp_path):
    back = _backend(*CASES["next is earlier in the list"], tmp_path)
    assert _times(back["segments"]) == [("Bo", 5.6, 9.0), ("Ana", 0.0, 4.6), ("Ana", 4.6, 5.6)]
    assert back["result"]["moved_lines"] == [{"line": 1, "start": 0.0, "end": 4.6}, {"line": 0, "start": 5.6, "end": 9.0}]


def test_refused_lines_say_how_to_make_room(tmp_path):
    for name in ("no gap refused", "tiny gap refused", "a 0.2 s gap refused"):
        msg = _backend(*CASES[name], tmp_path)["refused"]
        assert msg == ("no room for a new line after line 0: line 1 starts less than 0.25 seconds after it would start "
                       "(5 s); to add one anyway, set no_room to make-room (--no-room make-room) and the lines "
                       "around it are moved apart")
    assert _backend(*CASES["too short to give"], tmp_path)["refused"].startswith(
        "no room for a new line after line 0, even with no_room make-room: the lines around it are too short")
    with pytest.raises(actions.ActionError, match="^no_room is one of refuse, make-room$"):
        actions.edit_lines("x.json", add_after=0, no_room="squeeze")


def test_a_moved_line_is_treated_as_changed_by_hand(tmp_path):
    words = [{"word": "a", "start": 0.5, "end": 4.9}]
    lines = [_seg("Ana", 0.0, 5.0, words=words, safe_start=0.0, safe_end=5.1, flags=["overlap", "unsafe_cut_end"]),
             _seg("Bo", 5.0, 9.0, safe_start=4.9, safe_end=9.0, flags=["unsafe_cut_start"]),
             _seg("Cy", 9.5, 12.0, safe_start=9.4, safe_end=12.1, flags=["unsafe_cut_end"])]
    back = _backend(lines, 0, "make-room", tmp_path)
    ana, new, bo, cy = back["segments"]
    # the safe cut times and the unsafe cut marks go, as when a time is typed in; other flags and the words stay
    assert "safe_start" not in ana and "safe_end" not in ana and ana["flags"] == ["overlap"] and ana["words"] == words
    assert "safe_start" not in bo and bo["flags"] == []
    assert (cy["safe_start"], cy["safe_end"], cy["flags"]) == (9.4, 12.1, ["unsafe_cut_end"])   # not moved: kept
    assert new["flags"] == [] and "safe_start" not in new
    assert back["result"]["moved_lines"] == [{"line": 0, "start": 0.0, "end": 4.5}, {"line": 2, "start": 5.5, "end": 9.0}]


def test_an_explicit_start_or_end_is_not_moved_around(tmp_path):
    lines = [_seg("Ana", 0.0, 5.0), _seg("Bo", 6.0, 9.0)]
    src = tmp_path / "t.json"
    src.write_text(json.dumps({"segments": lines}), "utf-8")
    out = tmp_path / "e.json"
    # an end given is used as given, even where the next line starts sooner
    actions.edit_lines(str(src), add_after=0, start=5.8, end=6.5, out=str(out))
    assert _times(json.loads(out.read_text("utf-8"))["segments"])[1] == ("Ana", 5.8, 6.5)
    # a start alone: no room from there; make-room moves only the next line (the start is the one given)
    with pytest.raises(actions.ActionError, match="no room for a new line after line 0"):
        actions.edit_lines(str(src), add_after=0, start=5.8, out=str(out))
    r = actions.edit_lines(str(src), add_after=0, start=5.8, no_room="make-room", out=str(out))
    assert _times(json.loads(out.read_text("utf-8"))["segments"]) == \
        [("Ana", 0.0, 5.0), ("Ana", 5.8, 6.8), ("Bo", 6.8, 9.0)]
    assert r["moved_lines"] == [{"line": 2, "start": 6.8, "end": 9.0}]


def test_the_cli_and_the_mcp_server_take_no_room(tmp_path, capsys):
    from mcp.server.mcpserver.exceptions import ToolError
    import asyncio
    import mcp_server
    src = tmp_path / "t.json"
    src.write_text(json.dumps({"segments": CASES["both give"][0]}), "utf-8")
    out = tmp_path / "e.json"
    assert cli.main(["edit-lines", str(src), "--add-after", "0", "--out", str(out)]) == 1
    assert "set no_room to make-room (--no-room make-room)" in capsys.readouterr().err and not out.exists()
    assert cli.main(["--json", "edit-lines", str(src), "--add-after", "0", "--no-room", "make-room", "--out", str(out)]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["moved_lines"] == [{"line": 0, "start": 0.0, "end": 4.5}, {"line": 2, "start": 5.5, "end": 9.0}]
    assert cli.build_parser().parse_args(["edit-lines", "x"]).no_room == "refuse"
    call = lambda args: asyncio.run(mcp_server.server.call_tool("edit_lines", args))
    with pytest.raises(ToolError, match="no room for a new line after line 0"):
        call({"source": str(src), "add_after": 0, "out": str(tmp_path / "m.json")})
    call({"source": str(src), "add_after": 0, "no_room": "make-room", "out": str(tmp_path / "m.json")})
    assert _times(json.loads((tmp_path / "m.json").read_text("utf-8"))["segments"]) == \
        [("Ana", 0.0, 4.5), ("Ana", 4.5, 5.5), ("Bo", 5.5, 9.0)]


def test_make_room_on_a_job_transcript_is_saved_back_to_that_job(monkeypatch):
    merged = {"segments": [_seg("Ana", 0.0, 5.0), _seg("Bo", 5.0, 9.0)]}
    sent = []
    monkeypatch.setattr(actions, "_result", lambda source, project, file: (merged, "/api/result/j1"))
    monkeypatch.setattr(actions, "_api", lambda method, path, body=None, **kw: sent.append((method, path)))
    r = actions.edit_lines("j1", add_after=0, no_room="make-room")
    assert sent == [("PUT", "/api/result/j1")]
    assert r["added_line"] == 1 and [m["line"] for m in r["moved_lines"]] == [0, 2]
