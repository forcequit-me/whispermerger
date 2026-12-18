"""Ticked tracks of one file with the same speaker name (#43), such as a raw and a processed recording of
one microphone: their lines get the name with the track number, the merge doesn't compare them with each
other, and the number goes again once the other one is removed. The rule, the merge, the server's
Transcribe & Merge and Batch, the CLI and MCP, and the page's own code (run in Node)."""

import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import actions
import cli
from app import fillers, routes
from app.batch import Status
from app.jobs import JobStatus
from app.merge import BackchannelRender, MergeOptions, merge
from app.speaker_names import dropped_label, other_speaker, track_names
from tests.test_actions import _mcp, _until, api  # noqa: F401  (api is a fixture)
from tests.test_api import _add, client  # noqa: F401  (client is a fixture)
from tests.test_fillers import _node, _page_fn
from tests.test_merge import seg, wx

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")

# What each track of the three-track file says: a guest, and one host on two microphones.
SAID = {
    0: [seg(0.0, 1.5, "so what did you think of the whole thing")],
    1: [seg(0.3, 0.8, "it went well"), seg(1.6, 1.9, "thanks again for coming")],
    2: [seg(0.3, 0.8, "it went well"), seg(1.6, 1.9, "thanks again for coming")],
}


def _stand_in(wav, **_kw):
    """The transcription stand-in: each track's lines by its number, tracks 1 and 3 English, 2 German."""
    n = int(Path(wav).stem.rsplit("_", 1)[1])
    return {"segments": copy.deepcopy(SAID[n]), "language": ["en", "de", "en"][n]}


@pytest.fixture(autouse=True)
def _stubbed(api, monkeypatch):  # noqa: F811
    """Every run transcribes with the stand-in, never the speech library."""
    monkeypatch.setattr(routes.api, "transcribe_track", _stand_in)


@pytest.fixture(scope="module")
def three_tracks(tmp_path_factory) -> str:
    out = tmp_path_factory.mktemp("media") / "three.mkv"
    subprocess.run(["ffmpeg", "-y", *sum((["-f", "lavfi", "-i", f"sine=frequency={f}:duration=2"]
                                          for f in (300, 440, 440)), []),
                    "-map", "0:a", "-map", "1:a", "-map", "2:a", "-c:a", "pcm_s16le", str(out)],
                   check=True, capture_output=True)
    return str(out)


# --- the rule -----------------------------------------------------------------------------------------

NAMED = [   # (name, ticked) of tracks 1, 2, ... -> the names their lines get
    ([("Guest", True), ("Host", True), ("Host", True)], ["Guest", "Host (track 2)", "Host (track 3)"]),
    ([("Host", True), (" hOsT  ", True)], ["Host (track 1)", "hOsT (track 2)"]),
    ([("Host", True), ("Host", True), ("HOST", True)], ["Host (track 1)", "Host (track 2)", "HOST (track 3)"]),
    ([("Host", True), ("Host", False)], ["Host", "Host"]),                        # unticked: doesn't count
    ([("Host", False), ("Host", True), ("Host", True)], ["Host", "Host (track 2)", "Host (track 3)"]),
    ([("Host", True), ("Guest", True), ("Host 2", True)], ["Host", "Guest", "Host 2"]),
    ([(" Host ", True), ("Guest", True)], [" Host ", "Guest"]),                   # no clash: exactly as typed
    ([("Host (track 2)", True), ("Guest", True)], ["Host (track 2)", "Guest"]),
    # two pairs at once
    ([("A", True), ("B", True), ("a", True), ("b", True)],
     ["A (track 1)", "B (track 2)", "a (track 3)", "b (track 4)"]),
    # a label that is another track's typed name
    ([("host (TRACK 2)", True), ("Host", True), ("Host", True)],
     ["host (TRACK 2)", "Host (track 2) (track 2)", "Host (track 3)"]),
    ([("Host (track 2)", False), ("Host", True), ("Host", True)],
     ["Host (track 2)", "Host (track 2)", "Host (track 3)"]),
    ([("", True), (" ", True)], ["(track 1)", "(track 2)"]),
    ([("Guest", True), ("Host (track 2)", True), ("Host (track 2)", True)],
     ["Guest", "Host (track 2) (track 2)", "Host (track 2) (track 3)"]),
]


