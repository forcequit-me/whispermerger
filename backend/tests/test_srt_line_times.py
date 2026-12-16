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


FOUR = [_w("one", 0.2, 1.0), _w("two", 1.1, 2.0), _w("three", 2.1, 3.0), _w("four", 3.1, 4.95)]


def _fit(start, end, words=FOUR):
    """The word times words_in_line_times gives a line of `words` retimed to start..end."""
    m = MergedOutput.model_validate({"segments": [_line(start, end, "one two three four", words=words)]})
    return [(x.start, x.end) for x in words_in_line_times(m).segments[0].words]


REAL = [(x["start"], x["end"]) for x in FOUR]


def test_a_moved_edge_moves_only_the_word_at_that_edge():
    assert _fit(0.2, 5.5) == REAL[:3] + [(3.1, 5.5)]             # end pushed out: only the last end
    assert _fit(0.2, 4.0) == REAL[:3] + [(3.1, 4.0)]             # end pulled into the last word
    assert _fit(0.0, 4.95) == [(0.0, 1.0)] + REAL[1:]            # start moved earlier: only the first start
    assert _fit(0.5, 4.95) == [(0.5, 1.0)] + REAL[1:]            # start moved into the first word
    assert _fit(0.0, 5.5) == [(0.0, 1.0)] + REAL[1:3] + [(3.1, 5.5)]
    # a word cut by the new edge whose start is not the line's first: words keep the line's order
    assert _fit(0.6, 4.95)[0] == (0.6, 1.0)


def _near(got, want):
    return len(got) == len(want) and all(abs(g - w) < 1e-9 for a, b in zip(got, want) for g, w in zip(a, b))


def test_a_stray_word_at_the_end_shares_with_the_last_word_that_fits():
    # the end pulled in past the whole last word: "three" (0.9 s) and "four" (1.85 s) share 2.1..3.05
    assert _near(_fit(0.2, 3.05), REAL[:2] + [(2.1, 2.1 + 0.95 * 0.9 / 2.75), (2.1 + 0.95 * 0.9 / 2.75, 3.05)])
    # past several: "two", "three" and "four" share 1.1..1.5; "one" keeps its real times
    t1, t2 = 1.1 + 0.4 * 0.9 / 3.65, 1.1 + 0.4 * 1.8 / 3.65
    assert _near(_fit(0.2, 1.5), REAL[:1] + [(1.1, t1), (t1, t2), (t2, 1.5)])


def test_a_stray_word_at_the_start_shares_with_the_first_word_that_fits():
    # the start moved past the whole first word: "one" (0.8 s) and "two" (0.9 s) share 1.05..2.0
    t = 1.05 + 0.95 * 0.8 / 1.7
    assert _near(_fit(1.05, 4.95), [(1.05, t), (t, 2.0)] + REAL[2:])


def test_strays_at_both_ends_leave_the_words_between_alone():
    words = [_w(t, 2.0 + 0.4 * i, 2.3 + 0.4 * i) for i, t in enumerate("a b c d e f".split())]   # 2.0 to 4.3
    real = [(x["start"], x["end"]) for x in words]
    fit = _fit(2.35, 3.95, words)            # "a" and "f" wholly outside
    assert fit[2:4] == real[2:4]             # "c" and "d": not reached
    assert _near(fit[:2], [(2.35, 2.525), (2.525, 2.7)])    # equal lengths share 2.35..2.7 equally
    assert _near(fit[4:], [(3.6, 3.775), (3.775, 3.95)])
    # only one word still fits ("two"), strays on both sides: the whole line is shared, in order
    fit = _fit(1.05, 2.05)
    lens, at = [0.8, 0.9, 0.9, 1.85], [1.05]
    for n in lens:
        at.append(at[-1] + 1.0 * n / sum(lens))
    assert _near(fit, list(zip(at, at[1:-1] + [2.05])))


def test_a_line_moved_wholly_off_its_words_fits_them_evenly():
    scale = 2.0 / 4.75
    even = [(6.0 + (a - 0.2) * scale, 6.0 + (b - 0.2) * scale) for a, b in REAL[:3]] + [(6.0 + 2.9 * scale, 8.0)]
    assert _near(_fit(6.0, 8.0), even)


def test_a_line_of_one_word():
    one = [_w("hi", 1.0, 2.0)]
    assert _fit(1.5, 3.0, one) == [(1.5, 3.0)]      # cut at the start, pushed out at the end
    assert _fit(0.5, 1.2, one) == [(0.5, 1.2)]
    assert _fit(2.5, 3.0, one) == [(2.5, 3.0)]      # wholly outside: the even fit
    assert _fit(0.0, 1.0, one) == [(0.0, 1.0)]


