"""Merge-engine tests — synthetic WhisperX JSON exercises every conflict branch (§8.4).

GPU-independent: no model load. This is the verification anchor for the merge contract.
"""

import pytest

from app.merge import BackchannelRender, MergeOptions, merge


def wx(*segments: dict) -> dict:
    """Build a minimal WhisperX result dict."""
    return {"segments": list(segments)}


def seg(start: float, end: float, text: str, words: list | None = None) -> dict:
    if words is None:
        # one synthetic word per token, evenly spread across the segment span
        toks = text.split()
        span = (end - start) / max(len(toks), 1)
        words = [
            {"word": t, "start": round(start + i * span, 3), "end": round(start + (i + 1) * span, 3)}
            for i, t in enumerate(toks)
        ]
    return {"start": start, "end": end, "text": text, "words": words}


# FR-MG-1 -------------------------------------------------------------------------------
def test_no_overlap_interleaves_by_start():
    a = wx(seg(0.0, 2.0, "first from max"), seg(6.0, 8.0, "third from max"))
    b = wx(seg(3.0, 5.0, "second from sam"))
    out = merge([a, b], ["Max", "Sam"])
    assert [s.start for s in out.segments] == [0.0, 3.0, 6.0]
    assert [s.speaker for s in out.segments] == ["Max", "Sam", "Max"]
    assert all(s.flags == [] for s in out.segments)


def test_words_preserved_and_offset_applied():
    a = wx(seg(0.0, 2.0, "hello world"))
    out = merge([a], ["Max"], offsets=[10.0])
    s = out.segments[0]
    assert s.start == 10.0 and s.end == 12.0
    assert [w.word for w in s.words] == ["hello", "world"]
    assert s.words[0].start == 10.0  # offset propagated to words


# FR-MG-2 -------------------------------------------------------------------------------
def test_backchannel_flagged_and_parenthetical_by_default():
    a = wx(seg(0.0, 6.0, "I was explaining the whole thing in detail"))
    b = wx(seg(2.0, 2.5, "yeah"))  # short, fully inside A
    out = merge([a, b], ["Max", "Sam"])
    bc = [s for s in out.segments if s.speaker == "Sam"][0]
    assert "backchannel" in bc.flags
    assert bc.text == "(yeah)"


def test_backchannel_skip_drops_it():
    a = wx(seg(0.0, 6.0, "I was explaining the whole thing in detail"))
    b = wx(seg(2.0, 2.5, "right"))
    out = merge([a, b], ["Max", "Sam"],
                options=MergeOptions(backchannel_render=BackchannelRender.SKIP))
    assert all(s.speaker != "Sam" for s in out.segments)


def test_backchannel_separate_keeps_text():
    a = wx(seg(0.0, 6.0, "I was explaining the whole thing in detail"))
    b = wx(seg(2.0, 2.5, "uh huh"))
    out = merge([a, b], ["Max", "Sam"],
                options=MergeOptions(backchannel_render=BackchannelRender.SEPARATE))
    bc = [s for s in out.segments if s.speaker == "Sam"][0]
    assert bc.text == "uh huh" and "backchannel" in bc.flags


def test_long_contained_segment_is_not_backchannel():
    a = wx(seg(0.0, 10.0, "I was explaining the whole thing in great detail today"))
    b = wx(seg(2.0, 8.0, "actually I completely disagree with that point you made"))  # long
    out = merge([a, b], ["Max", "Sam"])
    sam = [s for s in out.segments if s.speaker == "Sam"][0]
    assert "backchannel" not in sam.flags
    assert "overlap" in sam.flags  # multi-second simultaneous -> genuine overlap


# FR-MG-3 -------------------------------------------------------------------------------
@pytest.mark.parametrize("text, words, backchannel", [
    ("\u305d\u308c\u306f\u660e\u65e5\u307e\u3067\u306b\u9001\u308a\u307e\u3059\u3002", 12, False),            # Japanese, a whole sentence
    ("\u306f\u3044\u3002", 2, True),                                                        # "yes"
    ("\u6211\u4eec\u660e\u5929\u518d\u8ba8\u8bba\u8fd9\u4e2a\u95ee\u9898\u3002", 11, False),                   # Chinese
    ("\u5bf9\u3002", 1, True),
    ("\u0e1e\u0e23\u0e38\u0e48\u0e07\u0e19\u0e35\u0e49\u0e40\u0e23\u0e32\u0e08\u0e30\u0e1b\u0e23\u0e30\u0e0a\u0e38\u0e21\u0e01\u0e31\u0e19", 16, False),  # Thai
    ("\u0e43\u0e0a\u0e48", 2, True),
    ("Zoom \u3067\u4f1a\u3046, OK!", 5, False),                                               # with words of another script
    ("yeah, right \u2014 sure", 4, False), ("yeah right", 2, True),                          # spaced text counts as before
])
def test_an_untimed_line_without_spaces_counts_its_characters(text, words, backchannel):
    from app.merge import _word_count
    out = merge([wx(seg(0, 10, "a long explanation of the whole thing")), wx(seg(4, 6, text, words=[]))], ["A", "B"])
    line = next(s for s in out.segments if s.speaker == "B")
    assert ("backchannel" in line.flags) is backchannel
    line.text = text                                  # a backchannel's is in brackets by now
    assert _word_count(line) == words