@pytest.mark.parametrize("tracks,names", NAMED)
def test_the_names_the_tracks_get(tracks, names):
    assert track_names([(k, n, t) for k, (n, t) in enumerate(tracks, 1)]) == names


def _merged(*files, languages=None, lines=None):
    """A transcript of `files` (each a list of its tracks' names, None for an unticked "Host"), with one
    line per distinct name unless `lines` (names) says which."""
    sources = [{"filename": f"{n}.mkv", "duration": 10.0, "tracks": [
        {"track_index": k, "speaker": s or "Host", "selected": s is not None} for k, s in enumerate(f)]}
        for n, f in enumerate(files)]
    names = list(dict.fromkeys(s for f in files for s in f if s)) if lines is None else lines
    return {"version": "1.0", "sources": sources,
            "languages": [{"speaker": s, "language": "en"} for f in files for s in f if s],
            "segments": [{"speaker": s, "start": float(k), "end": k + 0.5, "text": "hi", "words": [], "flags": []}
                         for k, s in enumerate(names)]}


DROPS = [   # (transcript, the speaker removed, what that renames)
    (_merged(["Guest", "Host (track 2)", "Host (track 3)"]), "Host (track 3)", ["Host (track 2)", "Host"]),
    (_merged(["Guest", "Host (track 2)", "Host (track 3)"]), "Host (track 2)", ["Host (track 3)", "Host"]),
    (_merged(["Host (track 1)", "hOsT (track 2)"]), "Host (track 1)", ["hOsT (track 2)", "hOsT"]),
    (_merged(["Guest", "Host (track 2)", "Host (track 3)"]), "Guest", None),                # both still there
    (_merged(["Host (track 1)", "Host (track 2)", "Host (track 3)"]), "Host (track 2)", None),
    (_merged(["Host (track 1)", "Host (track 2)", "Host (track 3)"], lines=["Host (track 1)", "Host (track 2)"]),
     "Host (track 2)", ["Host (track 1)", "Host"]),                                          # the third: gone before
    # typed names that only look like labels
    (_merged(["Guest", "Host (track 2)"]), "Guest", None),
    (_merged(["Host", "Host (track 2)"]), "Host", None),
    (_merged(["Host (track 3)", "Guest", "Host (track 1)"]), "Host (track 3)", None),        # not their own numbers
    # a typed name equal to a label: the real label still finds its name, the typed one stays
    (_merged(["Host (track 2)", "Host (track 2) (track 2)", "Host (track 3)"]), "Host (track 3)",
     ["Host (track 2) (track 2)", "Host"]),
    (_merged(["Host (track 2)", "Host (track 2) (track 2)", "Host (track 3)"]), "Host (track 2)", None),
    (_merged(["Host (track 2)", "Host (track 2) (track 2)", "Host (track 3)"]), "Host (track 2) (track 2)",
     ["Host (track 3)", "Host"]),
    # two tracks both typed as a label, one of them the track of that number: their typed name comes back
    (_merged(["Guest", "Host (track 2) (track 2)", "Host (track 2) (track 3)"]), "Host (track 2) (track 3)",
     ["Host (track 2) (track 2)", "Host (track 2)"]),
    (_merged(["Guest", "Host (track 2) (track 2)", "Host (track 2) (track 3)"]), "Host (track 2) (track 2)",
     ["Host (track 2) (track 3)", "Host (track 2)"]),
    # another track of the file has the plain name by now; an unticked one doesn't count
    (_merged(["Host", "Host (track 2)", "Host (track 3)"]), "Host (track 3)", None),
    (_merged([None, "Host (track 2)", "Host (track 3)"]), "Host (track 3)", ["Host (track 2)", "Host"]),
    # joined files: the other file's Host is the same person
    (_merged(["Host (track 1)", "Host (track 2)"], ["Host", "Guest"]), "Host (track 1)", ["Host (track 2)", "Host"]),
    (_merged(["Guest", "Host (track 2)", "Host (track 3)"], ["Guest", "Host (track 2)", "Host (track 3)"]),
     "Host (track 3)", ["Host (track 2)", "Host"]),
    # no files recorded (an SRT, say): the names are all there is to go by
    ({"segments": _merged(["Host (track 4)", "Host (track 7)"])["segments"]}, "Host (track 7)", ["Host (track 4)", "Host"]),
    ({"segments": _merged(["Host", "Host (track 4)", "Host (track 7)"])["segments"]}, "Host (track 7)", None),
    ({"segments": _merged(["Guest", "Host (track 4)"])["segments"]}, "Guest", None),
]


