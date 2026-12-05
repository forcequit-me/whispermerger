""""Remove filler words": the removal and tidy rules (app.fillers, and the page's copy in app.js, run in
Node on the same cases), the round trip that keeps the stored transcript whole, which list a line uses,
and what get_transcript, edit_lines and export give with the setting off (exactly as before) and on."""

import csv
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402
from app import fillers, modelstore  # noqa: E402
from app.main import create_app  # noqa: E402

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"
EN = set(fillers.DEFAULTS["en"])

# text -> as shown with the English list
CLEAN = {
    "Um, we went": "We went",
    "we, uh, went": "we went",
    "We went home, um.": "We went home.",
    "We went home, uh": "We went home",
    "Um.": "",
    "Um, uh, we went": "We went",
    "So, um... yes": "So yes",
    '"Um, hi there," she said': '"Hi there," she said',
    "(um) okay": "okay",
    "I think, uh, no. Um, so we": "I think no. So we",
    "Hmm? What": "What",
    "Yeah. Uh, so": "Yeah. So",
    "line one\num two": "line one\ntwo",
    "The ER was full": "The ER was full",            # capitals: an abbreviation, not "er"
    "uh-huh yes": "uh-huh yes",                      # whole words only
    "Umbrella, hummus": "Umbrella, hummus",
    "um   we": "we",
    "We went  home": "We went  home",                # no filler: left exactly as it is
    "": "",
    "you know, like, so": "you know, like, so",      # real words are not on the list
}

# (stored, typed in place of the shown text) -> what is stored
RESTORE = {
    ("Um, we went hom", "We went home"): "Um, we went home",
    ("we, uh, went", "we walked"): "we, uh, walked",
    ("we, uh, went", "we"): "we, uh,",
    ("Um.", ""): "Um.",
    ("Um.", "Yes"): "Um. Yes",
    ("Um, we went", "They went"): "Um, They went",
    ("So um yes", "So yes"): "So um yes",
    ("Um,  we  went", "We  went"): "Um,  we  went",  # unchanged: stored as it was, spaces and all
    ("We went", "We left"): "We left",               # no filler: as typed
    ("We went\nhome", "We went\nhome now"): "We went\nhome now",
    ("Well, um, I think so", "Well I think not"): "Well, um, I think not",
}


def test_removal_and_tidy_rules():
    for text, want in CLEAN.items():
        assert fillers.clean_text(text, EN) == want, text


def test_an_edit_keeps_the_hidden_words_and_shows_what_was_typed():
    for (stored, typed), want in RESTORE.items():
        got = fillers.restore(stored, typed, EN)
        assert got == want, (stored, typed)
        assert fillers.clean_text(got, EN) == fillers.clean_text(typed, EN), (stored, typed)


def _w(word, start, end):
    return {"word": word, "start": start, "end": end}


def _seg(speaker, start, end, text, words=None, **kw):
    return {"speaker": speaker, "start": start, "end": end, "text": text, "words": words or [], "flags": [], **kw}


def test_a_line_loses_the_words_and_their_timings_and_starts_at_its_first_word():
    seg = _seg("Ana", 1.0, 3.0, "Um, we went home, uh.",
               [_w("Um,", 1.0, 1.4), _w("we", 1.5, 1.7), _w("went", 1.8, 2.0), _w("home,", 2.1, 2.5), _w("uh.", 2.6, 3.0)],
               safe_start=0.9, safe_end=3.1)
    out = fillers.clean_segment(seg, EN)
    assert out["text"] == "We went home."
    assert [w["word"] for w in out["words"]] == ["We", "went", "home."]
    assert (out["start"], out["end"]) == (1.5, 2.5)
    assert " ".join(w["word"] for w in out["words"]) == out["text"]        # SRT reads it as unedited
    # the safe cut times leave the filler words out too: the middle of the gap to the removed word
    assert (out["safe_start"], out["safe_end"]) == (1.45, 2.55)
    assert seg["text"] == "Um, we went home, uh." and len(seg["words"]) == 5   # the stored line is untouched
    retimed = {**seg, "start": 0.5}                                          # times changed by hand stay
    assert (fillers.clean_segment(retimed, EN)["start"], fillers.clean_segment(retimed, EN)["end"]) == (0.5, 3.0)
    plain = _seg("Ana", 0, 1, "We went", [_w("We", 0, 0.5), _w("went", 0.5, 1)])
    assert fillers.clean_segment(plain, EN) is plain


