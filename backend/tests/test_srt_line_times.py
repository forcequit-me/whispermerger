"""SRT writes a line at its own start and end: a line whose times were changed by hand, or moved by
edit_lines' make-room, has its words fitted to those times (words_in_line_times), so its subtitles
follow the line. A line nobody retimed comes out byte for byte as before, for every export option."""

import copy
import hashlib
import itertools
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.export import ExportOptions, export_times, to_json, to_srt, words_in_line_times
from app.main import create_app
from app.models import MergedOutput

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402


def _w(word, start, end):
    return {"word": word, "start": start, "end": end}


def _line(start, end, text="one two three", speaker="Ana", words=None, **kw):
    words = words if words is not None else [_w("one", 0.2, 1.0), _w("two", 1.1, 2.0), _w("three", 2.1, 4.95)]
    return {"speaker": speaker, "start": start, "end": end, "text": text, "words": words, "flags": [], **kw}


def _cues(merged: dict, **opts) -> list[tuple[str, str, str]]:
    o = ExportOptions(**opts)
    body = to_srt(export_times(MergedOutput.model_validate(merged), o), o)
    return [tuple(b.split("\n")[1].split(" --> ")) + (b.split("\n", 2)[2],) for b in body.strip().split("\n\n")]


def _times(merged: dict, **opts) -> list[tuple[str, str]]:
    return [(a, b) for a, b, _ in _cues(merged, **opts)]


def test_an_end_pulled_in_or_pushed_out_shows_in_the_srt():
    assert _times({"segments": [_line(0.2, 4.95)]}) == [("00:00:00,200", "00:00:04,950")]   # untouched
    assert _times({"segments": [_line(0.2, 4.0)]}) == [("00:00:00,200", "00:00:04,000")]
    assert _times({"segments": [_line(0.2, 6.0)]}) == [("00:00:00,200", "00:00:06,000")]


def test_a_start_moved_either_way_shows_in_the_srt():
    assert _times({"segments": [_line(0.0, 4.95)]}) == [("00:00:00,000", "00:00:04,950")]
    # later than its first word's end even: the word is squeezed in, not dropped
    assert _cues({"segments": [_line(1.5, 4.95)]}) == [("00:00:01,500", "00:00:04,950", "Ana: one two three")]


def test_a_line_split_into_several_subtitles_stays_inside_its_times_in_order():
    text = "this is a much longer line that will not fit on one subtitle and so it splits on word timing"
    words = [_w(t, 2.0 + 0.4 * i, 2.3 + 0.4 * i) for i, t in enumerate(text.split())]
    for start, end in ((2.0, 9.9), (3.0, 7.0), (1.0, 12.0), (2.5, 9.9)):
        cues = _times({"segments": [_line(start, end, text, words=words)]}, chars_per_line=20, max_lines=1,
                      min_duration=0.0)
        assert len(cues) > 3
        assert cues[0][0] == actions_tc(start) and cues[-1][1] == actions_tc(end)
        assert all(a <= b for a, b in cues) and all(cues[k][1] <= cues[k + 1][0] for k in range(len(cues) - 1))


def actions_tc(t):
    from app.export import _timecode
    return _timecode(t)


def test_padding_and_an_edited_text_go_on_top():
    assert _times({"segments": [_line(1.0, 4.0)]}, pad_seconds=0.25) == [("00:00:00,750", "00:00:04,250")]
    edited = _line(1.0, 4.0, text="one two four", flags=["edited"])
    for timing in ("align", "even", "whole"):
        assert _times({"segments": [edited]}, edited_timing=timing)[0][0] == "00:00:01,000", timing
        assert _times({"segments": [edited]}, edited_timing=timing)[-1][1] == "00:00:04,000", timing


def test_only_a_retimed_line_changes():
    merged = MergedOutput.model_validate({"segments": [_line(0.2, 4.95), _line(5.2, 9.0, words=[
        _w("a", 5.5, 6.0), _w("b", 6.1, 8.5)]), _line(10.0, 11.0, words=[])]})
    out = words_in_line_times(merged)
    assert out.segments[0] is merged.segments[0] and out.segments[2] is merged.segments[2]
    w = out.segments[1].words
    assert (w[0].start, w[-1].end) == (5.2, 9.0) and [x.word for x in w] == ["a", "b"]
    assert w[0].end <= w[1].start                              # each word keeps its place and share
    assert merged.segments[1].words[0].start == 5.5            # the transcript itself is left alone
    # the JSON export carries the fitted words too
    assert json.loads(to_json(export_times(merged, ExportOptions())))["segments"][1]["words"][0]["start"] == 5.2


