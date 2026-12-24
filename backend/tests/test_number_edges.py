"""Lines that start or end on a number (#40 follow-up): the word-timing model squeezes a number such as
"$4,000" into a few frames, so such a line ended before the number was said. Now its edge moves out to
the silence around the number, never past the same speaker's neighbouring line. The rule, merge, the
pipelines, the cache, Label Track, the safe cut times and marks, SRT and the word-timing-off run. GPU-free."""

import subprocess
from pathlib import Path

import pytest
import soundfile as sf

from app.cache import Cache, cache_key
from app.diarize import transcribe_regions
from app.export import ExportOptions, to_srt
from app.merge import UNSAFE_CUT, merge, number_edge
from app.models import InputSource, Track
from app.pipeline import PreparedSource, run_merge_pipeline, run_per_file_pipeline
from app.silence import NUMBER_REACH
from tests.test_safe_cut import _sil, _tone_track

SR = 16000
START, END = UNSAFE_CUT["start"], UNSAFE_CUT["end"]


def _line(*words):
    """A WhisperX line from (word, start, end)."""
    return {"start": words[0][1], "end": words[-1][2], "text": " ".join(w for w, _, _ in words),
            "words": [{"word": w, "start": s, "end": e} for w, s, e in words]}


def _merge(lines_per_track, sil, labels=None):
    hook = lambda i, x, side: sil.safe_time(x, side, NUMBER_REACH)
    return merge([{"segments": ls} for ls in lines_per_track], labels or [f"S{k}" for k in range(len(lines_per_track))],
                 silence_fn=lambda i, x, side: sil.safe_time(x, side),
                 sound_fn=lambda i, x, side: sil.in_sound(x, side), sound_end_fn=hook)


def _times(m):
    return [(s.speaker, round(s.start, 3), round(s.end, 3), round(s.words[0].start, 3), round(s.words[-1].end, 3))
            for s in m.segments]


def test_which_words_count_as_a_number_at_an_edge():
    for word, start, end in (("$4,000.", True, True), ("10%", True, True), ("2026,", True, True),
                             ("'90s", True, False), ("4th", True, False), ("2K.", True, False),
                             ("COVID-19.", False, True), ("U.S.", False, False), ("dollars.", False, False),
                             ("(5)", True, True), (".", False, False), ("—", False, False)):
        assert (number_edge(word, "start"), number_edge(word, "end")) == (start, end), word


def test_a_vowel_sign_a_full_stop_and_a_music_note_are_no_number():
    """The last sign of many Hindi words is a mark on a letter, which isalpha() doesn't take for a letter:
    lines ending on one ran on to the next silence, up to 1.5 s."""
    for word in ("नमस्ते", "की", "में", "है।", "॥है॥", "ที่", "ভালো", "مرحبًا", "♪", "♪la", "la♪",
                 "حالك؟", "ہیں۔", "。", "す。", "吗？", "「はい」", "（笑）"):
        assert not number_edge(word, "start") and not number_edge(word, "end"), word
    assert number_edge("♪10♪", "end") and number_edge("१०।", "end")       # numbers stay numbers, Hindi digits too
    sil = _sil("." * 50 + "#" * 150 + "." * 100)                    # sound 0.50 to 2.00 s
    assert number_edge("100。", "end") and number_edge("٪", "end")
    for word in ("की", "है।", "♪", "حالك؟", "す。", "。"):
        assert _times(_merge([[_line(("यह", 0.6, 1.0), (word, 1.0, 1.2))]], sil)) == [("S0", 0.6, 1.2, 0.6, 1.2)], word


def test_a_line_ending_on_a_number_ends_where_its_sound_ends():
    sil = _sil("." * 50 + "#" * 150 + "." * 100)                    # sound 0.50 to 2.00 s
    m = _merge([[_line(("about", 0.6, 1.0), ("$4,000.", 1.0, 1.2))]], sil)
    assert _times(m) == [("S0", 0.6, 2.0, 0.6, 2.0)]                 # the number's word moves with it
    seg = m.segments[0]
    assert (seg.safe_start, seg.safe_end) == (0.5, 2.0)              # the safe cut time follows
    assert END not in seg.flags                                      # and the end is no longer marked


