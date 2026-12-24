"""A JSON file names only speakers who have lines in it: the track and the recorded language of any other
speaker stay in their lists without a name, and the file opens again as any other."""

import copy
import json
from pathlib import Path

import pytest

from app import fillers, language_check, modelstore, routes
from app.speaker_names import dropped_label, only_speaking
from tests.test_actions import api  # noqa: F401  (a fixture)
from tests.test_export_leave_out import _page_sends, needs_node
from tests.test_fillers import APP_JS, _node, _page_fn
from tests.test_same_speaker_name import _js, _merged

import actions


def _names(merged: dict) -> tuple[list, list]:
    return ([t["speaker"] for src in merged["sources"] for t in src["tracks"]],
            [x["speaker"] for x in merged.get("languages", [])])


def _read(path) -> dict:
    return json.loads(Path(path).read_text("utf-8"))


def _json(source, out, **kw) -> dict:
    return _read(actions.export(str(source), out=str(out), formats=["json"], filename="x", **kw)["files"][0])


@pytest.fixture
def talk(tmp_path) -> Path:
    """Ana (English), Bruno (Portuguese) and Carla (German), a line each."""
    m = _merged(["Ana", "Bruno", "Carla"])
    for x, lang in zip(m["languages"], ("en", "pt", "de")):
        x.update(language=lang, heard="fr", heard_confidence=0.9)
    m["sources"][0]["tracks"][2]["bleed_from"] = [0]
    f = tmp_path / "talk.json"
    f.write_text(json.dumps(m), "utf-8")
    return f


# --- writing ------------------------------------------------------------------------------------------

@needs_node
def test_a_speaker_left_out_isnt_named_by_the_action_or_by_the_page(api, talk, tmp_path):  # noqa: F811
    whole = _read(talk)
    page = api.post("/api/export?format=json", json={"merged": _page_sends(whole, ["Bruno"]), "filename": "x"}).json()
    for got in (_json(talk, tmp_path / "out", leave_out_speakers=["Bruno"]), page):
        assert "Bruno" not in json.dumps(got)
        assert _names(got) == (["Ana", "", "Carla"], ["Ana", "", "Carla"])
        tracks = got["sources"][0]["tracks"]
        assert [t["track_index"] for t in tracks] == [0, 1, 2] and tracks[2]["bleed_from"] == [0]
        assert got["languages"][2]["heard"] == "fr" and got["sources"][0]["filename"] == "0.mkv"
    assert _names(_json(talk, tmp_path / "out")) == _names(whole)            # everyone speaks: everyone is named


def test_a_job_keeps_every_name_and_its_file_only_those_with_lines(api, two_stream_file, tmp_path):  # noqa: F811
    job = actions.transcribe([str(two_stream_file)], names=["Host", "Guest"], language="en", wait=True)["job_id"]
    actions.edit_lines(job, remove_speaker="Guest")
    kept = actions.get_transcript(job, full=True)
    assert _names(kept)[0] == ["Host", "Guest"]
    assert _names(_json(job, tmp_path))[0] == ["Host", ""]
    assert actions.get_transcript(job, full=True) == kept


@pytest.mark.parametrize("per_file", [True, False])
def test_who_never_spoke_isnt_named_by_transcribe_or_batch(api, monkeypatch, two_stream_file, tmp_path, per_file):  # noqa: F811
    def stub(wav, **_kw):
        said = [{"start": 0.0, "end": 1.0, "text": "hello", "words": []}] if wav.endswith("_1.wav") else []
        return {"language": "en", "segments": said}
    monkeypatch.setattr(routes.api, "transcribe_track", stub)
    f = str(two_stream_file)
    out, = actions.transcribe([f], names=["Quiet", "Guest"], out=str(tmp_path / "one"), formats=["json"])["files"]
    actions.run_batch([f], names=["Quiet", "Guest"], out=str(tmp_path / "batch"), formats=["json"], per_file=per_file, wait=True)
    batch, = (tmp_path / "batch").rglob("*.json")
    for got in (_read(out), _read(batch)):
        assert _names(got) == (["", "Guest"], ["", "Guest"])


def test_a_speaker_whose_lines_the_filler_setting_took_isnt_named(api, talk, tmp_path):  # noqa: F811
    m = _read(talk)
    m["segments"][0]["text"] = "Um."
    talk.write_text(json.dumps(m), "utf-8")
    modelstore.set_remove_fillers(True)
    assert _names(_json(talk, tmp_path / "out"))[0] == ["", "Bruno", "Carla"]
    assert _names(_json(talk, tmp_path / "out", raw=True))[0] == ["Ana", "Bruno", "Carla"]


def test_the_edited_copy(api, talk, tmp_path):  # noqa: F811
    m = _read(talk)
    m["language_warning"] = "Bruno sounds like French"      # as in a saved `get-transcript --full --json`
    talk.write_text(json.dumps(m), "utf-8")
    copy_ = tmp_path / "copy.json"
    actions.edit_lines(str(talk), remove_speaker="Bruno", out=str(copy_))
    assert "Bruno" not in copy_.read_text("utf-8")
    assert _names(_read(copy_)) == (["Ana", "", "Carla"], ["Ana", "", "Carla"])
    actions.edit_lines(str(copy_), rename_from="Carla", rename_to="Dora")            # again, in place
    assert _names(_read(copy_)) == (["Ana", "", "Dora"], ["Ana", "", "Dora"])
    assert _read(talk) == m


