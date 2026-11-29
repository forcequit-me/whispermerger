"""Label Track's lines (2026-11-29): one speaker's lines never overlap, every line lies inside the
regions its words were spoken in, and no line spans a stretch where its speaker wasn't labelled.

The fault, as found on a real recording: Label Track joins a speaker's regions into one audio with no
pauses at the seams. The word timing can end a line up to one frame (20 ms) after the stretch Whisper
heard, so where two stretches meet a line ran 20 ms into the next; and a word or line timed across a
seam was mapped across the whole stretch between the two regions, over the next line too when the seam
fell inside those 20 ms. These tests stub the transcription of the joined audio. GPU-free."""

import numpy as np
import soundfile as sf

from app.diarize import _split_text, transcribe_regions

SR = 16000


def _wav(tmp_path, seconds=40.0):
    wav = tmp_path / "t.wav"
    sf.write(str(wav), np.zeros(int(seconds * SR), dtype=np.float32), SR, subtype="PCM_16")
    return wav


def _seg(*words):
    """A line of the joined audio from (word, start, end), as the word timing gives it."""
    return {"start": words[0][1], "end": words[-1][2], "text": " ".join(w for w, _, _ in words),
            "words": [{"word": w, "start": s, "end": e} for w, s, e in words]}


def _run(tmp_path, regions, segs_of):
    """transcribe_regions with `segs_of[speaker]` as the word timing of that speaker's joined audio."""
    order = list(regions)
    seen = []

    def stub(_clip):
        seen.append(_clip)
        return {"segments": segs_of[order[len(seen) - 1]]}
    return transcribe_regions(str(_wav(tmp_path)), regions, stub)


def _lines(m):
    return [(s.speaker, round(s.start, 3), round(s.end, 3), s.text) for s in m.segments]


def _same_speaker_overlaps(m):
    by = {}
    for s in sorted(m.segments, key=lambda s: (s.start, s.end)):
        by.setdefault(s.speaker, []).append(s)
    return [(a.end, b.start) for ls in by.values() for a, b in zip(ls, ls[1:]) if a.end > b.start + 1e-9]


def _outside_its_regions(m, regions):
    """Lines whose start and end don't both lie in one stretch of their speaker's regions (touching
    regions make one stretch)."""
    bad = []
    for s in m.segments:
        stretches = []
        for a, b in sorted(regions[s.speaker]):
            if stretches and a <= stretches[-1][1] + 1e-6:
                stretches[-1][1] = max(stretches[-1][1], b)
            else:
                stretches.append([a, b])
        if not any(a - 1e-6 <= s.start and s.end <= b + 1e-6 for a, b in stretches):
            bad.append((s.start, s.end))
    return bad


# --- the reproduction ----------------------------------------------------------------------

def test_a_line_that_runs_20_ms_into_the_next_is_cut_at_its_start(tmp_path):
    # One region; Whisper heard [0, 1.0] and [1.0, 2.0] back to back, and the word timing ended the
    # first line one frame late (1.02).
    segs = [_seg(("so", 0.1, 0.5), ("then", 0.55, 1.02)), _seg(("we", 1.0, 1.4), ("went.", 1.45, 1.9))]
    m = _run(tmp_path, {"A": [(5.0, 8.0)]}, {"A": segs})
    assert _lines(m) == [("A", 5.1, 6.0, "so then"), ("A", 6.0, 6.9, "we went.")]
    assert _same_speaker_overlaps(m) == []
    assert m.segments[0].words[-1].end == 6.0


def test_a_seam_inside_those_20_ms_no_longer_makes_a_long_overlap(tmp_path):
    # Regions 1-2 s and 10-11 s: the seam sits at 1.0 s of the joined audio. The first line ends at 1.01,
    # just past the seam (mapped to 10.01 s before), the second starts at 0.99 (1.99 s): an 8 s overlap.
    segs = [_seg(("one", 0.2, 0.6), ("two", 0.6, 1.01)), _seg(("three", 0.99, 1.5))]
    m = _run(tmp_path, {"A": [(1.0, 2.0), (10.0, 11.0)]}, {"A": segs})
    assert _same_speaker_overlaps(m) == []
    assert _lines(m) == [("A", 1.2, 1.99, "one two"), ("A", 10.0, 10.5, "three")]


def test_a_word_across_a_seam_lies_in_the_region_that_holds_most_of_it(tmp_path):
    segs = [_seg(("long", 0.9, 1.3), ("word", 1.35, 1.6))]
    m = _run(tmp_path, {"A": [(1.0, 2.0), (10.0, 11.0)]}, {"A": segs})
    assert _lines(m) == [("A", 10.0, 10.6, "long word")]               # was 1.9 to 10.6: across the gap
    assert [(w.start, w.end) for w in m.segments[0].words] == [(10.0, 10.3), (10.35, 10.6)]