def test_a_line_starting_on_a_number_starts_where_its_sound_starts():
    sil = _sil("." * 50 + "#" * 150 + "." * 100)
    m = _merge([[_line(("20", 1.1, 1.2), ("people", 1.25, 1.6), ("came", 1.65, 1.9))]], sil)
    assert _times(m) == [("S0", 0.5, 1.9, 0.5, 1.9)]
    assert START not in m.segments[0].flags and m.segments[0].safe_start == 0.5


def test_both_edges_and_a_number_inside_a_line():
    sil = _sil("." * 50 + "#" * 150 + "." * 100)
    both = _merge([[_line(("$5", 1.0, 1.1), ("or", 1.15, 1.3), ("$6.", 1.3, 1.4))]], sil)
    assert _times(both) == [("S0", 0.5, 2.0, 0.5, 2.0)]
    inner = _merge([[_line(("it", 0.6, 0.7), ("was", 0.75, 0.9), ("4,000", 0.9, 1.0), ("dollars.", 1.0, 1.7))]], sil)
    assert _times(inner) == [("S0", 0.6, 1.7, 0.6, 1.7)]             # a number inside keeps its time
    assert [(w.start, w.end) for w in inner.segments[0].words][2] == (0.9, 1.0)


def test_never_past_the_same_speakers_next_line_but_another_speaker_doesnt_stop_it():
    sil = _sil("." * 50 + "#" * 150 + "." * 100)
    a = [_line(("costs", 0.6, 1.0), ("$4,000.", 1.0, 1.2)), _line(("then", 1.6, 1.9))]
    m = _merge([a], sil)
    assert _times(m)[0] == ("S0", 0.6, 1.6, 0.6, 1.6)                # meets the next line, no overlap
    m = _merge([a[:1], [_line(("then", 1.6, 1.9))]], sil)            # the next line is someone else's
    assert _times(m)[0] == ("S0", 0.6, 2.0, 0.6, 2.0)
    starts = [_line(("ok", 0.6, 0.9)), _line(("20", 1.2, 1.3), ("more.", 1.3, 1.6))]
    assert _times(_merge([starts], sil))[1] == ("S0", 0.9, 1.6, 0.9, 1.6)   # back to the last line's end


def test_no_silence_within_reach_or_a_line_already_in_silence_stays():
    long = _sil("." * 50 + "#" * 400 + "." * 50)                    # sound 0.50 to 4.50 s
    assert NUMBER_REACH == 1.5
    m = _merge([[_line(("about", 0.6, 1.0), ("$4,000.", 1.0, 1.2))]], long)
    assert _times(m) == [("S0", 0.6, 1.2, 0.6, 1.2)] and END in m.segments[0].flags
    quiet = _sil("." * 50 + "#" * 70 + "." * 100)                   # sound 0.50 to 1.20 s
    m = _merge([[_line(("about", 0.6, 1.0), ("$4,000.", 1.0, 1.25))]], quiet)
    assert _times(m) == [("S0", 0.6, 1.25, 0.6, 1.25)]               # already in silence: never moved in


def test_without_the_hook_nothing_moves():
    m = merge([{"segments": [_line(("about", 0.6, 1.0), ("$4,000.", 1.0, 1.2))]}], ["A"])
    assert _times(m) == [("A", 0.6, 1.2, 0.6, 1.2)]


def test_the_srt_cue_ends_at_the_new_end():
    sil = _sil("." * 50 + "#" * 150 + "." * 100)
    m = _merge([[_line(("about", 0.6, 1.0), ("$4,000.", 1.0, 1.2))]], sil)
    assert "00:00:00,600 --> 00:00:02,000" in to_srt(m, ExportOptions())


# --- through the pipelines, the cache and Label Track ------------------------------------

