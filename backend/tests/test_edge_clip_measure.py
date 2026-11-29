"""edge_clip_measure.py's arithmetic: levels, silence, cuts, neighbours, summaries. GPU-free."""

import numpy as np
import pytest

import edge_clip_measure as m


def _track(pattern: str) -> m.Track:
    """A track from a string, one character per 10 ms frame: '.' silence, '#' sound."""
    db = np.array([-80.0 if c == "." else -20.0 for c in pattern])
    return m.Track.from_db(db, threshold=-60.0)


def test_frame_db_reads_level_per_10_ms_and_digital_silence_as_minus_120():
    x = np.concatenate([np.zeros(1600), 0.5 * np.ones(1600)])
    db = m.frame_db(x)
    assert len(db) == 20
    assert db[:10] == pytest.approx(-120.0)
    assert db[10:] == pytest.approx(20 * np.log10(0.5))


def test_quiet_threshold_ignores_digital_silence_and_takes_the_higher_rule():
    db = np.concatenate([np.full(500, -120.0), np.full(100, -70.0), np.full(400, -20.0)])
    thr, floor, loud = m.quiet_threshold(db)
    assert floor == pytest.approx(-70.0)
    assert loud == pytest.approx(-20.0)
    assert thr == pytest.approx(max(-70 + m.FLOOR_MARGIN_DB, -20 - m.RANGE_DB))
    # a noisy floor close to the speech: the floor rule wins
    assert m.quiet_threshold(np.concatenate([np.full(100, -45.0), np.full(400, -20.0)]))[0] == pytest.approx(-39.0)


def test_silence_needs_a_run_of_quiet_frames_at_least_min_long():
    quiet = np.array([1, 1, 1, 0, 1, 1, 1, 1, 1, 0], dtype=bool)
    assert m.silence_mask(quiet, 5).tolist() == [False] * 4 + [True] * 5 + [False]


def test_cut_is_the_sound_between_an_edge_and_the_silence_outside_it():
    t = _track("." * 10 + "#" * 20 + "." * 10)       # sound from 0.10 to 0.30 s
    assert t.cut(0.10, "start") == 0.0                 # on the onset
    assert t.cut(0.05, "start") == 0.0                 # in the silence before
    assert t.cut(0.15, "start") == pytest.approx(0.05)  # 50 ms of the sound left out before it
    assert t.cut(0.30, "end") == 0.0
    assert t.cut(0.22, "end") == pytest.approx(0.08)
    assert t.slack(0.05, "start") == pytest.approx(0.05)
    assert t.slack(0.34, "end") == pytest.approx(0.04)


def test_a_short_dip_is_not_silence_and_no_silence_within_reach_reads_none():
    t = _track("." * 10 + "#" * 10 + ".." + "#" * 10 + "." * 10)   # a 20 ms dip inside the sound
    assert t.cut(0.25, "start") == pytest.approx(0.15)               # the dip doesn't count
    long = _track("." * 10 + "#" * int(m.SEARCH / m.HOP + 50))
    assert long.cut(0.10 + m.SEARCH + 0.3, "start") is None


def _items(*spans, kind="line", track=0):
    return [{"kind": kind, "track": track, "speaker": str(track), "start": s, "end": e, "text": ""} for s, e in spans]


def test_an_edge_whose_silence_lies_past_the_neighbours_middle_is_connected():
    # two words with no silence between them: the second's start finds silence only before the first
    t = _track("." * 10 + "#" * 40 + "." * 10)
    rows = m.measure(_items((0.10, 0.30), (0.30, 0.50), kind="word"), {0: t})
    second_start = rows[2]
    assert second_start["connected"] and m.bucket(second_start) == "connected"
    assert m.bucket(rows[0]) == "silence"


def test_moving_an_edge_out_reports_crossing_the_own_neighbour_and_landing_in_another_speaker():
    t0 = _track("." * 10 + "#" * 40 + "." * 10)      # sound 0.10 - 0.50
    t1 = _track("." * 60)
    items = _items((0.0, 0.12), (0.20, 0.45)) + _items((0.05, 0.15), track=1)
    rows = m.measure(items, {0: t0, 1: t1})
    start = rows[2]                                   # second line's start: 100 ms of sound before it
    assert start["cut"] == pytest.approx(0.10)
    assert start["crosses_own"]                       # back to 0.10 crosses the first line's end, 0.12
    assert start["into_other"]                        # 0.10 lies inside the other track's line
    assert not start["connected"]                     # 0.10 is past the first line's middle, 0.06


def test_a_bleed_copy_on_the_other_track_is_not_a_speaker_to_steer_clear_of():
    t0 = _track("." * 10 + "#" * 20 + "." * 30)
    t1 = _track("." * 60)
    items = _items((0.15, 0.30)) + [dict(_items((0.05, 0.25), track=1)[0], bleed=True)]
    assert not m.measure(items, {0: t0, 1: t1})[0]["into_other"]