def test_random_lines_and_new_times_keep_every_promise():
    import random
    rnd = random.Random(7)
    for _ in range(4000):
        words, t = [], rnd.uniform(0, 5)
        for k in range(rnd.randint(1, 20)):
            t += rnd.choice([0.0, rnd.uniform(0, 0.5)])
            n = rnd.uniform(0.01, 1.0)
            words.append(_w(f"w{k}", t, t + n))
            t += n
        a, b = words[0]["start"], words[-1]["end"]
        pick = lambda: rnd.choice([a, b, rnd.uniform(a - 3, b + 3), rnd.uniform(a, b),
                                   rnd.choice(words)[rnd.choice(["start", "end"])]])
        lo, hi = sorted((pick(), pick()))
        m = MergedOutput.model_validate({"segments": [_line(lo, hi, words=words)]})
        out = words_in_line_times(m).segments[0]
        if (lo, hi) == (a, b):
            assert out is m.segments[0]
            continue
        fit = [(x.start, x.end) for x in out.words]
        real = [(x["start"], x["end"]) for x in words]
        assert [x.word for x in out.words] == [x["word"] for x in words]           # order kept
        assert fit[0][0] == lo and fit[-1][1] == hi                                # exact edges
        flat = [v for p in fit for v in p]
        assert all(flat[k] <= flat[k + 1] for k in range(len(flat) - 1))           # never backwards
        assert all(lo <= v <= hi for v in flat)                                    # never outside
        if hi > lo:
            assert all(e > s for s, e in fit), (real, lo, hi, fit)                 # every word gets time
        ins = [k for k, (s, e) in enumerate(real) if e > lo and s < hi]
        if len(ins) > 1:                                                           # not reached: exact
            f, l = ins[0], ins[-1]
            assert fit[f + 1:l] == real[f + 1:l]
            assert fit[f][1] == real[f][1] and fit[l][0] == real[l][0]


LONG_TEXT = "this is a much longer line that will not fit on one subtitle and so it splits on word timing"
LONG_WORDS = [_w(t, 2.0 + 0.4 * i, 2.3 + 0.4 * i) for i, t in enumerate(LONG_TEXT.split())]   # 2.0 to 9.9


def test_a_split_line_with_its_end_pushed_out_changes_only_its_last_subtitle():
    opts = dict(chars_per_line=20, max_lines=1, min_duration=0.0)
    before = _times({"segments": [_line(2.0, 9.9, LONG_TEXT, words=LONG_WORDS)]}, **opts)
    after = _times({"segments": [_line(2.0, 10.6, LONG_TEXT, words=LONG_WORDS)]}, **opts)
    assert len(before) > 3 and after[:-1] == before[:-1]
    assert after[-1] == (before[-1][0], "00:00:10,600")
    # pulled in, into its last word: again only the last subtitle's end
    pulled = _times({"segments": [_line(2.0, 9.8, LONG_TEXT, words=LONG_WORDS)]}, **opts)
    assert pulled[:-1] == before[:-1] and pulled[-1] == (before[-1][0], "00:00:09,800")


def test_a_json_exported_with_padding_or_safe_cut_opened_again():
    """Such a JSON has its line times moved out while its words kept their real times, so every line in
    it reads as retimed. Exported again, only the outer words reach out to the line's edges: the
    subtitles inside stay on word timing, and the edges sit where the padding (or safe cut) put them."""
    merged = MergedOutput.model_validate({"segments": [
        _line(2.0, 9.9, LONG_TEXT, words=LONG_WORDS, safe_start=1.9, safe_end=10.05)]})
    opts = dict(chars_per_line=20, max_lines=1, min_duration=0.0)
    plain = _times(merged.model_dump(), **opts)
    for first in ({"pad_seconds": 0.25}, {"safe_cut": True}):
        saved = to_json(export_times(merged, ExportOptions(**first)))
        again = _times(json.loads(saved), **opts)
        lo, hi = json.loads(saved)["segments"][0]["start"], json.loads(saved)["segments"][0]["end"]
        assert again[0][0] == actions_tc(lo) and again[-1][1] == actions_tc(hi), first
        assert [again[0][1]] + [c for cue in again[1:-1] for c in cue] + [again[-1][0]] == \
            [plain[0][1]] + [c for cue in plain[1:-1] for c in cue] + [plain[-1][0]], first
        # the same as exporting the original with that option, as far as the subtitles go
        assert again == _times(merged.model_dump(), **opts, **first), first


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
# beyond ASCII, a line with no words, and two speakers for the speaker label. No subtitle starts before
# one of the line before it, with any option (those that do: test_srt_time_order.py).
UNTOUCHED = {"segments": [
    _line(0.5, 2.0, "Olá, tudo bem?", words=[_w("Olá,", 0.5, 1.0), _w("tudo", 1.1, 1.5), _w("bem?", 1.6, 2.0)],
          safe_start=0.4, safe_end=2.1, flags=["unsafe_cut_end"]),
    _line(2.2, 2.5 + 0.38 * 19, "This is a much longer line that will not fit on one subtitle and so it splits on word timing",
          speaker="Bo", words=[_w(t, 2.2 + 0.38 * i, 2.5 + 0.38 * i) for i, t in enumerate(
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
# words_in_line_times (git main at bc83cb6), and again before subtitles were ordered by their own start
# (afeaa79)
BEFORE = "d5762682ea254afbda1200ac499d2295a95b0c88b1fdbbbd15f9e5a775264a96"


def test_an_untouched_transcript_gives_the_same_srt_as_before_for_every_option():
    m = MergedOutput.model_validate(UNTOUCHED)
    h = hashlib.sha256()
    for v in itertools.product(*GRID.values()):
        o = ExportOptions(**dict(zip(GRID, v)))
        h.update(to_srt(export_times(m, o), o).encode("utf-8"))
    assert h.hexdigest() == BEFORE