def test_genuine_overlap_flags_both():
    a = wx(seg(0.0, 5.0, "so the plan here is to ship it"))
    b = wx(seg(2.0, 7.0, "but I think we should wait a bit"))  # ~3s simultaneous
    out = merge([a, b], ["Max", "Sam"])
    assert all("overlap" in s.flags for s in out.segments)


def test_detect_conflicts_off_skips_flags():
    a = wx(seg(0.0, 5.0, "so the plan here is to ship it"))
    b = wx(seg(2.0, 7.0, "but I think we should wait a bit"))
    out = merge([a, b], ["Max", "Sam"], options=MergeOptions(detect_conflicts=False))
    assert all(s.flags == [] for s in out.segments)        # no flagging
    assert [s.start for s in out.segments] == [0.0, 2.0]    # still interleaved by start


def test_brief_overlap_below_threshold_not_flagged():
    a = wx(seg(0.0, 3.0, "okay sounds good to me"))
    b = wx(seg(2.5, 5.0, "great lets do it then"))  # 0.5s overlap, not similar text
    out = merge([a, b], ["Max", "Sam"])
    assert all(s.flags == [] for s in out.segments)


# FR-MG-4 -------------------------------------------------------------------------------
def test_bleed_flagged_on_similar_text():
    text = "lets go ahead and merge this branch now"
    a = wx(seg(0.0, 3.0, text))
    b = wx(seg(0.1, 3.1, text))  # near-identical, tiny window -> bleed
    out = merge([a, b], ["Speaker 1", "Speaker 2"])
    assert all("bleed_suspected" in s.flags for s in out.segments)
    assert all("overlap" not in s.flags for s in out.segments)  # bleed wins precedence


LONG = ("so what we did last week was move the whole recording setup over to the other room and then we found "
        "that the second microphone was still picking up everything from the first one which nobody had noticed "
        "until the edit so this time we put a blanket between them and it sounds a great deal better already")


def test_bleed_is_found_on_long_lines():
    """The same words with the small differences a second microphone gives, over 200 characters."""
    heard = LONG.replace("last week", "last weekend").replace("found that", "saw").replace("blanket", "basket")
    assert len(LONG) > 200
    out = merge([wx(seg(0, 20, LONG)), wx(seg(0.3, 20, heard))], ["A", "B"])
    assert all("bleed_suspected" in s.flags for s in out.segments)


def test_two_different_long_lines_are_no_bleed():
    other = ("I would rather talk about the budget first because the numbers for October came in yesterday and they "
             "are higher than anyone expected mostly travel and equipment hire so before we plan another shoot let "
             "us agree who signs off on costs and whether the studio in Leeds is still worth paying for each month")
    out = merge([wx(seg(0, 20, LONG)), wx(seg(0.3, 20, other))], ["A", "B"])
    assert all(s.flags == ["overlap"] for s in out.segments)


def test_bleed_window_defaults_to_two_seconds():
    text = "lets go ahead and merge this branch now"
    a, b = wx(seg(0.0, 3.0, text)), wx(seg(1.5, 4.5, text))   # overlap in time, starts 1.5 s apart
    assert MergeOptions().bleed_window_seconds == 2.0
    out = merge([a, b], ["A", "B"])
    assert all("bleed_suspected" in s.flags for s in out.segments)
    out = merge([a, b], ["A", "B"], options=MergeOptions(bleed_window_seconds=1.0))
    assert all("bleed_suspected" not in s.flags for s in out.segments)


