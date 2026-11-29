"""Label Track keeps a sentence together across a short pause (2026-11-29), a tick box on by default.

Since one speaker's lines were kept from overlapping, a line is split wherever its speaker's regions have
unlabelled time between them. The speech detector leaves a breath out of its regions, so one sentence
became two lines. With `bridge_pauses`, a gap shorter than 1 s with no other region in it (another
speaker's, or one left unassigned) no longer splits a line; anything else still does. These tests stub
the transcription of the joined audio, in the style of test_label_track_lines.py. GPU-free."""

import numpy as np
import soundfile as sf

from app.diarize import transcribe_regions

SR = 16000


def _wav(tmp_path, seconds=40.0, sound=()):
    """A track of faint hiss, with loud noise over each (start, end) of `sound`."""
    rng = np.random.default_rng(0)
    x = rng.normal(0, 1e-4, int(seconds * SR)).astype(np.float32)
    for a, b in sound:
        x[int(a * SR):int(b * SR)] = rng.normal(0, 0.3, int(b * SR) - int(a * SR))
    wav = tmp_path / "t.wav"
    sf.write(str(wav), x, SR, subtype="FLOAT")
    return wav


def _seg(*words):
    return {"start": words[0][1], "end": words[-1][2], "text": " ".join(w for w, _, _ in words),
            "words": [{"word": w, "start": s, "end": e} for w, s, e in words]}


def _run(tmp_path, regions, segs_of, bridge=True, unassigned=None, sound=()):
    order = list(regions)
    seen = []

    def stub(clip):
        seen.append(clip)
        return {"segments": segs_of[order[len(seen) - 1]]}
    return transcribe_regions(str(_wav(tmp_path, sound=sound)), regions, stub,
                              bridge_pauses=bridge, unassigned=unassigned)


def _lines(m):
    return [(s.speaker, round(s.start, 3), round(s.end, 3), s.text) for s in m.segments]


# One sentence over two regions of A, 1-2 s and (2 + gap)-(3 + gap) s: two words in each.
SENTENCE = [_seg(("we", 0.2, 0.5), ("said", 0.6, 0.9), ("and", 1.1, 1.4), ("then", 1.5, 1.8))]


def test_a_pause_under_a_second_with_nobody_in_it_keeps_one_line(tmp_path):
    m = _run(tmp_path, {"A": [(1.0, 2.0), (2.5, 3.5)]}, {"A": SENTENCE})
    assert _lines(m) == [("A", 1.2, 3.3, "we said and then")]
    assert [(round(w.start, 3), round(w.end, 3)) for w in m.segments[0].words] == \
        [(1.2, 1.5), (1.6, 1.9), (2.6, 2.9), (3.0, 3.3)]                  # each word still in its region


def test_the_setting_off_splits_as_before(tmp_path):
    m = _run(tmp_path, {"A": [(1.0, 2.0), (2.5, 3.5)]}, {"A": SENTENCE}, bridge=False)
    assert _lines(m) == [("A", 1.2, 1.9, "we said"), ("A", 2.6, 3.3, "and then")]


def test_another_speaker_labelled_in_the_pause_still_splits(tmp_path):
    regions = {"A": [(1.0, 2.0), (2.5, 3.5)], "B": [(2.1, 2.4)]}
    m = _run(tmp_path, regions, {"A": SENTENCE, "B": [_seg(("mm", 0.05, 0.25))]})
    assert _lines(m) == [("A", 1.2, 1.9, "we said"), ("B", 2.15, 2.35, "mm"), ("A", 2.6, 3.3, "and then")]


def test_another_speaker_only_partly_in_the_pause_still_splits(tmp_path):
    regions = {"A": [(1.0, 2.0), (2.5, 3.5)], "B": [(2.3, 4.0)]}        # talk-over into A's next region
    m = _run(tmp_path, regions, {"A": SENTENCE, "B": [_seg(("right", 0.1, 0.5))]})
    assert [l for l in _lines(m) if l[0] == "A"] == [("A", 1.2, 1.9, "we said"), ("A", 2.6, 3.3, "and then")]


def test_a_region_that_only_touches_the_pause_does_not_split(tmp_path):
    # B's region ends where A's first region ends (talk-over inside A's region), not in the pause.
    regions = {"A": [(1.0, 2.0), (2.5, 3.5)], "B": [(1.5, 2.0)]}
    m = _run(tmp_path, regions, {"A": SENTENCE, "B": [_seg(("yes", 0.1, 0.4))]})
    assert [l for l in _lines(m) if l[0] == "A"] == [("A", 1.2, 3.3, "we said and then")]


def test_an_unassigned_region_in_the_pause_splits(tmp_path):
    m = _run(tmp_path, {"A": [(1.0, 2.0), (2.5, 3.5)]}, {"A": SENTENCE}, unassigned=[(2.0, 2.5)])
    assert _lines(m) == [("A", 1.2, 1.9, "we said"), ("A", 2.6, 3.3, "and then")]


def test_an_unassigned_region_elsewhere_does_not(tmp_path):
    m = _run(tmp_path, {"A": [(1.0, 2.0), (2.5, 3.5)]}, {"A": SENTENCE}, unassigned=[(5.0, 6.0)])
    assert _lines(m) == [("A", 1.2, 3.3, "we said and then")]


def test_a_pause_of_one_second_or_more_splits(tmp_path):
    for gap in (1.0, 1.5):
        m = _run(tmp_path, {"A": [(1.0, 2.0), (2.0 + gap, 3.0 + gap)]}, {"A": SENTENCE})
        assert [l[3] for l in _lines(m)] == ["we said", "and then"], gap
    m = _run(tmp_path, {"A": [(1.0, 2.0), (2.99, 3.99)]}, {"A": SENTENCE})   # just under 1 s
    assert [l[3] for l in _lines(m)] == ["we said and then"]