def _without(merged, speaker):
    return {**copy.deepcopy(merged), "segments": [s for s in copy.deepcopy(merged["segments"]) if s["speaker"] != speaker]}


@pytest.mark.parametrize("merged,removed,renames", DROPS)
def test_the_number_goes_once_one_is_left(merged, removed, renames):
    got = dropped_label(_without(merged, removed), removed)
    assert (list(got) if got else None) == renames


# --- the merge ----------------------------------------------------------------------------------------

def _flags(out):
    return {(s.speaker, s.start): s.flags for s in out.segments}


def test_same_named_tracks_are_not_compared_but_the_third_is_with_both():
    guest = wx(seg(0.0, 6.0, "I was explaining the whole thing in detail"), seg(20.0, 24.0, "right so here we go again"))
    mic = lambda: wx(seg(2.0, 2.5, "yeah"), seg(8.0, 12.0, "that is how it went in the end"),
                     seg(20.1, 24.1, "right so here we go again"), seg(30.0, 34.0, "one more thing from me"))
    other = wx(seg(8.0, 12.0, "that is how it went in the end"), seg(30.0, 34.0, "something else entirely here"))
    names = ["Guest", "Host (track 2)", "Host (track 3)"]
    f = _flags(merge([guest, mic(), mic()], names, voices=[None, "host", "host"]))
    for n in names[1:]:
        assert f[n, 2.0] == ["backchannel"] and f[n, 8.0] == [] and f[n, 20.1] == ["bleed_suspected"]
    assert f["Guest", 20.0] == ["bleed_suspected"]
    # without it (two people), the same lines are marked; and a track of another voice is still compared
    assert _flags(merge([guest, mic(), mic()], names))["Host (track 2)", 8.0] == ["bleed_suspected"]
    f = _flags(merge([other, mic(), mic()], names, voices=[None, "host", "host"]))
    assert f["Host (track 3)", 8.0] == ["bleed_suspected"] and f["Host (track 2)", 30.0] == ["overlap"]


def test_one_voice_is_never_a_backchannel_of_itself():
    raw = wx(seg(0.0, 6.0, "I was explaining the whole thing yeah"))
    processed = wx(seg(5.0, 5.5, "yeah"))                                    # the other mic split the line
    out = merge([raw, processed], ["Host (track 1)", "Host (track 2)"], voices=["host", "host"],
                options=MergeOptions(backchannel_render=BackchannelRender.SKIP))
    assert [s.text for s in out.segments] == ["I was explaining the whole thing yeah", "yeah"]
    # "Picks up bleed from" between them does nothing
    text = "lets go ahead and merge this branch now"
    out = merge([wx(seg(0.0, 3.0, text)), wx(seg(0.1, 3.1, text))], ["Host (track 1)", "Host (track 2)"],
                voices=["host", "host"], bleed_from=[[], [0]], rms_fn=lambda i, s, e: [0.9, 0.1][i])
    assert [s.flags for s in out.segments] == [[], []]


def test_safe_cut_times_come_from_each_ones_own_track_and_ignore_the_same_voice():
    """The same words on two microphones, a moment apart: neither holds back the other's cut, and each
    edge moves by its own track's silence. Another speaker's line still does."""
    silence = lambda i, t, side: t + [0.03, 0.1, 0.2][i] * (-1 if side == "start" else 1)
    args = ([wx(seg(5.15, 7.0, "and then")), wx(seg(1.0, 2.0, "well"), seg(4.0, 5.0, "no")),
             wx(seg(1.05, 2.05, "well"), seg(4.0, 5.0, "no"))], ["Guest", "Host (track 2)", "Host (track 3)"])
    cuts = {(s.speaker, s.start): (s.safe_start, s.safe_end, s.flags)
            for s in merge(*args, silence_fn=silence, voices=[None, "host", "host"]).segments}
    assert cuts["Host (track 2)", 1.0] == (0.9, 2.1, [])
    assert cuts["Host (track 3)", 1.05] == (0.85, 2.25, [])
    assert cuts["Host (track 2)", 4.0] == (3.9, 5.1, [])
    assert cuts["Host (track 3)", 4.0] == (3.8, 5.0, ["unsafe_cut_end"])       # 5.2 would be in the guest's line