def test_bleed_preferred_uses_rms_hook():
    text = "lets go ahead and merge this branch now"
    a = wx(seg(0.0, 3.0, text))
    b = wx(seg(0.1, 3.1, text))
    # track 0 is clearly louder than track 1 -> its line gets "preferred"
    rms = [0.9, 0.2]
    out = merge([a, b], ["Speaker 1", "Speaker 2"], rms_fn=lambda i, s, e: rms[i])
    mic = [s for s in out.segments if s.speaker == "Speaker 1"][0]
    desk = [s for s in out.segments if s.speaker == "Speaker 2"][0]
    assert "preferred" in mic.flags
    assert "preferred" not in desk.flags


def test_bleed_too_close_to_call_marks_neither():
    text = "lets go ahead and merge this branch now"
    a, b = wx(seg(0.0, 3.0, text)), wx(seg(0.1, 3.1, text))
    out = merge([a, b], ["A", "B"], rms_fn=lambda i, s, e: [0.5, 0.4][i])   # 1.25x < 1.5x
    assert all("bleed_suspected" in s.flags and "preferred" not in s.flags for s in out.segments)


def test_bleed_prefer_ratio_defaults_to_one_and_a_half():
    text = "lets go ahead and merge this branch now"
    a, b = wx(seg(0.0, 3.0, text)), wx(seg(0.1, 3.1, text))
    rms = lambda i, s, e: [0.51, 0.3][i]                                     # 1.7x louder
    assert MergeOptions().bleed_prefer_ratio == 1.5
    out = merge([a, b], ["A", "B"], rms_fn=rms)
    assert [s.flags for s in out.segments] == [["bleed_suspected", "preferred"], ["bleed_suspected"]]
    out = merge([a, b], ["A", "B"], options=MergeOptions(bleed_prefer_ratio=2.0), rms_fn=rms)
    assert [s.flags for s in out.segments] == [["bleed_suspected"], ["bleed_suspected"]]


def test_bleed_rms_hook_gets_track_local_time_and_overlap_span():
    # same label on both tracks, second track offset by 10 s: the hook must be keyed by track
    # and receive the overlap span in each track's own time
    text = "lets go ahead and merge this branch now"
    a, b = wx(seg(10.0, 13.0, text)), wx(seg(0.5, 3.5, text))
    calls = []
    out = merge([a, b], ["Same", "Same"], [0.0, 10.0],
                rms_fn=lambda i, s, e: calls.append((i, s, e)) or [0.1, 0.8][i])
    assert sorted(calls) == [(0, 10.5, 13.0), (1, 0.5, 3.0)]
    assert [s.flags for s in out.segments] == [["bleed_suspected"], ["bleed_suspected", "preferred"]]


# bleed source declared by the user (bleed_from) ----------------------------------------
BLEED = "lets go ahead and merge this branch now"


def _flags(out):
    return [(s.speaker, s.flags) for s in out.segments]


def test_declared_source_is_preferred_even_when_the_bleed_copy_is_louder():
    # "Mic" picks up "Desk": the mic's gain is high, so its bleed copy reads 4x louder than the source
    a, b = wx(seg(0.0, 3.0, BLEED)), wx(seg(0.1, 3.1, BLEED))
    rms = lambda i, s, e: [0.2, 0.8][i]
    assert _flags(merge([a, b], ["Desk", "Mic"], rms_fn=rms)) == [
        ("Desk", ["bleed_suspected"]), ("Mic", ["bleed_suspected", "preferred"])]           # loudness: wrong pick
    calls = []
    out = merge([a, b], ["Desk", "Mic"], rms_fn=lambda i, s, e: calls.append(i) or rms(i, s, e), bleed_from=[[], [0]])
    assert _flags(out) == [("Desk", ["bleed_suspected", "preferred"]), ("Mic", ["bleed_suspected"])]
    assert calls == []                                       # the ratio isn't consulted for that pair
    assert len(out.segments) == 2                            # flag only: the bleed copy stays


def test_declared_source_is_preferred_without_a_loudness_hook_too():
    a, b = wx(seg(0.0, 3.0, BLEED)), wx(seg(0.1, 3.1, BLEED))
    assert _flags(merge([a, b], ["A", "B"], bleed_from=[[1], []])) == [
        ("A", ["bleed_suspected"]), ("B", ["bleed_suspected", "preferred"])]