def test_safe_cut_times_follow_a_moved_edge():
    # a long pause after the filler: at most 0.2 s before the word (as the merge's safe cut reach)
    seg = _seg("Ana", 0.0, 3.0, "Um, so", [_w("Um,", 0.0, 0.5), _w("so", 1.5, 3.0)],
               safe_start=-0.1, safe_end=3.2, flags=["unsafe_cut_start", "unsafe_cut_end"])
    out = fillers.clean_segment(seg, EN)
    assert (out["start"], out["safe_start"]) == (1.5, 1.3)
    assert out["safe_end"] == 3.2 and out["flags"] == ["unsafe_cut_end"]   # the end didn't move
    # word timings that touch: the cut is the word's own start; no safe cut times: none are made up
    touch = _seg("Ana", 0.0, 2.0, "Um so", [_w("Um", 0.0, 1.0), _w("so", 1.0, 2.0)])
    out = fillers.clean_segment({**touch, "safe_start": 0.0, "safe_end": 2.0}, EN)
    assert out["safe_start"] == 1.0
    assert "safe_start" not in fillers.clean_segment(touch, EN)


def test_which_list_a_line_uses():
    lists = fillers.lists(None)
    merged = {"languages": [{"speaker": "Ana", "language": "en"}, {"speaker": "Bo", "language": "pt-PT"}]}
    assert fillers.line_words(merged, {"speaker": "Ana"}, lists, []) == EN
    assert fillers.line_words(merged, {"speaker": "Bo"}, lists, []) == set(fillers.DEFAULTS["pt"])
    # renamed since: only words on both lists (none of English and Portuguese share one)
    assert fillers.line_words(merged, {"speaker": "Host"}, lists, []) == set()
    one = {"languages": [{"speaker": "Ana", "language": "de"}, {"speaker": "Bo", "language": "de"}]}
    assert fillers.line_words(one, {"speaker": "Host"}, lists, []) == set(fillers.DEFAULTS["de"])
    mixed = {"languages": [{"speaker": "Ana", "language": "en"}, {"speaker": "Bo", "language": "de"}]}
    assert fillers.line_words(mixed, {"speaker": "Host"}, lists, []) == {"hmm"}
    # a transcript file with no language: "Languages I use", else nothing
    assert fillers.line_words({}, {"speaker": "X"}, lists, ["en"]) == EN
    assert fillers.line_words({}, {"speaker": "X"}, lists, []) == set()
    # Spanish "em" never reaches a Portuguese line ("em" is a Portuguese word)
    assert "em" not in fillers.line_words({}, {"speaker": "X"}, lists, ["es", "pt"])


def _joined(first="Speaker 1", second="Speaker 1"):
    """Two files joined one after the other (10 s each), one track each, Auto-detect choosing English
    for the first and German for the second."""
    return {"sources": [{"filename": "a.wav", "duration": 10.0, "sequence": 0,
                         "tracks": [{"track_index": 0, "speaker": first, "selected": True}]},
                        {"filename": "b.wav", "duration": 10.0, "sequence": 1,
                         "tracks": [{"track_index": 0, "speaker": second, "selected": True}]}],
            "languages": [{"speaker": "Speaker 1", "language": "en"}, {"speaker": "Speaker 1", "language": "de"}]}