def test_summarise_shares_and_limits():
    rows = [{"cut": c, "slack": 0.03, "connected": con, "crosses_own": False, "into_other": False}
            for c, con in [(0.0, False), (0.01, False), (0.04, False), (0.08, False), (0.25, False), (None, True)]]
    s = m.summarise(rows)
    assert s["edges"] == 6
    assert s["inside"] == 3 and s["inside_pct"] == pytest.approx(50.0)   # 40, 80 and 250 ms
    assert s["over50_pct"] == pytest.approx(100 * 2 / 6)
    assert s["connected_pct"] == pytest.approx(100 / 6)
    assert s["cut_median"] == pytest.approx(80.0) and s["cut_max"] == pytest.approx(250.0)
    assert s["fit0.1"] == pytest.approx(100 * 2 / 3) and s["fit0.3"] == pytest.approx(100.0)
    assert s["slack_median"] == pytest.approx(30.0)


def test_agreement_counts_edges_judged_alike():
    r = lambda c: {"cut": c, "connected": c is None}
    s = m.agreement([r(0.0), r(0.05), r(0.05), r(None)], [r(0.0), r(0.06), r(0.0), r(None)])
    assert s["agree_pct"] == pytest.approx(75.0)
    assert (s["both"], s["measured_only"], s["truth_only"]) == (1, 1, 0)
    assert s["cut_diff_median"] == pytest.approx(10.0)


@pytest.mark.parametrize("word,side,cls", [("Should", "start", "fricative/h"), ("house", "start", "fricative/h"),
                                           ("apple", "start", "vowel"), ("tomato", "start", "stop"),
                                           ("money", "start", "other"), ("drinks.", "end", "fricative"),
                                           ("tomato,", "end", "vowel"), ("the", "end", "vowel"),
                                           ("make", "end", "stop"), ("garden", "end", "other")])
def test_sound_class_from_spelling(word, side, cls):
    assert m.sound_class(word, side) == cls


def test_safe_report_counts_moves_fixes_and_why_an_edge_stayed():
    t = _track("." * 50 + "#" * 100 + "." * 10 + "#" * 100 + "." * 50)   # sounds 0.5-1.5 and 1.6-2.6
    seg = lambda s, e, ss, se: {"speaker": "A", "start": s, "end": e, "safe_start": ss, "safe_end": se, "flags": []}
    tr = {"sources": [{"tracks": [{"speaker": "A", "track_index": 0}]}],
          "segments": [seg(0.6, 1.45, 0.5, 1.45), seg(1.52, 2.3, 1.52, 2.3)]}
    r = m.safe_report(tr, {0: t})
    assert r["lines"] == 2 and r["start"]["moved"] == [pytest.approx(100.0)]
    assert (r["start"]["inside"], r["start"]["fixed"]) == (1, 1)     # 1.52 is in silence already
    # 1.45's silence (1.5) lies past the middle of the gap to 1.52; 2.3's is 0.3 s away
    assert (r["end"]["inside"], r["end"]["own neighbour"], r["end"]["no silence within reach"]) == (2, 1, 1)
    assert (r["touch"], r["overlap"], r["into_other"]) == (0, 0, 0)


def test_safe_report_checks_the_unsafe_cut_marks_against_the_edges_still_in_sound():
    t = _track("." * 50 + "#" * 100 + "." * 10 + "#" * 100 + "." * 50)   # sounds 0.5-1.5 and 1.6-2.6
    seg = lambda s, e, ss, se, flags: {"speaker": "A", "start": s, "end": e, "safe_start": ss, "safe_end": se,
                                       "flags": flags}
    tr = {"sources": [{"tracks": [{"speaker": "A", "track_index": 0}]}],
          "segments": [seg(0.6, 1.45, 0.5, 1.45, ["unsafe_cut_end"]),        # right
                       seg(1.52, 2.3, 1.52, 2.3, ["unsafe_cut_start"])]}     # start in silence, end not marked
    r = m.safe_report(tr, {0: t})
    assert [r["start"][k] for k in ("marked", "marked inside", "inside not marked", "marked in silence")] == [1, 0, 0, 1]
    assert [r["end"][k] for k in ("marked", "marked inside", "inside not marked", "marked in silence")] == [1, 1, 1, 0]


def test_region_report_counts_touching_and_overlapping_neighbours():
    r = m.region_report({"0": [[0.0, 1.0], [1.0, 2.0], [1.9, 3.0], [4.0, 5.0]]})
    assert r["0"] == {"regions": 4, "length": 4.1, "touch": 1, "overlap": 1}