def test_a_line_spoken_across_two_regions_is_split_at_the_stretch_between_them(tmp_path):
    segs = [_seg(("we", 0.2, 0.5), ("said,", 0.6, 0.9), ("and", 1.1, 1.4), ("then", 1.5, 1.8))]
    m = _run(tmp_path, {"A": [(1.0, 2.0), (10.0, 11.0)]}, {"A": segs})
    assert _lines(m) == [("A", 1.2, 1.9, "we said,"), ("A", 10.1, 10.8, "and then")]
    assert sum(len(s.words) for s in m.segments) == 4


def test_touching_regions_are_one_stretch_and_dont_split_a_line(tmp_path):
    segs = [_seg(("we", 0.2, 0.5), ("said,", 0.6, 0.9), ("and", 1.1, 1.4), ("then", 1.5, 1.8))]
    m = _run(tmp_path, {"A": [(1.0, 2.0), (2.0, 3.0)]}, {"A": segs})
    assert _lines(m) == [("A", 1.2, 2.8, "we said, and then")]


def test_a_speaker_never_spans_the_other_speakers_turn_but_two_speakers_may_overlap(tmp_path):
    regions = {"A": [(1.0, 3.0), (5.0, 7.0)], "B": [(2.5, 5.0)]}
    a = [_seg(("I", 0.5, 0.7), ("think", 0.8, 1.98), ("so,", 2.0, 2.2), ("yes.", 2.3, 2.6))]
    b = [_seg(("Right.", 0.2, 1.0))]
    m = _run(tmp_path, regions, {"A": a, "B": b})
    assert _lines(m) == [("A", 1.5, 2.98, "I think"), ("B", 2.7, 3.5, "Right."), ("A", 5.0, 5.6, "so, yes.")]
    assert _same_speaker_overlaps(m) == [] and _outside_its_regions(m, regions) == []
    assert "overlap" not in m.segments[1].flags or m.segments[1].start < m.segments[0].end


def test_overlapping_regions_of_one_speaker_are_transcribed_once(tmp_path):
    lengths = []

    def stub(clip):
        lengths.append(round(sf.info(clip).duration, 3))
        return {"segments": [_seg(("hello", 0.5, 1.0)), _seg(("again", 2.5, 2.9))]}
    m = transcribe_regions(str(_wav(tmp_path)), {"A": [(1.0, 3.0), (2.0, 4.0)]}, stub)
    assert lengths == [3.0]                                           # 1-4 s once, not 2 s of it twice
    assert _lines(m) == [("A", 1.5, 2.0, "hello"), ("A", 3.5, 3.9, "again")]


# --- the wanted properties on a longer made-up run --------------------------------------------

def test_many_back_to_back_stretches_and_seams_keep_every_property_and_all_the_text(tmp_path):
    # 30 regions of 0.7 s with 0.3 s between, one speaker; Whisper's stretches of 2.0 s meet back to back,
    # each with words every 0.25 s and a last word that runs one frame (20 ms) on.
    regions = {"A": [(1.0 + k, 1.7 + k) for k in range(30)]}
    segs, n = [], 0
    for c in range(10):
        t0 = 2.0 * c
        words = [(f"w{n + i}", t0 + 0.25 * i + 0.02, t0 + 0.25 * i + 0.22) for i in range(8)]
        words[-1] = (words[-1][0], words[-1][1], t0 + 2.02)
        n += len(words)
        segs.append(_seg(*words))
    m = _run(tmp_path, regions, {"A": segs})
    assert _same_speaker_overlaps(m) == [] and _outside_its_regions(m, regions) == []
    assert " ".join(s.text for s in m.segments).split() == [f"w{i}" for i in range(n)]   # none lost or doubled
    assert [w.word for s in m.segments for w in s.words] == [f"w{i}" for i in range(n)]
    for s in m.segments:
        assert all(s.start <= w.start <= w.end <= s.end for w in s.words)


def test_split_text_keeps_the_text_as_written():
    runs = [[{"word": "Hello,"}, {"word": "there."}], [{"word": "How"}, {"word": "are"}, {"word": "you?"}]]
    assert _split_text(" Hello,  there. How are you?", runs) == ["Hello,  there.", "How are you?"]
    assert _split_text("changed text", runs) == ["Hello, there.", "How are you?"]   # words not found: joined
    assert _split_text("今日は晴れ", [[{"word": "今日"}, {"word": "は"}], [{"word": "晴れ"}]]) == ["今日は", "晴れ"]


def test_an_untimed_word_keeps_its_text_in_its_part(tmp_path):
    segs = [{"start": 0.2, "end": 1.8, "text": "we said 5 and then",
             "words": [{"word": "we", "start": 0.2, "end": 0.5}, {"word": "said", "start": 0.6, "end": 0.9},
                       {"word": "5"}, {"word": "and", "start": 1.1, "end": 1.4}, {"word": "then", "start": 1.5, "end": 1.8}]}]
    m = _run(tmp_path, {"A": [(1.0, 2.0), (10.0, 11.0)]}, {"A": segs})
    assert [s.text for s in m.segments] == ["we said 5", "and then"]