def test_a_line_uses_its_own_tracks_list_when_two_tracks_share_a_name():
    lists = fillers.lists(None)
    de = set(fillers.DEFAULTS["de"])
    m = _joined()
    assert fillers.line_words(m, {"speaker": "Speaker 1", "start": 2.0}, lists, []) == EN
    german = {"speaker": "Speaker 1", "start": 12.0, "text": "Er kommt, äh, morgen"}
    assert fillers.line_words(m, german, lists, []) == de
    assert fillers.clean_segment(german, fillers.line_words(m, german, lists, []))["text"] == "Er kommt morgen"
    # renamed by edit-lines (the tracks' names follow, the recorded languages keep the old name)
    renamed = _joined("Host", "Host")
    assert fillers.line_words(renamed, {"speaker": "Host", "start": 12.0}, lists, []) == de
    # one file, two tracks of one name in different languages: can't be told, the shared words only
    one = {"sources": [{"filename": "a.mov", "duration": 10.0, "tracks": [
               {"track_index": 0, "speaker": "Ana"}, {"track_index": 1, "speaker": "Ana"}]}],
           "languages": [{"speaker": "Ana", "language": "en"}, {"speaker": "Ana", "language": "de"}]}
    assert fillers.line_words(one, {"speaker": "Ana", "start": 1.0}, lists, []) == {"hmm"}
    # no files recorded (an older transcript): one name, two languages, the same
    assert fillers.line_words({"languages": m["languages"]}, {"speaker": "Speaker 1"}, lists, []) == {"hmm"}


def test_off_changes_nothing_and_drop_empty_is_for_exports():
    merged = {"languages": [{"speaker": "Ana", "language": "en"}],
              "segments": [_seg("Ana", 0, 1, "Um."), _seg("Ana", 1, 2, "Um, yes"), _seg("Ana", 2, 3, "")]}
    lists = fillers.lists(None)
    assert fillers.apply(merged, False, lists, []) is merged
    shown = fillers.apply(merged, True, lists, [])
    assert [s["text"] for s in shown["segments"]] == ["", "Yes", ""]
    exported = fillers.apply(merged, True, lists, [], drop_empty=True)
    assert [s["text"] for s in exported["segments"]] == ["Yes", ""]       # an added empty line stays
    assert merged["segments"][0]["text"] == "Um."


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_page_gives_the_same_text():
    src = APP_JS.read_text("utf-8")
    code = src[src.index("// --- Filler words"):src.index("// --- end of filler words")]
    cases = {"clean": list(CLEAN), "restore": [list(k) for k in RESTORE], "words": sorted(EN),
             "lists": fillers.lists(None), "joined": _joined(), "renamed": _joined("Host", "Host")}
    script = (code + f"\nconst C = {json.dumps(cases)};\nconst W = new Set(C.words);\n"
              "const M = {languages: [{speaker: 'Ana', language: 'en'}, {speaker: 'Bo', language: 'de'}]};\n"
              "process.stdout.write(JSON.stringify({clean: C.clean.map((t) => cleanText(t, W)),"
              " restore: C.restore.map(([s, t]) => restoreText(s, t, W)),"
              " lines: [[M, 'Ana', 0, []], [M, 'Host', 0, []], [{}, 'X', 0, ['pt-PT']], [{}, 'X', 0, []],"
              " [C.joined, 'Speaker 1', 2, []], [C.joined, 'Speaker 1', 12, []], [C.renamed, 'Host', 12, []]]"
              ".map(([m, s, t, mine]) => [...lineFillerWords(m, {speaker: s, start: t}, C.lists, mine)].sort())}));\n")
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8",
                                    check=True).stdout)
    assert out["clean"] == [fillers.clean_text(t, EN) for t in CLEAN]
    assert out["restore"] == [fillers.restore(s, t, EN) for s, t in RESTORE]
    lists = fillers.lists(None)
    m = {"languages": [{"speaker": "Ana", "language": "en"}, {"speaker": "Bo", "language": "de"}]}
    assert out["lines"] == [sorted(fillers.line_words(m, {"speaker": "Ana"}, lists, [])),
                            sorted(fillers.line_words(m, {"speaker": "Host"}, lists, [])),
                            sorted(fillers.line_words({}, {"speaker": "X"}, lists, ["pt-PT"])), [],
                            sorted(EN), sorted(fillers.DEFAULTS["de"]), sorted(fillers.DEFAULTS["de"])]


# --- through the CLI / MCP actions --------------------------------------------------------------

@pytest.fixture
def api(monkeypatch):
    """The actions against an in-process server (as test_actions)."""
    client = TestClient(create_app())

    def request(method, path, body=None, timeout=120, raw=False):
        r = client.request(method, path, json=body)
        if r.status_code >= 400:
            raise actions.ActionError(f"{r.status_code}: {r.json().get('detail')}")
        return r.content if raw else r.json()

    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "_listening", lambda: True)
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    return client