def test_a_number_edge_widens_up_to_its_own_tracks_next_line():
    """Widening reads its own track's sound, and stops at that track's next line, not the other one's."""
    lines = lambda: wx(seg(0.0, 1.0, "it was 10"), seg(1.8, 2.5, "so"))
    out = merge([lines(), wx(seg(0.0, 1.0, "it was 10"), seg(1.4, 2.5, "so"))], ["Host (track 1)", "Host (track 2)"],
                sound_end_fn=lambda i, t, side: t + [0.6, 0.9][i], voices=["host", "host"])
    assert {s.speaker: s.end for s in out.segments if s.start == 0.0} == {"Host (track 1)": 1.6, "Host (track 2)": 1.4}


# --- the server ---------------------------------------------------------------------------------------

def _sel(item, names, ticked=(True, True, True), sequence=0):
    return {"file_id": item["file_id"], "sequence": sequence,
            "tracks": [{"track_index": t["track_index"], "speaker": n, "selected": s}
                       for t, n, s in zip(item["source"]["tracks"], names, ticked)]}


def _run(client, *sources, **body):  # noqa: F811
    r = client.post("/api/transcribe", json={"sources": list(sources), **body})
    assert r.status_code == 200
    job = client.app.state.jobs.get(r.json()["job_id"])
    _until(lambda: job.status is JobStatus.DONE)
    return client.get(f"/api/result/{job.id}").json()


def _speakers(merged):
    return sorted({s["speaker"] for s in merged["segments"]})


def test_transcribe_labels_same_named_tracks_and_their_lines_carry_no_marks_from_each_other(client, three_tracks):  # noqa: F811
    item = _add(client, three_tracks)[0]
    m = _run(client, _sel(item, ["Guest", "Host", " host "]))
    both = ["Host (track 2)", "host (track 3)"]
    assert _speakers(m) == ["Guest", *both]
    assert [t["speaker"] for t in m["sources"][0]["tracks"]] == ["Guest", *both]
    assert [x["speaker"] for x in m["languages"]] == ["Guest", *both]
    marks = [(s["speaker"], s["text"], [f for f in s["flags"] if not f.startswith("unsafe_cut")]) for s in m["segments"]]
    for n in both:                                                           # marked against the guest only
        assert (n, "(it went well)", ["backchannel"]) in marks and (n, "thanks again for coming", []) in marks
    assert set(m["segments"][0]) <= {"speaker", "start", "end", "text", "words", "flags", "safe_start", "safe_end"}
    assert set(m["sources"][0]["tracks"][1]) == {"track_index", "speaker", "selected"}       # the format as it was
    # each one's filler words: the list of its own track's language
    lists = {"en": ["it"], "de": ["well"]}
    assert [fillers.line_words(m, {"speaker": n, "start": 0.3}, lists, []) for n in both] == [{"well"}, {"it"}]


def test_names_that_dont_clash_run_as_before(client, three_tracks):  # noqa: F811
    item = _add(client, three_tracks)[0]
    m = _run(client, _sel(item, ["Host", "Guest", "Host"], ticked=(True, True, False)))      # unticked duplicate
    assert _speakers(m) == ["Guest", "Host"]
    m = _run(client, _sel(item, ["Guest", "Host", "Other"]))                                 # two people: compared
    assert [s["flags"][0] for s in m["segments"] if s["text"].startswith("thanks")] == ["bleed_suspected"] * 2


def test_the_same_name_across_joined_files_stays_one_person(client, three_tracks, two_stream_file):  # noqa: F811
    three, two = _add(client, three_tracks)[0], _add(client, two_stream_file)[0]
    m = _run(client, _sel(three, ["Guest", "Host", "Cam"]), _sel(two, ["Host", "Guest"], sequence=1))
    assert _speakers(m) == ["Cam", "Guest", "Host"]
    # the clash is per file: the second file's only Host keeps the plain name
    m = _run(client, _sel(three, ["Guest", "Host", "Host"]), _sel(two, ["Guest", "Host"], sequence=1))
    assert _speakers(m) == ["Guest", "Host", "Host (track 2)", "Host (track 3)"]