def test_declared_both_ways_or_not_at_all_falls_back_to_loudness():
    a, b = wx(seg(0.0, 3.0, BLEED)), wx(seg(0.1, 3.1, BLEED))
    for rms, want in (([0.9, 0.2], [["bleed_suspected", "preferred"], ["bleed_suspected"]]),
                      ([0.5, 0.4], [["bleed_suspected"], ["bleed_suspected"]])):    # too close to call
        plain = merge([a, b], ["A", "B"], rms_fn=lambda i, s, e: rms[i])
        assert [s.flags for s in plain.segments] == want
        for declared in ([[1], [0]], [[], []], None):
            out = merge([a, b], ["A", "B"], rms_fn=lambda i, s, e: rms[i], bleed_from=declared)
            assert out.model_dump() == plain.model_dump()


def test_nothing_declared_is_identical_line_for_line():
    tracks = [wx(seg(0.0, 3.0, BLEED), seg(5.0, 9.0, "a long answer about something else entirely"),
                 seg(12.0, 12.5, "yeah")),
              wx(seg(0.3, 3.2, BLEED), seg(6.0, 9.5, "and a different long line spoken over it"),
                 seg(11.0, 14.0, "a line with a short reaction inside it"))]
    rms = lambda i, s, e: [0.9, 0.3][i]
    plain = merge(tracks, ["A", "B"], rms_fn=rms)
    assert merge(tracks, ["A", "B"], rms_fn=rms, bleed_from=[[], []]).model_dump() == plain.model_dump()
    assert {f for s in plain.segments for f in s.flags} >= {"bleed_suspected", "preferred", "overlap", "backchannel"}


def test_three_tracks_one_mic_hears_two_sources():
    # tracks 0 and 1 are the desktop and call audio, track 2 is a mic that hears both, louder than either
    desk, call = wx(seg(0.0, 3.0, BLEED)), wx(seg(10.0, 13.0, "and the call says something else now"))
    mic = wx(seg(0.2, 3.1, BLEED), seg(10.1, 13.2, "and the call says something else now"))
    rms = lambda i, s, e: [0.1, 0.1, 0.9][i]
    out = merge([desk, call, mic], ["Desk", "Call", "Mic"], rms_fn=rms, bleed_from=[[], [], [0, 1]])
    preferred = sorted(s.speaker for s in out.segments if "preferred" in s.flags)
    assert preferred == ["Call", "Desk"]
    assert sum("bleed_suspected" in s.flags for s in out.segments) == 4
    # only one source named: the other pair is left to loudness, which picks the (louder) mic
    out = merge([desk, call, mic], ["Desk", "Call", "Mic"], rms_fn=rms, bleed_from=[[], [], [0]])
    assert sorted((s.speaker, s.start) for s in out.segments if "preferred" in s.flags) == [("Desk", 0.0), ("Mic", 10.1)]


def test_a_declaration_leaves_pairs_that_are_not_bleed_alone():
    # overlapping lines that don't read alike (an overlap) and a same-text line outside the window
    a = wx(seg(0.0, 4.0, "a long answer about something else entirely"), seg(10.0, 16.0, BLEED))
    b = wx(seg(1.0, 5.0, "and a different long line spoken over it"), seg(13.0, 17.0, BLEED))
    plain = merge([a, b], ["A", "B"], rms_fn=lambda i, s, e: [0.1, 0.9][i])
    out = merge([a, b], ["A", "B"], rms_fn=lambda i, s, e: [0.1, 0.9][i], bleed_from=[[], [0]])
    assert out.model_dump() == plain.model_dump()
    assert all("preferred" not in s.flags and "bleed_suspected" not in s.flags for s in out.segments)


def test_bleed_from_is_keyed_by_track_not_speaker_and_checked():
    a, b = wx(seg(0.0, 3.0, BLEED)), wx(seg(0.1, 3.1, BLEED))
    out = merge([a, b], ["Same", "Same"], rms_fn=lambda i, s, e: [0.1, 0.9][i], bleed_from=[[], [0]])
    assert [s.flags for s in out.segments] == [["bleed_suspected", "preferred"], ["bleed_suspected"]]
    import pytest
    with pytest.raises(ValueError, match="bleed_from must match"):
        merge([a, b], ["A", "B"], bleed_from=[[1]])


# sequential ----------------------------------------------------------------------------
def test_sequential_offsets_concatenate():
    f1 = wx(seg(0.0, 4.0, "first file speaker a"))
    f2 = wx(seg(0.0, 3.0, "second file speaker b"))
    # f2 starts after f1's 4.0s duration
    out = merge([f1, f2], ["A", "B"], offsets=[0.0, 4.0])
    assert [s.start for s in out.segments] == [0.0, 4.0]
    assert all(s.flags == [] for s in out.segments)  # disjoint in time -> no conflicts
