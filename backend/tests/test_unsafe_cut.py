"""Unsafe cut marks (#40 option 4): a line whose safe cut start or end still sits inside sound gets the
flag unsafe_cut_start or unsafe_cut_end. The rule, and the flags through merge, the pipelines, the
cache, Label Track, JSON, export, editing, the CLI and the MCP server. GPU-free."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from app.cache import Cache, cache_key
from app.diarize import transcribe_regions
from app.export import to_csv, to_json, to_srt, to_txt, ExportOptions
from app.merge import UNSAFE_CUT, add_safe_cuts, merge
from app.models import InputSource, MergedOutput, Segment, Track, Word
from app.pipeline import PreparedSource, run_merge_pipeline, run_per_file_pipeline
from app.silence import INSIDE, TrackSilence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402
from tests.test_actions import DESCRIPT, _mcp, api  # noqa: E402,F401  (the in-process server fixture)
from tests.test_safe_cut import _sil, _tone_track  # noqa: E402

SR = 16000
START, END = UNSAFE_CUT["start"], UNSAFE_CUT["end"]


def test_the_flag_names():
    assert (START, END) == ("unsafe_cut_start", "unsafe_cut_end")


# --- the rule, with a made-up silence -------------------------------------------------------

def _seg(spk, s, e, flags=()):
    return Segment(speaker=spk, start=s, end=e, text="x", flags=list(flags))


def _marks(segs, wanted, in_sound=None):
    """add_safe_cuts with `wanted[(line index, side)]` as where the silence lies (missing: none in reach);
    each line's unsafe cut flags."""
    add_safe_cuts(segs, lambda seg, side: wanted.get((segs.index(seg), side)), in_sound)
    return [[f for f in s.flags if f in (START, END)] for s in segs]


def test_an_edge_in_silence_is_not_marked():
    assert _marks([_seg("A", 1.0, 2.0)], {(0, "start"): 1.0, (0, "end"): 2.0}) == [[]]


def test_an_edge_moved_into_silence_is_not_marked():
    segs = [_seg("A", 1.0, 2.0)]
    assert _marks(segs, {(0, "start"): 0.9, (0, "end"): 2.1}) == [[]]
    assert (segs[0].safe_start, segs[0].safe_end) == (0.9, 2.1)


def test_no_silence_in_reach_marks_that_end_only():
    assert _marks([_seg("A", 1.0, 2.0)], {(0, "end"): 2.1}) == [[START]]
    assert _marks([_seg("A", 1.0, 2.0)], {(0, "start"): 0.9}) == [[END]]
    assert _marks([_seg("A", 1.0, 2.0)], {}) == [[START, END]]          # both ends


def test_a_move_stopped_by_the_same_speakers_neighbour_is_marked():
    segs = [_seg("A", 1.0, 2.0), _seg("A", 2.1, 3.0)]                     # gap middle: 2.05
    assert _marks(segs, {(0, "start"): 1.0, (0, "end"): 2.2, (1, "start"): 1.9, (1, "end"): 3.0}) == [[END], [START]]
    assert [(s.safe_start, s.safe_end) for s in segs] == [(1.0, 2.0), (2.1, 3.0)]


def test_a_move_stopped_by_another_speakers_line_is_marked_but_a_bleed_copy_doesnt_stop_it():
    segs = [_seg("B", 0.5, 0.95), _seg("A", 1.0, 2.0)]
    wanted = {(0, "start"): 0.5, (0, "end"): 0.95, (1, "start"): 0.9, (1, "end"): 2.1}
    assert _marks(segs, wanted) == [[], [START]]
    segs = [_seg("B", 0.5, 0.95, ["bleed_suspected"]), _seg("A", 1.0, 2.0, ["bleed_suspected"])]
    assert _marks(segs, wanted) == [[], []]


def test_with_the_track_under_20_ms_of_sound_outside_an_edge_counts_as_silence():
    t = _sil("." * 50 + "#" * 100 + "." * 50)                            # sound from 0.50 to 1.50 s
    assert INSIDE == 0.02
    assert not t.in_sound(0.51, "start") and t.in_sound(0.52, "start") and t.in_sound(0.60, "start")
    assert not t.in_sound(0.45, "start") and not t.in_sound(1.49, "end") and t.in_sound(1.48, "end")
    assert t.in_sound(0.9, "start")                                       # no silence within reach either
    # A start 10 ms into the sound, its move to 0.50 stopped by B: one frame, not marked; 30 ms in: marked.
    hook = lambda seg, side, at: t.in_sound(at, side)
    for start, marked in ((0.51, []), (0.53, [START])):
        segs = [_seg("B", 0.2, 0.505), _seg("A", start, 1.55)]
        assert _marks(segs, {(1, "start"): 0.50, (1, "end"): 1.55}, hook)[1] == marked