def test_make_room_then_srt_has_no_overlapping_subtitles(tmp_path):
    words = lambda a, b: [_w("x", a, (a + b) / 2), _w("y", (a + b) / 2 + 0.05, b)]
    src = tmp_path / "t.json"
    src.write_text(json.dumps({"segments": [_line(0.0, 5.0, "x y", words=words(0.0, 5.0)),
                                            _line(5.0, 9.0, "x y", speaker="Bo", words=words(5.0, 9.0))]}), "utf-8")
    out = tmp_path / "e.json"
    actions.edit_lines(str(src), add_after=0, no_room="make-room", text="hm", out=str(out))
    edited = json.loads(out.read_text("utf-8"))
    cues = _times(edited)
    assert cues == [("00:00:00,000", "00:00:04,500"), ("00:00:04,500", "00:00:05,500"), ("00:00:05,500", "00:00:09,000")]
    # the same through the server, as the page's download and Export into a folder do
    r = TestClient(create_app()).post("/api/export?format=srt", json={"merged": edited, "options": {}, "filename": "t"})
    assert "00:00:00,000 --> 00:00:04,500" in r.text and "00:00:05,500 --> 00:00:09,000" in r.text


# Untouched lines only (each starts at its first word and ends at its last): a short line with safe cut
# times, a long one that splits, one whose text was edited (first word gone) and one rewritten, text
# beyond ASCII, a line with no words, and two speakers for the speaker label.
UNTOUCHED = {"segments": [
    _line(0.5, 2.0, "Olá, tudo bem?", words=[_w("Olá,", 0.5, 1.0), _w("tudo", 1.1, 1.5), _w("bem?", 1.6, 2.0)],
          safe_start=0.4, safe_end=2.1, flags=["unsafe_cut_end"]),
    _line(2.2, 10.1, "This is a much longer line that will not fit on one subtitle and so it splits on word timing",
          speaker="Bo", words=[_w(t, 2.2 + 0.4 * i, 2.5 + 0.4 * i) for i, t in enumerate(
              "This is a much longer line that will not fit on one subtitle and so it splits on word timing".split())],
          safe_start=2.1, safe_end=10.2),
    _line(10.0, 12.0, "said something else", words=[_w("I", 10.0, 10.2), _w("said", 10.3, 10.6),
                                                     _w("something", 10.7, 11.4), _w("else", 11.5, 12.0)],
          flags=["edited"], safe_start=9.9, safe_end=12.1),
    _line(12.5, 14.0, "I changed these words entirely, yes", speaker="Bo",
          words=[_w("Moved", 12.5, 13.4), _w("by", 13.5, 13.7), _w("hand", 13.8, 14.0)], flags=["edited"]),
    _line(15.0, 15.3, "(yeah) added line", words=[], flags=["edited"]),
    _line(15.4, 16.0, "ok", words=[_w("ok", 15.4, 16.0)], speaker="Bo")]}

GRID = dict(pad_seconds=[0.0, 0.25], safe_cut=[False, True], min_duration=[1.0, 2.5], chars_per_line=[42, 20],
            max_lines=[2, 1], edited_timing=["align", "whole", "even"], label_on_change=[False, True],
            apply_limits=[True, False])

# sha256 of the fixture's SRT for every combination in GRID, made with export.py as it was before
# words_in_line_times (git main at bc83cb6)
BEFORE = "996cd2ef31dc044a198a5338e97fb872a49f0ff2542678b9de3ae56f21b1da53"


def test_an_untouched_transcript_gives_the_same_srt_as_before_for_every_option():
    m = MergedOutput.model_validate(UNTOUCHED)
    h = hashlib.sha256()
    for v in itertools.product(*GRID.values()):
        o = ExportOptions(**dict(zip(GRID, v)))
        h.update(to_srt(export_times(m, o), o).encode("utf-8"))
    assert h.hexdigest() == BEFORE