def test_the_preview_is_still_cut_from_the_file(api, talk, tmp_path):  # noqa: F811
    """Its first lines have fewer speakers than the whole file."""
    m = _read(talk)
    line = lambda k, who: {"speaker": who, "start": float(k), "end": k + 0.5, "text": f"line {k}", "words": [], "flags": []}
    m["segments"] = [line(k, "Ana") for k in range(9)] + [line(9, "Carla"), line(10, "Ana"), line(11, "Bruno")]
    talk.write_text(json.dumps(m), "utf-8")
    for off, last in ((None, 12), (["Bruno"], 11)):
        p, = actions.export(str(talk), formats=["json"], preview=True, leave_out_speakers=off)["previews"]
        written = Path(actions.export(str(talk), out=str(tmp_path / "o"), formats=["json"], leave_out_speakers=off)["files"][0])
        assert p["sample"] in written.read_text("utf-8")
        assert p["sample"].lstrip().startswith("{") and "sources" not in p["sample"] and "track_index" not in p["sample"]
        shown = json.loads("[" + p["sample"] + "]") if not p["cut_short"] else None
        assert shown is None or [s["start"] for s in shown] == [float(k) for k in range(p["first_line"] - 1, p["last_line"])]
        assert p["lines"] == last


def test_names_are_matched_as_the_lines_have_them():
    m = _merged([" Host ", "host", "Guest"], lines=[" Host "])
    assert _names(only_speaking(m)) == ([" Host ", "", ""], [" Host ", "", ""])
    joined = _merged(["Host", "Guest"], ["Host", "Guest"], lines=["Host"])          # one person across two files
    before = copy.deepcopy(joined)
    assert _names(only_speaking(joined)) == (["Host", "", "Host", ""], ["Host", "", "Host", ""])
    assert joined == before
    assert only_speaking({"segments": []}) == {"segments": []}


def test_old_names_among_the_languages_go_by_the_tracks():
    """An older version renamed Alice to Carol, then Bo to Alice, in the lines and tracks only."""
    stale = _merged(["Carol", "Alice"])
    for x, old, lang in zip(stale["languages"], ("Alice", "Bo"), ("en", "de")):
        x.update(speaker=old, language=lang)
    got = only_speaking(stale)
    assert [(x["speaker"], x["language"]) for x in got["languages"]] == [("Carol", "en"), ("Alice", "de")]
    off = only_speaking({**stale, "segments": stale["segments"][:1]})                # Alice, once Bo, left out
    assert [(x["speaker"], x["language"]) for x in off["languages"]] == [("Carol", "en"), ("", "de")]


def test_a_blank_name_box_beside_a_track_without_a_recorded_language():
    """The lists don't pair up: each entry goes by its own name."""
    m = _merged(["x", "Ana", "Bo"], lines=["", "Bo"])
    m["sources"][0]["tracks"][0]["speaker"] = ""             # talks, under no name
    m["languages"] = [{"speaker": "Ana", "language": "en"}, {"speaker": "Bo", "language": "de"}]
    assert _names(only_speaking(m)) == (["", " ", "Bo"], [" ", "Bo"])      # Ana isn't taken for the one who talks


@needs_node
def test_a_speaker_without_a_name_who_talks_keeps_their_own_language():
    """Two joined files: one has a blank-named speaker who talks and Ana, the other a blank-named silent one."""
    m = _merged(["x", "Ana"], ["x", "Bo"], lines=["", "Bo"])
    for src in m["sources"]:
        src["tracks"][0]["speaker"] = ""
    for x, who, lang in zip(m["languages"], ("", "Ana", "", "Bo"), ("en", "de", "en", "pt")):
        x.update(speaker=who, language=lang, heard="fr" if who == "Ana" else None)
    got = only_speaking(m)
    assert _names(got) == (["", " ", "", "Bo"], ["", " ", "", "Bo"])
    assert only_speaking(got) == got
    lists = fillers.lists(None)
    want = [sorted(fillers.DEFAULTS[x]) for x in ("en", "pt")] + [[]]
    for t in (m, got):
        assert [sorted(fillers.line_words(t, {"speaker": s, "start": 0.0}, lists, [])) for s in ("", "Bo", "New")] == want
        assert _lists_on_the_page(t, ["", "Bo", "New"], []) == want
        assert language_check.of_transcript(t) is None       # only Ana sounded like another language


