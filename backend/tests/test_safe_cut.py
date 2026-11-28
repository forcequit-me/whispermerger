"""Safe cut times (#40 part 2): the silence search, the neighbour rules, and the fields through merge,
the pipelines, the cache, JSON, export, editing, the CLI and the MCP server. GPU-free."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from app.cache import Cache, cache_key
from app.diarize import transcribe_regions
from app.export import ExportOptions, export_times, to_csv, to_json, to_srt, to_txt
from app.merge import add_safe_cuts, merge
from app.models import InputSource, MergedOutput, Segment, Track, Word
from app.pipeline import PreparedSource, run_merge_pipeline, run_per_file_pipeline
from app.silence import SAFE_REACH, TrackSilence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402
from tests.test_actions import _mcp, api  # noqa: E402,F401  (the in-process server fixture)

SR = 16000


def _sil(pattern: str) -> TrackSilence:
    """A track from a string, one character per 10 ms frame: '.' silence, '#' sound."""
    db = np.array([-80.0 if c == "." else -20.0 for c in pattern])
    return TrackSilence.from_db(db, threshold=-60.0)


# --- the silence search ------------------------------------------------------------------

def test_an_edge_inside_sound_moves_out_to_the_nearest_silence():
    t = _sil("." * 50 + "#" * 100 + "." * 50)          # sound from 0.50 to 1.50 s
    assert t.safe_time(0.60, "start") == pytest.approx(0.50)
    assert t.safe_time(1.42, "end") == pytest.approx(1.50)
    assert t.safe_time(0.45, "start") == 0.45            # already in silence: stays
    assert t.safe_time(1.55, "end") == 1.55


def test_no_silence_within_reach_reads_none():
    t = _sil("." * 50 + "#" * 100 + "." * 50)
    assert t.safe_time(0.50 + SAFE_REACH + 0.05, "start") is None
    assert t.safe_time(1.50 - SAFE_REACH - 0.05, "end") is None
    assert t.safe_time(0.50 + SAFE_REACH, "start") == pytest.approx(0.50)   # exactly at the limit: reached
    assert t.safe_time(0.75, "start", reach=0.3) == pytest.approx(0.50)


def test_a_short_dip_is_not_silence():
    t = _sil("." * 50 + "#" * 10 + "...." + "#" * 10 + "." * 50)   # a 40 ms dip
    assert t.safe_time(0.70, "start") == pytest.approx(0.50)


def test_the_start_and_end_of_the_track_count_as_silence():
    t = _sil("#" * 100)                                  # sound all through, 1 s
    assert t.safe_time(0.10, "start") == 0.0
    assert t.safe_time(0.90, "end") == pytest.approx(1.0)
    assert t.safe_time(0.0, "start") == 0.0
    assert t.safe_time(0.5, "start") is None


def test_a_track_of_digital_silence_moves_nothing():
    t = TrackSilence.from_db(np.full(300, -120.0))
    assert t.safe_time(1.0, "start") == 1.0 and t.safe_time(2.0, "end") == 2.0
    t = TrackSilence.from_samples(np.zeros(SR * 3, dtype=np.float32))
    assert t.safe_time(1.234, "start") == 1.234


def test_the_measuring_script_uses_the_same_silence():
    import edge_clip_measure as m
    from app import silence
    assert issubclass(m.Track, TrackSilence) and m.frame_db is silence.frame_db
    assert m.quiet_threshold is silence.quiet_threshold and m.silence_mask is silence.silence_mask
    db = np.array([-80.0] * 50 + [-20.0] * 100 + [-80.0] * 50)
    a, b = m.Track.from_db(db, threshold=-60.0), TrackSilence.from_db(db, threshold=-60.0)
    for t in (0.55, 0.6, 1.4, 1.45):
        for side in ("start", "end"):
            assert a.cut(t, side) == b.cut(t, side, m.SEARCH)


# --- the neighbour rules ------------------------------------------------------------------

def _seg(spk, s, e, flags=()):
    return Segment(speaker=spk, start=s, end=e, text="x", flags=list(flags))


def _cuts(segs, wanted):
    """add_safe_cuts with a made-up silence: `wanted[(line index, side)]` is where the silence lies."""
    add_safe_cuts(segs, lambda seg, side: wanted.get((segs.index(seg), side)))
    return [(s.safe_start, s.safe_end) for s in segs]


def test_no_silence_keeps_the_tight_times():
    assert _cuts([_seg("A", 1.0, 2.0)], {}) == [(1.0, 2.0)]


def test_an_edge_never_passes_the_middle_of_the_gap_to_the_same_speakers_line_at_either_end():
    segs = [_seg("A", 1.0, 2.0), _seg("A", 2.1, 3.0)]     # gap middle: 2.05
    assert _cuts(segs, {(0, "end"): 2.2, (1, "start"): 1.9}) == [(1.0, 2.0), (2.1, 3.0)]
    segs = [_seg("A", 1.0, 2.0), _seg("A", 2.1, 3.0)]
    assert _cuts(segs, {(0, "end"): 2.04, (1, "start"): 2.06}) == [(1.0, 2.04), (2.06, 3.0)]
    segs = [_seg("A", 1.0, 2.0), _seg("A", 2.1, 3.0)]     # both reach the middle: they meet, no overlap
    assert _cuts(segs, {(0, "end"): 2.05, (1, "start"): 2.05}) == [(1.0, 2.05), (2.05, 3.0)]


def test_lines_of_one_speaker_already_overlapping_keep_those_edges_tight():
    segs = [_seg("A", 1.0, 2.5), _seg("A", 2.0, 3.0)]
    assert _cuts(segs, {(0, "end"): 2.6, (1, "start"): 1.9, (0, "start"): 0.9}) == [(0.9, 2.5), (2.0, 3.0)]


def test_a_move_never_runs_into_another_speakers_line_but_a_bleed_copy_doesnt_count():
    segs = [_seg("B", 0.5, 0.95), _seg("A", 1.0, 2.0), _seg("B", 2.15, 3.0)]
    assert _cuts(segs, {(1, "start"): 0.9, (1, "end"): 2.1})[1] == (1.0, 2.1)     # end clear, start into B
    segs = [_seg("B", 0.5, 0.95, ["bleed_suspected"]), _seg("A", 1.0, 2.0, ["bleed_suspected", "preferred"])]
    assert _cuts(segs, {(1, "start"): 0.9})[1] == (0.9, 2.0)
    segs = [_seg("B", 0.0, 5.0), _seg("A", 1.0, 1.5)]     # a backchannel inside B's line: no clean cut
    assert _cuts(segs, {(1, "start"): 0.9, (1, "end"): 1.6})[1] == (1.0, 1.5)


def test_merge_passes_track_local_times_and_adds_the_offset_back():
    seen = []

    def silence_fn(i, t, side):
        seen.append((i, round(t, 3), side))
        return t - 0.1 if side == "start" else t + 0.1

    out = merge([{"segments": [{"start": 1.0, "end": 2.0, "text": "a"}]},
                 {"segments": [{"start": 1.0, "end": 2.0, "text": "b"}]}],
                ["A", "B"], [0.0, 10.0], silence_fn=silence_fn)
    assert sorted(seen) == [(0, 1.0, "start"), (0, 2.0, "end"), (1, 1.0, "start"), (1, 2.0, "end")]
    assert [(s.start, s.end, s.safe_start, s.safe_end) for s in out.segments] == [
        (1.0, 2.0, 0.9, 2.1), (11.0, 12.0, 10.9, 12.1)]
    assert merge([{"segments": [{"start": 1.0, "end": 2.0, "text": "a"}]}], ["A"]).segments[0].safe_start is None


# --- through the pipelines, the cache and JSON ---------------------------------------------

def _tone_track(spans, seconds=4.0):
    """Quiet noise with a tone over each (start, end): what the silence search sees as sound."""
    rng = np.random.default_rng(0)
    x = 0.001 * rng.standard_normal(int(seconds * SR))
    t = np.arange(len(x)) / SR
    for a, b in spans:
        x[(t >= a) & (t < b)] += 0.3 * np.sin(2 * np.pi * 220 * t[(t >= a) & (t < b)])
    return x.astype(np.float32)


LINES = {  # per track: the lines the made-up transcription returns, each 100 ms inside its sound
    0: [(0.60, 1.40, "one"), (2.10, 2.50, "two")],
    1: [(3.10, 3.40, "three")],
}


@pytest.fixture(scope="module")
def tone_file(tmp_path_factory):
    d = tmp_path_factory.mktemp("tones")
    sf.write(str(d / "a.wav"), _tone_track([(0.5, 1.5), (2.0, 2.6)]), SR)
    sf.write(str(d / "b.wav"), _tone_track([(3.0, 3.5)]), SR)
    out = d / "two.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(d / "a.wav"), "-i", str(d / "b.wav"),
                    "-map", "0:a", "-map", "1:a", "-c:a", "pcm_s16le", str(out)], check=True)
    return out


def _transcribe(wav: str) -> dict:
    k = int(Path(wav).stem.split("_")[-1])
    return {"segments": [{"start": s, "end": e, "text": w, "words": [{"word": w, "start": s, "end": e}]}
                         for s, e, w in LINES[k]]}


def _source(f):
    return InputSource(filename=f.name, duration=4.0,
                       tracks=[Track(track_index=0, speaker="A"), Track(track_index=1, speaker="B")])


EXPECTED = [("A", 0.6, 1.4, 0.5, 1.5), ("A", 2.1, 2.5, 2.0, 2.6), ("B", 3.1, 3.4, 3.0, 3.5)]


def _rows(merged):
    return [(s.speaker, s.start, s.end, s.safe_start, s.safe_end) for s in merged.segments]


def test_transcribe_and_merge_gives_each_line_its_safe_cut_times(tone_file):
    out = run_merge_pipeline([PreparedSource(str(tone_file), _source(tone_file))], _transcribe)
    assert _rows(out) == EXPECTED


def test_batch_per_file_gives_the_same_safe_cut_times(tone_file):
    done = {}
    run_per_file_pipeline([PreparedSource(str(tone_file), _source(tone_file))], _transcribe, [0],
                          on_start=lambda *a: None, on_track=lambda *a: None,
                          on_done=lambda i, p, m: done.setdefault(i, m), on_error=lambda i, p, e: pytest.fail(str(e)),
                          on_skip=lambda *a: None, is_file_cancelled=lambda i: False)
    assert _rows(done[0]) == EXPECTED


def test_a_rerun_from_the_cache_gives_the_same_safe_cut_times(tone_file, tmp_path):
    cache, fresh = Cache(tmp_path / "cache"), []

    def cached(wav):
        key = cache_key(wav, "m", "a")
        if (hit := cache.get(key)) is not None:
            return hit
        fresh.append(wav)
        out = _transcribe(wav)
        cache.put(key, out)
        return out

    src = lambda: [PreparedSource(str(tone_file), _source(tone_file))]
    first = run_merge_pipeline(src(), cached)
    second = run_merge_pipeline(src(), cached)
    assert len(fresh) == 2 and _rows(first) == _rows(second) == EXPECTED
    assert all("safe_start" not in json.dumps(json.loads(p.read_text())) for p in (tmp_path / "cache").glob("*.json"))


def test_label_track_gives_its_lines_safe_cut_times(tmp_path):
    wav = tmp_path / "t.wav"
    sf.write(str(wav), _tone_track([(0.5, 1.5), (3.0, 3.5)]), SR)
    stub = lambda _clip: {"segments": [{"start": 0.1, "end": 0.9, "text": "a",
                                        "words": [{"word": "a", "start": 0.1, "end": 0.9}]}]}
    out = transcribe_regions(str(wav), {"A": [(0.5, 1.5)], "B": [(3.0, 3.5)]}, stub)
    assert [(s.speaker, s.start, s.end, s.safe_start, s.safe_end) for s in out.segments] == [
        ("A", 0.6, 1.4, 0.5, 1.5), ("B", 3.1, 3.5, 3.0, 3.5)]   # B's end is its region's end: in silence


def test_detect_speech_pads_regions_by_100_ms(tmp_path, monkeypatch):
    import silero_vad
    from app import diarize
    seen = {}
    monkeypatch.setattr(silero_vad, "get_speech_timestamps", lambda *a, **kw: seen.update(kw) or [])
    monkeypatch.setattr(diarize, "_vad_model", object())
    diarize.speech_spans(None)
    assert seen["speech_pad_ms"] == 100


def test_json_keeps_the_fields_and_an_older_transcript_stays_as_it_was():
    old = {"version": "1.0", "sources": [], "languages": [],
           "segments": [{"speaker": "A", "start": 1.0, "end": 2.0, "text": "x", "words": [], "flags": []}]}
    m = MergedOutput.model_validate(old)
    assert json.loads(m.model_dump_json()) == old                    # no safe_start: null added
    m.segments[0].safe_start, m.segments[0].safe_end = 0.9, 2.1
    back = MergedOutput.model_validate_json(m.model_dump_json())
    assert (back.segments[0].safe_start, back.segments[0].safe_end) == (0.9, 2.1)


# --- export -------------------------------------------------------------------------------

def _merged():
    words = [Word(word="hello", start=1.0, end=1.4), Word(word="there", start=1.5, end=2.0)]
    return MergedOutput(segments=[
        Segment(speaker="A", start=1.0, end=2.0, text="hello there", words=words, safe_start=0.88, safe_end=2.13),
        Segment(speaker="B", start=3.0, end=3.2, text="old", words=[Word(word="old", start=3.0, end=3.2)])])


def _render(fmt, **kw):
    opts = ExportOptions(**kw)
    m = export_times(_merged(), opts)
    return {"srt": lambda: to_srt(m, opts), "txt": lambda: to_txt(m, opts),
            "csv": lambda: to_csv(m), "json": lambda: to_json(m)}[fmt]()


def test_the_export_choice_writes_the_safe_cut_times_in_every_format():
    assert "00:00:01,000 --> 00:00:02,000" in _render("srt")                     # default: tight, as before
    srt = _render("srt", safe_cut=True)
    assert "00:00:00,880 --> 00:00:02,130" in srt
    assert "00:00:03,000 --> 00:00:04,000" in srt                   # no safe times: its own (and the 1 s minimum)
    assert _render("txt", safe_cut=True).splitlines()[0].startswith("[00:00:00,880 --> 00:00:02,130]")
    assert _render("csv", safe_cut=True).splitlines()[1].startswith("0.88,2.13,A,")
    seg = json.loads(_render("json", safe_cut=True))["segments"][0]
    assert (seg["start"], seg["end"], seg["safe_start"], seg["safe_end"]) == (0.88, 2.13, 0.88, 2.13)
    assert [w["start"] for w in seg["words"]] == [1.0, 1.5]                   # words keep their real times


def test_srt_splits_inside_a_line_stay_on_word_timing():
    srt = _render("srt", safe_cut=True, chars_per_line=6, max_lines=1, show_speakers=False, min_duration=0)
    assert [ln for ln in srt.splitlines() if "-->" in ln][:2] == ["00:00:00,880 --> 00:00:01,400",
                                                                "00:00:01,500 --> 00:00:02,130"]


def test_pad_goes_on_top_and_the_minimum_duration_still_applies():
    srt = _render("srt", safe_cut=True, pad_seconds=0.1)
    assert "00:00:00,780 --> 00:00:02,230" in srt
    assert "00:00:00,880 --> 00:00:03,880" in _render("srt", safe_cut=True, min_duration=3.0)
    assert _render("txt", safe_cut=True, pad_seconds=0.1).splitlines()[1].startswith("[00:00:02,900 --> 00:00:03,300]")


def test_the_export_route_takes_the_choice(api):
    body = {"merged": json.loads(_merged().model_dump_json()), "options": {"safe_cut": True}}
    assert "00:00:00,880 --> 00:00:02,130" in api.post("/api/export?format=srt", json=body).text
    body["options"] = {}
    assert "00:00:01,000 --> 00:00:02,000" in api.post("/api/export?format=srt", json=body).text


# --- the actions, the CLI and the MCP server ------------------------------------------------

def _file(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(_merged().model_dump_json(), "utf-8")
    return f


def test_get_transcript_returns_the_safe_cut_times_where_a_line_has_them(api, tmp_path):
    lines = actions.get_transcript(str(_file(tmp_path)))["lines"]
    assert lines[0] == {"line": 0, "start": 1.0, "end": 2.0, "safe_start": 0.88, "safe_end": 2.13,
                        "speaker": "A", "text": "hello there", "flags": []}
    assert "safe_start" not in lines[1] and "safe_end" not in lines[1]
    assert actions.get_transcript(str(_file(tmp_path)), full=True)["segments"][0]["safe_end"] == 2.13


def test_export_with_safe_cut_and_a_note_for_lines_without(api, tmp_path):
    f = _file(tmp_path)
    out = actions.export(str(f), out=str(tmp_path / "o"), formats=["srt"], safe_cut=True)
    assert "00:00:00,880 --> 00:00:02,130" in Path(out["files"][0]).read_text("utf-8")
    assert out["note"].startswith("1 of 2 lines have no safe cut times")
    plain = actions.export(str(f), out=str(tmp_path / "o"), formats=["srt"])
    assert "note" not in plain and "00:00:01,000 --> 00:00:02,000" in Path(plain["files"][0]).read_text("utf-8")


def test_an_older_or_imported_transcript_exports_as_before_with_the_choice_on(api, tmp_path):
    srt = tmp_path / "talk.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nA: hi\n", "utf-8")
    out = actions.export(str(srt), out=str(tmp_path / "o"), formats=["srt"], safe_cut=True, show_speakers=False)
    assert "00:00:01,000 --> 00:00:02,000" in Path(out["files"][0]).read_text("utf-8")
    assert out["note"].startswith("1 of 1 lines have no safe cut times")


def test_a_line_changed_by_hand_loses_its_safe_cut_times(api, tmp_path):
    f, e = _file(tmp_path), tmp_path / "e.json"
    seg0 = lambda: json.loads(e.read_text("utf-8"))["segments"][0]
    actions.edit_lines(str(f), line=0, text="hello you", out=str(e))
    assert seg0()["safe_start"] == 0.88                                  # a text change keeps them
    actions.edit_lines(str(e), rename_from="A", rename_to="Ann")
    assert seg0()["safe_start"] == 0.88                                  # so does a rename of the speaker
    actions.edit_lines(str(e), line=0, start=1.0)
    assert seg0()["safe_start"] == 0.88                                  # the same time: nothing changed
    actions.edit_lines(str(e), line=0, end=2.2)
    assert "safe_start" not in seg0() and "safe_end" not in seg0()
    actions.edit_lines(str(f), line=0, speaker="B", out=str(e))
    assert "safe_start" not in seg0()
    actions.edit_lines(str(f), add_after=0, text="new", out=str(e))
    assert "safe_start" not in json.loads(e.read_text("utf-8"))["segments"][1]


def test_the_cli_and_the_mcp_server_offer_the_choice(api, tmp_path):
    p = cli.build_parser()
    assert p.parse_args(["export", "x.json"]).safe_cut is False
    assert p.parse_args(["export", "x.json", "--safe-cut"]).safe_cut is True
    assert p.parse_args(["run-batch", "d", "--safe-cut"]).safe_cut is True
    out = tmp_path / "m"
    _mcp("export", {"source": str(_file(tmp_path)), "out": str(out), "formats": ["txt"], "safe_cut": True})
    assert (out / "t.txt").read_text("utf-8").startswith("[00:00:00,880 --> 00:00:02,130]")