def test_several_short_pauses_in_a_row_make_one_line_and_a_long_one_still_cuts(tmp_path):
    # Five regions of 1 s; pauses 0.4, 0.3, 0.9 s, then 2 s; one line of the joined audio over all five.
    regions = {"A": [(1.0, 2.0), (2.4, 3.4), (3.7, 4.7), (5.6, 6.6), (8.6, 9.6)]}
    words = [(f"w{k}", k * 0.5 + 0.1, k * 0.5 + 0.4) for k in range(10)]
    m = _run(tmp_path, regions, {"A": [_seg(*words)]})
    assert [(l[1], l[2], l[3]) for l in _lines(m)] == [(1.1, 6.5, "w0 w1 w2 w3 w4 w5 w6 w7"), (8.7, 9.5, "w8 w9")]


def test_a_bridged_line_s_cut_times_are_judged_at_its_own_ends(tmp_path):
    # Sound over A's words; silence before the first region and in the pause; after the second region the
    # sound runs on (someone else, unlabelled), so the end can't be cut in silence.
    regions = {"A": [(1.0, 2.0), (2.5, 3.5)]}
    sound = [(1.15, 1.95), (2.55, 6.0)]
    on = _run(tmp_path, regions, {"A": SENTENCE}, sound=sound).segments
    off = _run(tmp_path, regions, {"A": SENTENCE}, bridge=False, sound=sound).segments
    assert len(on) == 1 and len(off) == 2
    assert on[0].safe_start == off[0].safe_start < on[0].start                # moved out into the silence
    assert on[0].safe_end == off[1].safe_end == on[0].end                     # sound runs on: stays put
    assert "unsafe_cut_start" not in on[0].flags and "unsafe_cut_end" in on[0].flags
    assert ("unsafe_cut_end" in off[1].flags) and "unsafe_cut_start" not in off[0].flags
    # the pause in the middle is not an end: off, the first line's end moved into it; on, nothing is there
    assert off[0].safe_end > off[0].end


# --- the overlap fix's guarantees still hold with the setting on --------------------------------

def _same_speaker_overlaps(m):
    by = {}
    for s in sorted(m.segments, key=lambda s: (s.start, s.end)):
        by.setdefault(s.speaker, []).append(s)
    return [(a.end, b.start) for ls in by.values() for a, b in zip(ls, ls[1:]) if a.end > b.start + 1e-9]


def _spans_a_gap_it_may_not(m, regions, others):
    """Lines spanning unlabelled time other than a pause under 1 s with no other region in it."""
    bad = []
    for s in m.segments:
        regs = sorted(regions[s.speaker])
        for (a0, a1), (b0, b1) in zip(regs, regs[1:]):
            gap = (a1, b0)
            if gap[1] - gap[0] > 1e-6 and s.start < gap[1] - 1e-6 and s.end > gap[0] + 1e-6:
                if gap[1] - gap[0] >= 1.0 - 1e-6 or any(x < gap[1] and y > gap[0] for x, y in others(s.speaker)):
                    bad.append((s.start, s.end, gap))
    return bad


def test_every_guarantee_holds_with_the_setting_on(tmp_path):
    # 30 regions of 0.7 s; the gaps between them alternate 0.3 s and 1.3 s, and B is labelled in every
    # fourth short one. Whisper's stretches of 2.0 s meet back to back; each last word runs 20 ms on.
    starts, t = [], 1.0
    for k in range(30):
        starts.append(t)
        t += 0.7 + (0.3 if k % 2 == 0 else 1.3)
    a_regions = [(s, s + 0.7) for s in starts]
    b_regions = [(starts[k] + 0.75, starts[k] + 0.95) for k in range(0, 29, 8)]
    regions = {"A": a_regions, "B": b_regions}
    segs, n = [], 0
    for c in range(10):
        t0 = 2.0 * c
        words = [(f"w{n + i}", t0 + 0.25 * i + 0.02, t0 + 0.25 * i + 0.22) for i in range(8)]
        words[-1] = (words[-1][0], words[-1][1], t0 + 2.02)
        n += len(words)
        segs.append(_seg(*words))
    m = _run(tmp_path, regions, {"A": segs, "B": [_seg(("b", 0.05, 0.15))]})
    a = [s for s in m.segments if s.speaker == "A"]
    assert _same_speaker_overlaps(m) == []
    assert _spans_a_gap_it_may_not(m, regions, lambda spk: regions["B" if spk == "A" else "A"]) == []
    assert " ".join(s.text for s in a).split() == [f"w{i}" for i in range(n)]       # none lost or doubled
    assert [w.word for s in a for w in s.words] == [f"w{i}" for i in range(n)]
    for s in a:
        assert all(s.start <= w.start <= w.end <= s.end for w in s.words)
        assert all(any(r0 - 1e-6 <= w.start and w.end <= r1 + 1e-6 for r0, r1 in a_regions) for w in s.words)
        assert s.start == s.words[0].start and s.end == s.words[-1].end              # edges at word edges
    off = _run(tmp_path, regions, {"A": segs, "B": [_seg(("b", 0.05, 0.15))]}, bridge=False)
    assert len([s for s in off.segments if s.speaker == "A"]) > len(a)               # some pauses were kept
    assert [w.word for s in off.segments if s.speaker == "A" for w in s.words] == [f"w{i}" for i in range(n)]