def _transcript(tmp_path) -> Path:
    merged = {"version": "1.0", "sources": [], "languages": [{"speaker": "Ana", "language": "en"}],
              "segments": [
                  _seg("Ana", 1.0, 2.0, "Um, we went", [_w("Um,", 1.0, 1.3), _w("we", 1.4, 1.6), _w("went", 1.7, 2.0)]),
                  _seg("Ana", 3.0, 3.5, "Uh.", [_w("Uh.", 3.0, 3.5)]),
                  _seg("Ana", 4.0, 5.0, "Fine, thanks", [_w("Fine,", 4.0, 4.4), _w("thanks", 4.5, 5.0)])]}
    f = tmp_path / "t.json"
    f.write_text(json.dumps(merged), "utf-8")
    return f


def test_off_get_transcript_and_edit_lines_are_as_before(tmp_path):
    f = _transcript(tmp_path)
    t = actions.get_transcript(str(f))
    assert [ln["text"] for ln in t["lines"]] == ["Um, we went", "Uh.", "Fine, thanks"]
    assert set(t) == {"speakers", "lines"} and set(t["lines"][0]) == {"line", "start", "end", "speaker", "text", "flags"}
    assert (t["lines"][0]["start"], t["lines"][0]["end"]) == (1.0, 2.0)
    assert actions.get_transcript(str(f), raw=True) == t
    assert actions.get_transcript(str(f), full=True) == json.loads(f.read_text("utf-8"))
    out = tmp_path / "e.json"
    actions.edit_lines(str(f), line=0, text="Um, we left", out=str(out))
    assert json.loads(out.read_text("utf-8"))["segments"][0]["text"] == "Um, we left"


def test_on_get_transcript_shows_the_lines_without_them(tmp_path):
    f = _transcript(tmp_path)
    modelstore.set_remove_fillers(True)
    t = actions.get_transcript(str(f))
    assert [ln["text"] for ln in t["lines"]] == ["We went", "", "Fine, thanks"]   # line numbers stay
    assert set(t["lines"][0]) == {"line", "start", "end", "speaker", "text", "flags"}
    assert (t["lines"][0]["start"], t["lines"][0]["end"]) == (1.4, 2.0)
    assert [w["word"] for w in actions.get_transcript(str(f), full=True)["segments"][0]["words"]] == ["We", "went"]
    assert [ln["text"] for ln in actions.get_transcript(str(f), raw=True)["lines"]] == ["Um, we went", "Uh.", "Fine, thanks"]
    modelstore.set_filler_words("en", ["uh"])                                  # "um" taken off: it comes back
    assert actions.get_transcript(str(f))["lines"][0]["text"] == "Um, we went"


def test_on_edit_lines_keeps_the_hidden_words_or_stores_raw_text(tmp_path):
    f = _transcript(tmp_path)
    modelstore.set_remove_fillers(True)
    out = tmp_path / "e.json"
    actions.edit_lines(str(f), line=0, text="We left", out=str(out))
    seg = json.loads(out.read_text("utf-8"))["segments"][0]
    assert seg["text"] == "Um, we left" and "edited" in seg["flags"]
    assert actions.get_transcript(str(out))["lines"][0]["text"] == "We left"
    actions.edit_lines(str(out), line=0, text="We left")                      # the same text: no change
    assert json.loads(out.read_text("utf-8"))["segments"][0]["text"] == "Um, we left"
    actions.edit_lines(str(out), line=0, text="So we left", raw=True)
    assert json.loads(out.read_text("utf-8"))["segments"][0]["text"] == "So we left"