def test_the_mark_judges_the_safe_cut_time_as_stored():
    # An end of 1.134999999 is stored as 1.135, which falls one 10 ms frame later: judged there it has
    # 10 ms of sound after it (one frame: silence), not the 20 ms the unrounded time would give.
    t = _sil("." * 50 + "#" * 65 + "." * 50)                             # sound from 0.50 to 1.15 s
    assert t.in_sound(1.134999999, "end") and not t.in_sound(1.135, "end")
    seen = []
    hook = lambda seg, side, at: seen.append(at) or t.in_sound(at, side)
    segs = [_seg("A", 0.5, 1.134999999), _seg("B", 1.14, 1.6)]         # B stops A's move to 1.15
    assert _marks(segs, {(0, "start"): 0.5, (0, "end"): 1.15}, hook)[0] == []
    assert seen[:2] == [0.5, 1.135]


def test_marks_are_found_again_not_added_twice():
    segs = [_seg("A", 1.0, 2.0, ["overlap"])]
    _marks(segs, {})
    assert _marks(segs, {(0, "start"): 0.9}) == [[END]]
    assert segs[0].flags == ["overlap", END]                              # other flags stay as they were


def test_merge_marks_lines_with_the_sound_hook_in_track_time():
    t = _sil("." * 50 + "#" * 200 + "." * 50)                            # sound 0.5 to 2.5 s on each track
    out = merge([{"segments": [{"start": 0.6, "end": 1.0, "text": "a"}]},
                 {"segments": [{"start": 1.5, "end": 2.45, "text": "b"}]}],
                ["A", "B"], [0.0, 10.0], silence_fn=lambda i, x, side: t.safe_time(x, side),
                sound_fn=lambda i, x, side: t.in_sound(x, side))
    assert [(s.speaker, s.safe_start, s.safe_end, s.flags) for s in out.segments] == [
        ("A", 0.5, 1.0, [END]), ("B", 11.5, 12.5, [START])]
    plain = merge([{"segments": [{"start": 0.6, "end": 1.0, "text": "a"}]}], ["A"])
    assert plain.segments[0].flags == [] and plain.segments[0].safe_start is None   # no silence: no marks


# --- through the pipelines, the cache and Label Track ------------------------------------

LINES = {  # per track: one long sound on track 0 split into two lines, so the inner edges have no silence
    0: [(0.60, 1.40, "one"), (1.50, 2.50, "two")],
    1: [(3.10, 3.40, "three")],
}
EXPECTED = [("A", 0.5, 1.4, [END]), ("A", 1.5, 2.6, [START]), ("B", 3.0, 3.5, [])]


@pytest.fixture(scope="module")
def run_on_file(tmp_path_factory):
    d = tmp_path_factory.mktemp("runon")
    sf.write(str(d / "a.wav"), _tone_track([(0.5, 2.6)]), SR)
    sf.write(str(d / "b.wav"), _tone_track([(3.0, 3.5)]), SR)
    out = d / "two.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(d / "a.wav"), "-i", str(d / "b.wav"),
                    "-map", "0:a", "-map", "1:a", "-c:a", "pcm_s16le", str(out)], check=True)
    return out


def _transcribe(wav: str) -> dict:
    k = int(Path(wav).stem.split("_")[-1])
    return {"segments": [{"start": s, "end": e, "text": w, "words": [{"word": w, "start": s, "end": e}]}
                         for s, e, w in LINES[k]]}


def _prepared(f):
    return [PreparedSource(str(f), InputSource(filename=f.name, duration=4.0, tracks=[
        Track(track_index=0, speaker="A"), Track(track_index=1, speaker="B")]))]


def _rows(merged):
    return [(s.speaker, s.safe_start, s.safe_end, s.flags) for s in merged.segments]


def test_transcribe_and_merge_marks_the_edges_with_no_silence(run_on_file):
    assert _rows(run_merge_pipeline(_prepared(run_on_file), _transcribe)) == EXPECTED


def test_batch_per_file_marks_the_same_edges(run_on_file):
    done = {}
    run_per_file_pipeline(_prepared(run_on_file), _transcribe, [0],
                          on_start=lambda *a: None, on_track=lambda *a: None,
                          on_done=lambda i, p, m: done.setdefault(i, m), on_error=lambda i, p, e: pytest.fail(str(e)),
                          on_skip=lambda *a: None, is_file_cancelled=lambda i: False)
    assert _rows(done[0]) == EXPECTED


def test_a_rerun_from_the_cache_gives_the_same_marks(run_on_file, tmp_path):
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
    assert len(fresh) == 2 and _rows(first) == _rows(second) == EXPECTED
    assert all("unsafe_cut" not in p.read_text() for p in (tmp_path / "cache").glob("*.json"))


def test_label_track_marks_its_lines(tmp_path):
    wav = tmp_path / "t.wav"
    sf.write(str(wav), _tone_track([(0.5, 2.6)]), SR)
    stub = lambda _clip: {"segments": [{"start": 0.1, "end": 0.9, "text": "a",
                                        "words": [{"word": "a", "start": 0.1, "end": 0.9}]}]}
    out = transcribe_regions(str(wav), {"A": [(0.5, 1.45)], "B": [(1.45, 2.6)]}, stub)
    assert [(s.speaker, s.start, s.safe_start, s.end, s.safe_end, s.flags) for s in out.segments] == [
        ("A", 0.6, 0.5, 1.4, 1.4, [END]), ("B", 1.55, 1.55, 2.35, 2.35, [START, END])]