LINES = {  # track 0 ends on a number 0.6 s before its sound ends; track 1 starts on one 0.4 s late
    0: [[("it", 0.6, 0.8), ("costs", 0.85, 1.2), ("$4,000.", 1.25, 1.5)]],
    1: [[("20", 2.9, 3.0), ("people", 3.05, 3.3), ("came.", 3.32, 3.4)]],
}
EXPECTED = [("A", 0.6, 2.1, 0.6, 2.1), ("B", 2.5, 3.4, 2.5, 3.4)]


@pytest.fixture(scope="module")
def run_on_file(tmp_path_factory):
    d = tmp_path_factory.mktemp("numbers")
    sf.write(str(d / "a.wav"), _tone_track([(0.5, 2.1)]), SR)
    sf.write(str(d / "b.wav"), _tone_track([(2.5, 3.5)]), SR)
    out = d / "two.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(d / "a.wav"), "-i", str(d / "b.wav"),
                    "-map", "0:a", "-map", "1:a", "-c:a", "pcm_s16le", str(out)], check=True)
    return out


def _transcribe(wav: str, words=True) -> dict:
    k = int(Path(wav).stem.split("_")[-1])
    segs = [_line(*ws) for ws in LINES[k]]
    if not words:                                    # word timing off: Whisper's own line times, no words
        segs = [{**s, "words": []} for s in segs]
    return {"segments": segs}


def _prepared(f):
    return [PreparedSource(str(f), InputSource(filename=f.name, duration=4.0, tracks=[
        Track(track_index=0, speaker="A"), Track(track_index=1, speaker="B")]))]


def test_transcribe_and_merge_and_batch_cover_the_numbers(run_on_file):
    m = run_merge_pipeline(_prepared(run_on_file), _transcribe)
    assert _times(m) == EXPECTED
    assert [(s.safe_start, s.safe_end, s.flags) for s in m.segments] == [(0.5, 2.1, []), (2.5, 3.5, [])]
    done = {}
    run_per_file_pipeline(_prepared(run_on_file), _transcribe, [0],
                          on_start=lambda *a: None, on_track=lambda *a: None,
                          on_done=lambda i, p, m: done.setdefault(i, m), on_error=lambda i, p, e: pytest.fail(str(e)),
                          on_skip=lambda *a: None, is_file_cancelled=lambda i: False)
    assert _times(done[0]) == EXPECTED


def test_a_rerun_from_the_cache_is_corrected_too(run_on_file, tmp_path):
    # The cache keeps the word timing as it came (the squeezed number); the edge is found on every run.
    cache, fresh = Cache(tmp_path / "cache"), []

    def cached(wav):
        key = cache_key(wav, "m", "a")
        if (hit := cache.get(key)) is not None:
            return hit
        fresh.append(wav)
        out = _transcribe(wav)
        cache.put(key, out)
        return out

    first = run_merge_pipeline(_prepared(run_on_file), cached)
    second = run_merge_pipeline(_prepared(run_on_file), cached)
    assert len(fresh) == 2 and _times(first) == _times(second) == EXPECTED
    assert any('"end": 1.5' in p.read_text() for p in (tmp_path / "cache").glob("*.json"))


def test_word_timing_off_changes_nothing(run_on_file):
    m = run_merge_pipeline(_prepared(run_on_file), lambda w: _transcribe(w, words=False))
    assert [(s.start, s.end) for s in m.segments] == [(0.6, 1.5), (2.9, 3.4)]


def test_label_track_widens_inside_the_lines_region(tmp_path):
    wav = tmp_path / "t.wav"
    sf.write(str(wav), _tone_track([(0.5, 2.1)]), SR)
    stub = lambda _clip: {"segments": [_line(("costs", 0.1, 0.5), ("$4,000.", 0.5, 0.7))]}
    # The region runs to 1.8 s: the sound goes on to 2.1 s, but the line stops at its region's end.
    out = transcribe_regions(str(wav), {"A": [(0.5, 1.8)]}, stub)
    assert _times(out) == [("A", 0.6, 1.8, 0.6, 1.8)]
    out = transcribe_regions(str(wav), {"A": [(0.5, 2.5)]}, stub)
    assert _times(out) == [("A", 0.6, 2.1, 0.6, 2.1)]