@pytest.mark.parametrize("per_file", [True, False])
def test_batch_labels_them_too(client, three_tracks, tmp_path, per_file):  # noqa: F811
    item = _add(client, three_tracks)[0]
    r = client.post("/api/batch", json={"output_mode": "folder", "output_folder": str(tmp_path), "projects": [
        {"name": "Talk", "per_file": per_file, "formats": ["txt"], "sources": [_sel(item, ["Guest", "Host", "Host"])]}]})
    assert r.status_code == 200
    b = client.app.state.batches.get(r.json()["batch_id"])
    _until(lambda: b.status is Status.DONE)
    text = next(tmp_path.rglob("*.txt")).read_text("utf-8")
    assert "Host (track 2): thanks again for coming" in text and "Host (track 3): thanks again for coming" in text
    where = "/file/0/result" if per_file else "/result"
    m = client.get(f"/api/batch/{b.id}/project/0{where}").json()["merged"]
    assert all("bleed_suspected" not in s["flags"] for s in m["segments"])


# --- the CLI and MCP ----------------------------------------------------------------------------------

def test_cli_and_mcp_run_both_tracks_then_remove_one(api, three_tracks, capsys):  # noqa: F811
    assert cli.main(["--json", "transcribe", three_tracks, "--names", "Guest,Host,host", "--wait"]) == 0
    job = json.loads(capsys.readouterr().out)["job_id"]
    assert actions.get_transcript(job)["speakers"] == ["Guest", "Host (track 2)", "host (track 3)"]
    assert cli.main(["--json", "edit-lines", job, "--remove-speaker", "host (track 3)"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "changed_lines": 2, "lines": 3, "renamed": {"from": "Host (track 2)", "to": "Host"}}
    m = actions.get_transcript(job, full=True)
    assert _speakers(m) == ["Guest", "Host"]
    assert [t["speaker"] for t in m["sources"][0]["tracks"]] == ["Guest", "Host", "host (track 3)"]
    assert [x["speaker"] for x in m["languages"]] == ["Guest", "Host", "host (track 3)"]
    assert fillers.line_words(m, m["segments"][1], {"de": ["well"], "en": []}, []) == {"well"}   # still track 2's

    _mcp("transcribe", {"paths": [three_tracks], "names": ["Guest", "Host", "Host"], "wait": True})
    b = actions.run_batch([three_tracks], names=["Guest", "Host", "Host"], wait=True)["batch_id"]
    _mcp("edit_lines", {"source": b, "file": 1, "remove_speaker": "Host (track 2)"})
    assert actions.get_transcript(b, file=1)["speakers"] == ["Guest", "Host"]


def test_remove_speaker_refuses_an_unknown_name_and_company(api, tmp_path):  # noqa: F811
    f = tmp_path / "talk.json"
    f.write_text(json.dumps(_merged(["Guest", "Host (track 2)"])), "utf-8")
    edit = lambda **kw: actions.edit_lines(str(f), out=str(tmp_path / "e.json"), **kw)
    with pytest.raises(actions.ActionError, match=r"no speaker 'Host' \(speakers: Guest, Host \(track 2\)\)") as e:
        edit(remove_speaker="Host")
    assert "Host" not in e.value.logged
    for other in ({"line": 0, "delete": True}, {"rename_from": "Guest", "rename_to": "Ana"}, {"add_after": 0}, {"text": "x"}):
        with pytest.raises(actions.ActionError, match="remove_speaker goes alone"):
            edit(remove_speaker="Guest", **other)
    assert not (tmp_path / "e.json").exists()
    assert edit(remove_speaker="Guest") == {"changed_lines": 1, "lines": 1, "file": str((tmp_path / "e.json").resolve())}
    left = json.loads((tmp_path / "e.json").read_text("utf-8"))
    assert _speakers(left) == ["Host (track 2)"]                              # typed, not a label: stays


# --- the page -----------------------------------------------------------------------------------------

PAGE = None


def _page() -> str:
    """The page's own code for names, renames and removals, with a stand-in editor."""
    global PAGE
    if PAGE is None:
        from tests.test_fillers import APP_JS
        line = lambda start: next(ln for ln in APP_JS.read_text("utf-8").splitlines() if ln.startswith(start))
        src = APP_JS.read_text("utf-8").replace("\r\n", "\n")
        a = src.index("const trackOf = ")
        PAGE = "\n".join([line("const nameKey ="), line("const tickedTracks ="), src[a:src.index(";\n", a) + 1]]
                         + [_page_fn(n) for n in ("trackNames", "plainNames", "droppedLabel", "distinctSpeakers",
                                                  "renameSpeaker", "renameInEditor", "otherSpeaker", "askToRename",
                                                  "renameTrackInResult", "speakerInput")]) + """
const asked = []; let answer = true;                        // the confirm box's questions, and what is answered
const confirmBox = async (text) => { asked.push(text); return answer; };
const box = { _disabled: new Set() };
const $ = () => box, renderEditor = () => { box.drawn = (box.drawn || 0) + 1; };
// What Remove speaker does once it is confirmed (buildToolbar).
function remove(spk) {
  box._merged.segments = box._merged.segments.filter((s) => s.speaker !== spk);
  const label = droppedLabel(box._merged, spk);
  if (label) renameInEditor(box, ...label);
}
const state = () => structuredClone({ lines: box._merged.segments.map((s) => s.speaker), map: box._preview.trackOf,
  off: [...box._disabled], tracks: box._merged.sources[0].tracks.map((t) => t.speaker),
  languages: box._merged.languages.map((x) => x.speaker) });
function load(merged, item) {
  box._merged = merged; box._disabled = new Set(); box._ran = [item]; box._preview = { trackOf: trackOf(merged) };
}
const out = [];
"""
    return PAGE


def _js(script: str):
    return _node(_page() + f"(async () => {{{script}\nprocess.stdout.write(JSON.stringify(out)); }})();")


@needs_node
def test_the_page_names_the_tracks_and_drops_the_number_as_the_server_does():
    named = [[{"track_index": k, "speaker": n, "selected": t} for k, (n, t) in enumerate(tracks)] for tracks, _ in NAMED]
    assert _js(f"for (const t of {json.dumps(named)}) out.push(trackNames(t));") == [names for _, names in NAMED]
    drops = [[_without(m, r), r] for m, r, _ in DROPS]
    assert _js(f"for (const [m, r] of {json.dumps(drops)}) out.push(droppedLabel(m, r));") == [d[2] for d in DROPS]


@needs_node
def test_removing_one_in_the_page_renames_the_other_everywhere():
    m = _merged(["Guest", "Host (track 2)", "Host (track 3)"])
    out = _js(f"""
load({json.dumps(m)}, {{}});
out.push(state());
box._disabled.add("Host (track 2)");            // excluded with its Include toggle: stays so under its new name
remove("Host (track 3)"); out.push(state());""")
    assert out[0]["map"] == {"Guest": 0, "Host (track 2)": 1, "Host (track 3)": 2}
    assert out[1]["lines"] == ["Guest", "Host"] and out[1]["off"] == ["Host"]
    assert out[1]["map"] == {"Guest": 0, "Host": 1, "Host (track 3)": 2}       # a new line still plays track 2
    assert out[1]["tracks"] == out[1]["languages"] == ["Guest", "Host", "Host (track 3)"]


@needs_node
def test_a_tracks_name_box_renames_that_tracks_lines_only():
    m = _merged(["Guest", "Host (track 2)", "Host (track 3)"])
    out = _js(f"""
const M = {json.dumps(m)}, item = {{}};
const typed = {{}};
const type = (k, speaker) => {{ renameTrackInResult(item, {{ track_index: k, speaker }}, typed[k] ?? "Host"); typed[k] = speaker; }};
load(structuredClone(M), item);
type(2, "Ana"); out.push(state());                                   // track 3 only
type(1, "ana "); out.push(state());                                  // the same name again: kept apart
type(1, "Bob"); out.push(state());                                   // from the name with the number on it again
load(structuredClone(M), item); delete typed[1]; delete typed[2];
type(1, "HOST"); out.push(state());                                  // still track 3's name
remove("Host (track 3)"); out.push(state());
type(2, "Nobody"); out.push(state());                                // a track with no lines left
type(1, "Ana"); out.push(state());                                   // after the number has gone
renameTrackInResult({{}}, {{ track_index: 1, speaker: "X" }}, "Ana"); out.push(state());      // a file added since""")
    lines = [s["lines"] for s in out]
    assert lines[0] == ["Guest", "Host (track 2)", "Ana"]
    assert lines[1] == ["Guest", "ana (track 2)", "Ana"]
    assert out[1]["map"] == {"Guest": 0, "ana (track 2)": 1, "Ana": 2}
    assert lines[2] == ["Guest", "Bob", "Ana"]
    assert lines[3] == ["Guest", "HOST (track 2)", "Host (track 3)"]
    assert lines[4] == lines[5] == ["Guest", "HOST"]
    assert lines[6] == lines[7] == ["Guest", "Ana"] and out[6]["map"]["Ana"] == 1


@needs_node
def test_a_name_box_renames_a_track_typed_with_its_own_number():
    """Tracks 2 and 3 both typed "Host (track 2)": track 2's lines are "Host (track 2) (track 2)", and its box,
    which says "Host (track 2)", renames them."""
    m = _merged(["Guest", "Host (track 2) (track 2)", "Host (track 2) (track 3)"])
    out = _js(f"""
const item = {{}}; load({json.dumps(m)}, item);
renameTrackInResult(item, {{ track_index: 1, speaker: "Ana" }}, "Host (track 2)"); out.push(state().lines);""")
    assert out == [["Guest", "Ana", "Host (track 2) (track 3)"]]


@needs_node
def test_a_name_box_never_writes_over_a_name_given_another_way_since():
    """Joined files with the same names: one file's box renames the person in both, and the other file's box,
    which still says the old name, then leaves the new one alone. So does a box after Rename globally."""
    out = _js(f"""
const a = {{}}, b = {{}};
load({json.dumps(_merged(["Speaker 1", "Speaker 2"], ["Speaker 1", "Speaker 2"]))}, a); box._ran = [a, b];
renameTrackInResult(a, {{ track_index: 0, speaker: "Ana" }}, "Speaker 1"); out.push(state().lines);
renameTrackInResult(b, {{ track_index: 0, speaker: "Bob" }}, "Speaker 1"); out.push(state().lines);
renameInEditor(box, "Ana", "Speaker 2");
renameTrackInResult(a, {{ track_index: 0, speaker: "Cam" }}, "Ana"); out.push(state().lines);""")
    assert out == [["Ana", "Speaker 2"], ["Ana", "Speaker 2"], ["Speaker 2", "Speaker 2"]]


@needs_node
def test_a_rename_into_another_speaker_keeps_that_ones_toggle_and_track():
    m = _merged(["Guest", "Host (track 2)", "Host (track 3)"])
    out = _js(f"""
load({json.dumps(m)}, {{}});
box._disabled.add("Guest");
renameInEditor(box, "Guest", "Host (track 2)"); out.push(state());""")
    assert out[0]["lines"] == ["Host (track 2)", "Host (track 2)", "Host (track 3)"] and out[0]["off"] == []
    assert out[0]["map"] == {"Host (track 2)": 1, "Host (track 3)": 2}


@needs_node
def test_an_unticked_tracks_name_box_leaves_the_ticked_ones_lines_alone():
    m = _merged([None, "Host", "Guest"])
    out = _js(f"""
const item = {{}};
load({json.dumps(m)}, item);
renameTrackInResult(item, {{ track_index: 0, speaker: "Spare" }}, "Host"); out.push(state());""")
    assert out[0]["lines"] == ["Host", "Guest"]


# --- a rename to a name another speaker has ----------------------------------------------------------------

OTHERS = [   # speakers, renamed, new name -> the other speaker it would join
    (["Guest", "Host"], "Guest", "Host", "Host"),
    (["Guest", "Host"], "Guest", " hOST ", "Host"),
    (["Guest", "host", "Host"], "Guest", "Host", "Host"),      # the one spelled so comes first
    (["Guest", "Host"], "Guest", "Ana", None),
    (["Guest", "Host"], "Host", "host", None),                 # its own name, spelled another way
    (["host", "Host"], "host", "Host", "Host"),
]


def test_which_speaker_a_rename_would_join():
    assert [other_speaker(s, old, new) for s, old, new, _ in OTHERS] == [o[3] for o in OTHERS]


@needs_node
def test_the_page_finds_the_same_one():
    asks = [[{"segments": [{"speaker": n} for n in s]}, old, new] for s, old, new, _ in OTHERS]
    assert _js(f"for (const a of {json.dumps(asks)}) out.push(otherSpeaker(...a));") == [o[3] for o in OTHERS]


@needs_node
def test_rename_globally_asks_before_it_joins_two_speakers_and_cancel_changes_nothing():
    m = _merged(["Guest", "Host", "Ana"], lines=["Guest", "Host", "Guest", "Ana"])
    out = _js(f"""
load({json.dumps(m)}, {{}});
out.push(await askToRename(box, "Guest", "Bob"), asked.length);           // nobody's name: no question
answer = false;
out.push(await askToRename(box, "Bob", "host"), state().lines, asked);
answer = true;
out.push(await askToRename(box, "Bob", "host"), state().lines);""")
    assert out[:2] == [True, 0]
    assert out[2] is False and out[3] == ["Bob", "Host", "Bob", "Ana"]
    text = out[4][0]
    assert '"Bob" (2 lines)' in text and '"Host" (1 line)' in text and "can't be separated again" in text
    assert out[5] is True and out[6] == ["Host", "Host", "Host", "Ana"]       # spelled as the other one's lines


@needs_node
def test_a_name_box_asks_before_it_joins_another_files_speaker_and_cancel_puts_the_name_back():
    out = _js(f"""
globalThis.Event = class {{}};
const el = (tag, props) => ({{ ...props, dispatchEvent() {{ this.oninput(); }} }});
const a = {{}}, b = {{}}, t = {{ track_index: 1, speaker: "Guest" }};
load({json.dumps(_merged(["Host", "Guest"], ["Ana", "Bo"]))}, a); box._ran = [a, b];
const input = eval("(" + speakerInput + ")")(a, t);
const type = async (v) => {{ input.onfocus(); input.value = v; input.oninput(); await input.onchange(); }};
answer = false;
await type("Ana"); out.push(input.value, t.speaker, state().lines, asked.length, input._was);
answer = true;
await type("Ana"); out.push(input.value, t.speaker, state().lines, asked.length);
await type("Cam"); out.push(state().lines, asked.length);                   // no one else's name: no question""")
    assert out[:5] == ["Guest", "Guest", ["Host", "Guest", "Ana", "Bo"], 1, "Guest"]
    assert out[5:9] == ["Ana", "Ana", ["Host", "Ana", "Ana", "Bo"], 2]
    assert out[9:] == [["Host", "Cam", "Cam", "Bo"], 2]


def test_edit_lines_refuses_a_rename_that_joins_two_speakers_unless_told(api, tmp_path, capsys):  # noqa: F811
    src, out = tmp_path / "t.json", tmp_path / "e.json"
    src.write_text(json.dumps(_merged(["Guest", "Host"], lines=["Guest", "Host", "Host"])), "utf-8")
    rename = ["edit-lines", str(src), "--out", str(out), "--rename-from", "Guest", "--rename-to", "host "]
    assert cli.main(rename) == 1
    err = capsys.readouterr().err
    assert "another speaker is already called 'Host'" in err and "'Guest' has 1 line, 'Host' has 2 lines" in err
    assert "--join-speakers" in err and not out.exists()
    with pytest.raises(Exception, match="already called 'Host'"):
        _mcp("edit_lines", dict(source=str(src), out=str(out), rename_from="Guest", rename_to="Host"))
    assert not out.exists()
    assert cli.main([*rename, "--join-speakers"]) == 0
    m = json.loads(out.read_text("utf-8"))
    assert [s["speaker"] for s in m["segments"]] == ["Host"] * 3              # spelled as the other one's lines
    assert [t["speaker"] for t in m["sources"][0]["tracks"]] == ["Host", "Host"]
    _mcp("edit_lines", dict(source=str(src), out=str(out), rename_from="Host", rename_to="HOST"))    # its own name: no question
    _mcp("edit_lines", dict(source=str(src), out=str(out), line=0, speaker="Host"))                  # one line: not a rename
    assert [s["speaker"] for s in json.loads(out.read_text("utf-8"))["segments"]] == ["Host"] * 3