# --- JSON, export and older files ---------------------------------------------------------

def _merged():
    return MergedOutput(segments=[
        Segment(speaker="A", start=1.0, end=2.0, text="hello there", safe_start=0.88, safe_end=2.0,
                words=[Word(word="hello", start=1.0, end=1.4), Word(word="there", start=1.5, end=2.0)],
                flags=["overlap", END]),
        Segment(speaker="B", start=3.0, end=3.2, text="old", words=[Word(word="old", start=3.0, end=3.2)])])


def test_the_marks_ride_in_the_json_and_the_csv_and_nowhere_else():
    m = _merged()
    back = MergedOutput.model_validate_json(to_json(m))
    assert back.segments[0].flags == ["overlap", END] and back.segments[1].flags == []
    assert to_csv(m).splitlines()[1] == "1.0,2.0,A,hello there,overlap|unsafe_cut_end"
    opts = ExportOptions()
    assert "unsafe" not in to_srt(m, opts) and "unsafe" not in to_txt(m, opts)


def test_an_older_or_imported_transcript_has_no_marks(api, tmp_path):
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"version": "1.0", "sources": [], "segments": [
        {"speaker": "A", "start": 1.0, "end": 2.0, "text": "x", "words": [], "flags": []}]}), "utf-8")
    d = tmp_path / "talk.txt"
    d.write_text(DESCRIPT, "utf-8")
    for f in (old, d):
        lines = actions.get_transcript(str(f))["lines"]
        assert all("safe_start" not in ln and not set(ln["flags"]) & {START, END} for ln in lines)
    out = actions.export(str(old), out=str(tmp_path / "o"), formats=["json"])
    assert json.loads(Path(out["files"][0]).read_text("utf-8"))["segments"][0]["flags"] == []


# --- the actions, the CLI and the MCP server ------------------------------------------------

def _file(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(_merged().model_dump_json(), "utf-8")
    return f


def test_get_transcript_returns_the_marks_in_flags(api, tmp_path):
    f = _file(tmp_path)
    lines = actions.get_transcript(str(f))["lines"]
    assert lines[0] == {"line": 0, "start": 1.0, "end": 2.0, "safe_start": 0.88, "safe_end": 2.0,
                        "speaker": "A", "text": "hello there", "flags": ["overlap", END]}
    assert actions.get_transcript(str(f), full=True)["segments"][0]["flags"] == ["overlap", END]
    out = actions.export(str(f), out=str(tmp_path / "o"), formats=["json"], safe_cut=True)
    assert json.loads(Path(out["files"][0]).read_text("utf-8"))["segments"][0]["flags"] == ["overlap", END]


def test_a_line_changed_by_hand_loses_its_marks_a_text_edit_or_rename_keeps_them(api, tmp_path):
    f, e = _file(tmp_path), tmp_path / "e.json"
    seg = lambda k=0: json.loads(e.read_text("utf-8"))["segments"][k]
    actions.edit_lines(str(f), line=0, text="hello you", out=str(e))
    assert seg()["flags"] == ["overlap", END, "edited"]
    actions.edit_lines(str(e), rename_from="A", rename_to="Ann")
    assert seg()["flags"] == ["overlap", END, "edited"]
    actions.edit_lines(str(e), line=0, start=1.0)                         # the same time: nothing changed
    assert END in seg()["flags"]
    actions.edit_lines(str(e), line=0, start=0.95)
    assert seg()["flags"] == ["overlap", "edited"] and "safe_start" not in seg()
    for change in ({"end": 2.2}, {"speaker": "B"}):
        actions.edit_lines(str(f), line=0, out=str(e), **change)
        assert seg()["flags"] == ["overlap"]
    actions.edit_lines(str(f), add_after=0, text="new", out=str(e))
    assert seg(1)["flags"] == [] and seg(0)["flags"] == ["overlap", END]


def test_the_cli_shows_the_marks_and_its_help_and_the_mcp_tools_name_them(api, tmp_path, capsys):
    f = _file(tmp_path)
    assert cli.main(["get-transcript", str(f)]) == 0
    assert "(overlap, unsafe_cut_end)" in capsys.readouterr().out
    import mcp_server
    tools = {t.name: t.description for t in asyncio.run(mcp_server.server.list_tools())}
    for name in ("get_transcript", "edit_lines"):
        assert "unsafe_cut_start" in tools[name] and "unsafe_cut_end" in tools[name]
    p = cli.build_parser()
    sub = next(a for a in p._actions if a.dest == "_cmd" or getattr(a, "choices", None))
    assert "unsafe_cut_start" in sub.choices["get-transcript"].description
    got = _mcp("get_transcript", {"source": str(f)})
    assert "unsafe_cut_end" in json.dumps(got, default=str)
