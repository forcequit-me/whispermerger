"""A line added after the last line stops at the end of the recording when its length is known (the
transcript's sources, or on the page the audio attached), and where there is no room before that end the
"When there's no room" setting applies as for any other line. The page's rule (addLineAfter in app.js,
run in Node) and edit_lines give the same lines."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"


def _seg(speaker, start, end):
    return {"speaker": speaker, "start": start, "end": end, "text": speaker.lower(), "words": [], "flags": []}


SRC = [{"filename": "a.mkv", "duration": 6.0, "tracks": []}, {"filename": "b.mkv", "duration": 4.0, "tracks": []}]

# name: (transcript, line to add after, no_room); the recording is 10 s long (two files joined)
CASES = {
    "room left": ({"segments": [_seg("Ana", 0.0, 5.0), _seg("Bo", 5.0, 7.0)], "sources": SRC}, 1, "refuse"),
    "stops at the end": ({"segments": [_seg("Ana", 0.0, 5.0), _seg("Bo", 5.0, 9.0)], "sources": SRC}, 1, "refuse"),
    "no room refused": ({"segments": [_seg("Ana", 0.0, 5.0), _seg("Bo", 5.0, 9.9)], "sources": SRC}, 1, "refuse"),
    "no room made": ({"segments": [_seg("Ana", 0.0, 5.0), _seg("Bo", 5.0, 9.9)], "sources": SRC}, 1, "make-room"),
    "ends past the end": ({"segments": [_seg("Ana", 0.0, 6.0), _seg("Bo", 6.0, 12.76)], "sources": SRC}, 1, "make-room"),
    "too short to give": ({"segments": [_seg("Ana", 0.0, 5.0), _seg("Bo", 9.0, 10.0)], "sources": SRC}, 1, "make-room"),
    "next line still first": ({"segments": [_seg("Ana", 0.0, 5.0), _seg("Bo", 6.0, 8.0)], "sources": SRC}, 0, "refuse"),
    "length unknown": ({"segments": [_seg("Ana", 0.0, 5.0), _seg("Bo", 5.0, 9.9)]}, 1, "refuse"),
}


def _backend(merged, after, no_room, tmp_path):
    src = tmp_path / "t.json"
    src.write_text(json.dumps(merged), "utf-8")
    out = tmp_path / "e.json"
    try:
        actions.edit_lines(str(src), add_after=after, no_room=no_room, out=str(out))
    except actions.ActionError as e:
        return {"refused": str(e)}
    return {"segments": json.loads(out.read_text("utf-8"))["segments"]}


def _page(cases, preview=None):
    """Each case through the page's own addLineAfter and recordingEnd, in Node (the code as it is in app.js)."""
    src = APP_JS.read_text("utf-8")
    code = src[src.index("const NEW_LINE_SECONDS"):src.index("// A refused add says why")]
    script = (f"const SAVED = {{}}; const CUT_FLAGS = ['unsafe_cut_start', 'unsafe_cut_end'];\n{code}\n"
              f"const CASES = {json.dumps(cases)}; const container = {{ _preview: {json.dumps(preview)} }};\n"
              "const out = {};\nfor (const [name, [merged, after, mode]] of Object.entries(CASES)) {\n"
              "  SAVED[NO_ROOM_KEY] = mode;\n"
              "  const r = addLineAfter(merged, after, merged.segments[after].speaker, recordingEnd(container, merged));\n"
              "  out[name] = typeof r === 'string' ? { refused: r } : { segments: merged.segments };\n}\n"
              "process.stdout.write(JSON.stringify(out));\n")
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(run.stdout)


def _times(segs):
    return [(s["speaker"], round(s["start"], 3), round(s["end"], 3)) for s in segs]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_page_and_edit_lines_add_the_same_line(tmp_path):
    page = _page(CASES)
    for name, (merged, after, no_room) in CASES.items():
        back = _backend(merged, after, no_room, tmp_path)
        assert ("refused" in page[name]) == ("refused" in back), name
        if "refused" not in back:
            assert _times(page[name]["segments"]) == _times(back["segments"]), name


def test_a_line_after_the_last_stops_at_the_recordings_end(tmp_path):
    t = lambda name: _times(_backend(*CASES[name], tmp_path)["segments"])
    assert t("room left")[-1] == ("Bo", 7.0, 9.0)                    # 2 seconds, as before
    assert t("stops at the end")[-1] == ("Bo", 9.0, 10.0)            # shorter: the recording ends at 10 s
    assert t("no room made") == [("Ana", 0.0, 5.0), ("Bo", 5.0, 9.0), ("Bo", 9.0, 10.0)]   # the line before gives it all
    # a last line already past the end (as in a real test) gives the time back too
    assert t("ends past the end") == [("Ana", 0.0, 6.0), ("Bo", 6.0, 9.0), ("Bo", 9.0, 10.0)]
    assert t("next line still first")[1] == ("Ana", 5.0, 6.0)        # a line that starts sooner still wins
    assert t("length unknown")[-1] == ("Bo", 9.9, 11.9)              # an .srt or a .json without sources: as before


def test_no_room_before_the_end_says_so(tmp_path):
    assert _backend(*CASES["no room refused"], tmp_path)["refused"] == (
        "no room for a new line after line 1: the recording ends less than 0.25 seconds after it would start "
        "(9.9 s); to add one anyway, set no_room to make-room (--no-room make-room) and the lines around it are moved apart")
    assert _backend(*CASES["too short to give"], tmp_path)["refused"].startswith(
        "no room for a new line after line 1, even with no_room make-room: the line before it is too short to "
        "open 1 second before the end of the recording")


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_page_says_so_and_prefers_the_attached_audio():
    page = _page({k: CASES[k] for k in ("no room refused", "too short to give")})
    assert page["no room refused"]["refused"].startswith(
        "No room for a new line here: this line ends less than 0.25 seconds before the end of the recording.")
    assert "before the end of the recording" in page["too short to give"]["refused"]
    # Edit Transcript with audio attached: that audio's length counts (here 8.5 s, not the sources' 10 s)
    page = _page({"room left": CASES["room left"]}, preview={"file_id": "x", "duration": 8.5})
    assert _times(page["room left"]["segments"])[-1] == ("Bo", 7.0, 8.5)


def test_a_job_transcript_knows_the_recordings_length(monkeypatch):
    merged = json.loads(json.dumps(CASES["stops at the end"][0]))
    monkeypatch.setattr(actions, "_result", lambda source, project, file: (merged, "/api/result/j1"))
    monkeypatch.setattr(actions, "_api", lambda method, path, body=None, **kw: None)
    actions.edit_lines("j1", add_after=1)
    assert _times(merged["segments"])[-1] == ("Bo", 9.0, 10.0)