def test_a_json_of_another_program_with_plain_text_lists(api, tmp_path):  # noqa: F811
    m = {"segments": _merged(["Ana"])["segments"]}
    src, out = tmp_path / "t.json", tmp_path / "e.json"
    for extra in ({"languages": ["en"], "sources": ["a.wav"]}, {"languages": "en", "sources": "a.wav"},
                  {"languages": None, "sources": None}, {"sources": [{"filename": "a.wav", "tracks": ["Ana"]}]}):
        src.write_text(json.dumps({**m, **extra}), "utf-8")
        actions.edit_lines(str(src), line=0, text="new", out=str(out))
        got = _read(out)
        assert got["segments"][0]["text"] == "new" and {k: got[k] for k in extra} == extra


def test_a_label_track_result_has_only_languages():
    m = {**_merged(["Ana", "Bo"], lines=["Bo"]), "sources": []}
    assert _names(only_speaking(m)) == ([], ["", "Bo"])


# --- opening it again ---------------------------------------------------------------------------------

def _heard_on_the_page(merged: dict) -> str:
    return _node("const langName = (c) => ({ en: 'English', fr: 'French' })[c];\n" + _page_fn("heardWarning")
                 + f"process.stdout.write(JSON.stringify(heardWarning({json.dumps(merged)})));")


@needs_node
def test_opened_again_nobody_is_called_nothing(api, talk, tmp_path):  # noqa: F811
    _json(talk, tmp_path / "out", leave_out_speakers=["Bruno"])
    f = str(tmp_path / "out" / "x.json")
    m = _read(f)
    for x in m["languages"]:
        x["model"] = "whisper:tiny"
    Path(f).write_text(json.dumps(m), "utf-8")
    t = actions.get_transcript(f)
    assert t["speakers"] == ["Ana", "Carla"] and [x["speaker"] for x in t["tracks"]] == ["Ana", "Carla"]
    assert t["language_warning"].startswith("Ana and Carla sound like French")
    assert _heard_on_the_page(m) == t["language_warning"]
    with pytest.raises(actions.ActionError, match=r"no speaker '' \(speakers: Ana, Carla\)"):
        actions.edit_lines(f, remove_speaker="", out=str(tmp_path / "e.json"))
    actions.edit_lines(f, rename_from="Ana", rename_to="Bruno", out=str(tmp_path / "e.json"))   # the name is free
    assert _names(_read(tmp_path / "e.json")) == (["Bruno", "", "Carla"], ["Bruno", "", "Carla"])
    assert _names(_json(f, tmp_path / "again", leave_out_speakers=["Ana"])) == (["", "", "Carla"], ["", "", "Carla"])


@needs_node
def test_two_tracks_with_one_name(api, tmp_path):  # noqa: F811
    m = _merged(["Host (track 1)", "Host (track 2)", "Host (track 3)", "Guest"])
    src = tmp_path / "t.json"
    src.write_text(json.dumps(m), "utf-8")
    got = _json(src, tmp_path / "out", leave_out_speakers=["Host (track 1)"])
    assert _names(got)[0] == ["", "Host (track 2)", "Host (track 3)", "Guest"]
    # Remove speaker on the opened file, by the command and by the page: the last one gets its plain name
    edited = tmp_path / "e.json"
    done = actions.edit_lines(str(tmp_path / "out" / "x.json"), remove_speaker="Host (track 2)", out=str(edited))
    assert done["renamed"] == {"from": "Host (track 3)", "to": "Host"}
    assert _names(_read(edited)) == (["", "", "Host", "Guest"], ["", "", "Host", "Guest"])
    page, = _js(f"load({json.dumps(got)}, {{}}); remove('Host (track 2)'); out.push(state());")
    assert set(page["lines"]) == {"Host", "Guest"} and page["tracks"][2:] == ["Host", "Guest"]
    # removing the other speaker numbers nothing and renames nothing
    left = {**got, "segments": [s for s in got["segments"] if s["speaker"] != "Guest"]}
    assert dropped_label(left, "Guest") is None
    assert _js(f"out.push(droppedLabel({json.dumps(left)}, 'Guest'));") == [None]


def _lists_on_the_page(merged: dict, who: list[str], mine: list[str]) -> list[list[str]]:
    src = APP_JS.read_text("utf-8")
    code = src[src.index("// --- Filler words"):src.index("// --- end of filler words")]
    return _node(code + f"\nconst M = {json.dumps(merged)}, L = {json.dumps(fillers.lists(None))};\n"
                 f"process.stdout.write(JSON.stringify({json.dumps(who)}.map((s) => "
                 f"[...lineFillerWords(M, {{speaker: s, start: 0}}, L, {json.dumps(mine)})].sort())));\n")


@needs_node
def test_every_speaker_keeps_the_filler_words_of_their_language(api, talk, tmp_path):  # noqa: F811
    """As in the complete transcript, also a speaker only given to single lines (New)."""
    whole, got = _read(talk), _json(talk, tmp_path / "out", leave_out_speakers=["Bruno"])
    lists, who = fillers.lists(None), ["Ana", "Carla", "New"]
    want = [sorted(fillers.DEFAULTS["en"]), sorted(fillers.DEFAULTS["de"]), []]
    for m in (whole, got):
        assert [sorted(fillers.line_words(m, {"speaker": s, "start": 0.0}, lists, ["en"])) for s in who] == want
        assert _lists_on_the_page(m, who, ["en"]) == want