def test_edit_lines_uses_the_list_shown_before_a_rename_in_the_same_call(tmp_path):
    """A rename and a text edit in one call: the text was typed against the line's list before the
    rename, so its hidden filler words stay (after the rename the line falls back to the words both
    languages share)."""
    merged = {"version": "1.0", "sources": [],
              "languages": [{"speaker": "Ana", "language": "en"}, {"speaker": "Bo", "language": "de"}],
              "segments": [_seg("Ana", 1.0, 2.0, "Um, we went"), _seg("Bo", 3.0, 4.0, "Ja, äh, gut")]}
    f = tmp_path / "t.json"
    f.write_text(json.dumps(merged), "utf-8")
    modelstore.set_remove_fillers(True)
    out = tmp_path / "e.json"
    actions.edit_lines(str(f), rename_from="Ana", rename_to="Host", line=0, text="We left", out=str(out))
    seg = json.loads(out.read_text("utf-8"))["segments"][0]
    assert (seg["speaker"], seg["text"]) == ("Host", "Um, we left")


def test_a_safe_cut_export_leaves_out_the_filler_words_time(api, tmp_path):
    f = _transcript(tmp_path)
    merged = json.loads(f.read_text("utf-8"))
    merged["segments"][0].update(safe_start=0.9, safe_end=2.1)
    f.write_text(json.dumps(merged), "utf-8")
    modelstore.set_remove_fillers(True)
    actions.export(str(f), out=str(tmp_path / "on"), formats=["txt"], safe_cut=True)
    first = (tmp_path / "on" / "t.txt").read_text("utf-8").splitlines()[0]
    assert first == "[00:00:01,350 --> 00:00:02,100] Ana: We went"         # not from 0.9, before "Um,"


def test_export_follows_the_setting_and_raw_keeps_every_word(api, tmp_path):
    f = _transcript(tmp_path)
    off = actions.export(str(f), out=str(tmp_path / "off"), formats=["txt", "json"])
    modelstore.set_remove_fillers(True)
    actions.export(str(f), out=str(tmp_path / "on"), formats=["srt", "txt", "csv", "json"])
    raw = actions.export(str(f), out=str(tmp_path / "raw"), formats=["txt", "json"], raw=True)
    on = tmp_path / "on"
    srt = (on / "t.srt").read_text("utf-8")
    assert "Ana: We went" in srt and "Uh" not in srt and srt.count("-->") == 2
    assert srt.startswith("1\n00:00:01,400 --> ")                          # starts at "we"
    assert (on / "t.txt").read_text("utf-8").splitlines() == [
        "[00:00:01,400 --> 00:00:02,000] Ana: We went", "[00:00:04,000 --> 00:00:05,000] Ana: Fine, thanks"]
    rows = list(csv.reader(io.StringIO((on / "t.csv").read_text("utf-8"))))
    assert [r[3] for r in rows[1:]] == ["We went", "Fine, thanks"]
    js = json.loads((on / "t.json").read_text("utf-8"))
    assert [w["word"] for w in js["segments"][0]["words"]] == ["We", "went"] and len(js["segments"]) == 2
    for res, folder in ((off, "off"), (raw, "raw")):
        assert len(res["files"]) == 2
        assert (tmp_path / folder / "t.txt").read_text("utf-8").splitlines()[0] == \
            "[00:00:01,000 --> 00:00:02,000] Ana: Um, we went"
    assert (tmp_path / "off" / "t.json").read_text("utf-8") == (tmp_path / "raw" / "t.json").read_text("utf-8")


def test_the_page_export_follows_the_setting(api, tmp_path):
    merged = json.loads(_transcript(tmp_path).read_text("utf-8"))
    body = {"merged": merged, "filename": "t"}
    before = api.post("/api/export?format=txt", json=body).text
    modelstore.set_remove_fillers(True)
    assert "Um" not in api.post("/api/export?format=txt", json=body).text
    assert api.post("/api/export?format=txt", json={**body, "raw": True}).text == before


def test_the_switch_and_lists_through_the_cli_and_mcp(api, capsys):
    got = actions.get_filler_words()
    assert got == {"remove_fillers": False, "words": fillers.lists(None), "defaults": fillers.DEFAULTS}
    assert actions.set_remove_fillers(True) == {"remove_fillers": True}
    assert actions.get_filler_words()["remove_fillers"] is True
    assert actions.set_remove_fillers() == {"remove_fillers": False}
    assert actions.set_filler_words("en", add=["Like,"], remove=["hmm"])["words"] == sorted(
        (set(fillers.DEFAULTS["en"]) - {"hmm"}) | {"like"})
    assert actions.set_filler_words("pt-BR", add=["tipo"])["language"] == "pt"
    assert "tipo" in actions.get_filler_words()["words"]["pt"]
    assert actions.set_filler_words("en", reset=True)["words"] == fillers.DEFAULTS["en"]
    assert actions.set_filler_words("nl", add=["eh"]) == {"language": "nl", "words": ["eh"]}
    with pytest.raises(actions.ActionError, match="more than one word"):
        actions.set_filler_words("en", add=["you know"])
    with pytest.raises(actions.ActionError, match="unknown language"):
        actions.set_filler_words("xx", add=["um"])
    assert cli.main(["--json", "set-remove-fillers", "--on"]) == 0
    assert json.loads(capsys.readouterr().out) == {"remove_fillers": True}
    assert cli.main(["--json", "set-filler-words", "de", "--add", "ähm,öhm", "--remove", "hmm"]) == 0
    assert "hmm" not in json.loads(capsys.readouterr().out)["words"]


def test_list_models_and_status_answers_keep_their_shape(api, monkeypatch):
    """Ingest reads list_models' my_languages and auto_portuguese: the setting adds nothing there."""
    before = set(actions.list_models())
    modelstore.set_remove_fillers(True)
    assert set(actions.list_models()) == before


def test_a_batch_writes_its_files_without_them_when_on(api, monkeypatch, two_stream_file, tmp_path):
    from app import routes

    def stub(_wav, **_kw):
        return {"language": "en", "segments": [{"start": 0.0, "end": 1.0, "text": "Um, hello",
                "words": [{"word": "Um,", "start": 0.0, "end": 0.4}, {"word": "hello", "start": 0.5, "end": 1.0}]}]}

    monkeypatch.setattr(routes.api, "transcribe_track", stub)
    monkeypatch.setattr(actions.time, "sleep", lambda s: None)
    modelstore.set_remove_fillers(True)
    b = actions.run_batch([str(two_stream_file)], out=str(tmp_path), formats=["txt"], language="en", wait=True)
    assert b["status"] == "done"
    txt = next(tmp_path.rglob("*.txt")).read_text("utf-8")
    assert "Hello" in txt and "Um" not in txt


# --- after the second review ---------------------------------------------------------------------

def _page_fn(name: str) -> str:
    """One top-level function of app.js, as written there."""
    src = APP_JS.read_text("utf-8")
    a = src.index(f"function {name}(")
    a = src.rindex("\n", 0, a) + 1                # "async function" too
    return src[a:src.index("\n}\n", a) + 3]


def _node(script: str):
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8",
                                     check=True).stdout)


def _stale():
    """Alice (English) renamed to Carol in the tracks; the recorded languages still say Alice. Bo: German."""
    return {"sources": [{"filename": "a.mov", "duration": 10.0, "tracks": [
                {"track_index": 0, "speaker": "Carol"}, {"track_index": 1, "speaker": "Bo"}]}],
            "languages": [{"speaker": "Alice", "language": "en"}, {"speaker": "Bo", "language": "de"}]}


def test_a_name_no_track_has_uses_the_fallback_even_if_a_language_was_recorded_under_it():
    lists = fillers.lists(None)
    m = _stale()
    assert fillers.line_words(m, {"speaker": "Carol"}, lists, []) == EN
    assert fillers.line_words(m, {"speaker": "Alice"}, lists, []) == {"hmm"}     # not Alice's old list


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_page_gives_a_stale_name_the_fallback_too():
    src = APP_JS.read_text("utf-8")
    code = src[src.index("// --- Filler words"):src.index("// --- end of filler words")]
    out = _node(code + f"\nconst M = {json.dumps(_stale())}, L = {json.dumps(fillers.lists(None))};\n"
                "process.stdout.write(JSON.stringify(['Carol', 'Alice'].map((s) => "
                "[...lineFillerWords(M, {speaker: s, start: 0}, L, [])].sort())));\n")
    assert out == [sorted(EN), ["hmm"]]


def _label_track_result():
    """A Label Track result: no files recorded, one language per speaker."""
    return {"version": "1.0", "sources": [],
            "languages": [{"speaker": "Ana", "language": "en"}, {"speaker": "Bo", "language": "de"}],
            "segments": [_seg("Ana", 1.0, 2.0, "Um, we went"), _seg("Bo", 3.0, 4.0, "Ja, äh, gut")]}


def test_a_rename_keeps_the_list_of_a_transcript_with_no_files(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps(_label_track_result()), "utf-8")
    out = tmp_path / "e.json"
    actions.edit_lines(str(f), rename_from="Ana", rename_to="Host", out=str(out))
    merged = json.loads(out.read_text("utf-8"))
    assert merged["languages"][0] == {"speaker": "Host", "language": "en"}
    assert fillers.line_words(merged, merged["segments"][0], fillers.lists(None), []) == EN
    modelstore.set_remove_fillers(True)
    assert actions.get_transcript(str(out))["lines"][0]["text"] == "We went"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_pages_rename_keeps_the_list_of_a_transcript_with_no_files():
    """Rename globally, and a track's name changed on Transcribe & Merge: the lines, the tracks and the
    recorded languages all take the new name."""
    out = _node(_page_fn("renameSpeaker") + f"\nconst M = {json.dumps({**_joined('Ana', 'Bo'), **{'languages': [{'speaker': 'Ana', 'language': 'en'}, {'speaker': 'Bo', 'language': 'de'}]}, 'segments': [{'speaker': 'Ana'}, {'speaker': 'Bo'}]})};\n"
                "const hit = renameSpeaker(M, 'Ana', 'Host'), miss = renameSpeaker(M, 'Nobody', 'X');\n"
                "process.stdout.write(JSON.stringify({hit, miss, M}));\n")
    assert (out["hit"], out["miss"]) == (True, False)
    m = out["M"]
    assert [s["speaker"] for s in m["segments"]] == ["Host", "Bo"]
    assert [t["speaker"] for src in m["sources"] for t in src["tracks"]] == ["Host", "Bo"]
    assert m["languages"] == [{"speaker": "Host", "language": "en"}, {"speaker": "Bo", "language": "de"}]


def test_the_safe_cut_note_counts_only_the_lines_written(api, tmp_path):
    f = _transcript(tmp_path)
    merged = json.loads(f.read_text("utf-8"))
    for s in (merged["segments"][0], merged["segments"][2]):                 # the "Uh." line has none
        s.update(safe_start=s["start"] - 0.1, safe_end=s["end"] + 0.1)
    f.write_text(json.dumps(merged), "utf-8")
    assert actions.export(str(f), out=str(tmp_path / "off"), formats=["txt"], safe_cut=True)["note"].startswith("1 of 3 lines")
    modelstore.set_remove_fillers(True)
    assert "note" not in actions.export(str(f), out=str(tmp_path / "on"), formats=["txt"], safe_cut=True)
    assert actions.export(str(f), out=str(tmp_path / "raw"), formats=["txt"], safe_cut=True,
                          raw=True)["note"].startswith("1 of 3 lines")


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_a_focus_redraws_the_list_only_when_it_changed():
    """The page asks for the setting and lists on every window focus; the same answer draws nothing,
    so a click on a word's x button isn't lost to a rebuilt button."""
    answer = {"on": True, "words": fillers.lists(None), "my_languages": ["en"], "defaults": fillers.DEFAULTS}
    out = _node("let FILLERS = { on: false, words: {}, mine: [] }, draws = 0, redraws = 0, answer;\n"
                "const renderFillers = () => draws++, redrawEditors = () => redraws++;\n"
                "const fetch = async () => ({ ok: true, json: async () => JSON.parse(JSON.stringify(answer)) });\n"
                + _page_fn("refreshFillers") +
                f"\nanswer = {json.dumps(answer)};\n"
                "(async () => { const n = [];\n"
                "  await refreshFillers(); n.push([draws, redraws]);\n"
                "  await refreshFillers(); n.push([draws, redraws]);\n"
                "  answer.on = false; await refreshFillers(); n.push([draws, redraws]);\n"
                "  process.stdout.write(JSON.stringify(n)); })();\n")
    assert out == [[1, 1], [1, 1], [2, 2]]
