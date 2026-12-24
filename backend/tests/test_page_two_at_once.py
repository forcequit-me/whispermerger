"""What the page does when two things happen at once: two batch rows opened in the editor, Run pressed while
files are being joined, Load another with the audio picker open, two browser tabs saving settings. And Space on
a foldable heading only folds it. The page's own code, run in Node."""

import json

from tests.test_fillers import APP_JS, _node
from tests.test_page_keeps_work import LABEL, LABEL_JS, _between, _fn, _js
from tests.test_same_speaker_name import needs_node


def _run(script, *code):
    return _node("const out = [];\n" + "\n".join(code)
                 + f"\n(async () => {{{script}\nprocess.stdout.write(JSON.stringify(out)); }})();")


# --- two batch rows opened in the editor --------------------------------------------------------------

OPEN = """
const nodes = {}, $ = (id) => (nodes[id] ||= { textContent: "" }), errors = [];
const rowError = (_b, msg) => { if (msg) errors.push(msg); }, failText = (what, why) => `${what}: ${why}`, errorText = async () => "no";
const mayDrop = async () => true, unexported = () => "", trackOf = (m) => m.name;
let editMerged = null, editPreview = null, tabs = 0;
const document = { querySelector: () => ({ click() { tabs++; } }) };
const loadEdit = (text) => { const m = JSON.parse(text); if (m.segments.length) { editMerged = m; editPreview = null; } };
const renderEditor = () => {};
const waiting = {};                 // address or path -> lets its answer come
const fetchTO = (url, o) => new Promise((res) => { waiting[o.body ? JSON.parse(o.body).paths[0] : url] = (a) => res({ ok: true, json: async () => a }); });
const settle = async () => { for (let i = 0; i < 30; i++) await null; };
const result = async (row, segments = [{}]) => { waiting[row]({ merged: { name: row, segments }, source_path: `${row}.mkv` }); await settle(); };
const audio = async (row) => { waiting[`${row}.mkv`]([{ file_id: `id ${row}`, path: `${row}.mkv`, source: { filename: `${row}.mkv`, duration: 1 } }]); await settle(); };
const press = (row) => { const b = { focus() {} }; openBatchResult(row, b); return b; };
const shown = () => [editMerged?.name, editPreview?.file_id ?? null];
"""
OPEN_CODE = _between(APP_JS, 'title: "Review this transcript in Edit Transcript" });', "function projectDetail(")
OPEN_CODE = OPEN_CODE[OPEN_CODE.index("\n}\n") + 3:]


@needs_node
def test_a_slow_recording_does_not_go_on_the_next_rows_transcript():
    out = _run("""
const a = press("a"); await result("a"); const b = press("b"); await result("b"); out.push(shown());
await audio("a"); out.push(shown(), a.disabled); await audio("b"); out.push(shown(), b.disabled, errors);""", OPEN, OPEN_CODE)
    assert out == [["b", None], ["b", None], False, ["b", "id b"], False, []]


@needs_node
def test_a_slow_transcript_does_not_replace_the_one_opened_after_it():
    out = _run("""
const a = press("a"); press("b"); await result("b"); await audio("b"); await result("a"); out.push(shown(), a.disabled, tabs);""",
               OPEN, OPEN_CODE)
    assert out == [["b", "id b"], False, 1]


@needs_node
def test_a_transcript_that_cannot_be_read_leaves_the_last_ones_recording():
    out = _run("""
press("a"); await result("a"); await audio("a"); press("b"); await result("b", []); if (waiting["b.mkv"]) await audio("b"); out.push(shown());""",
               OPEN, OPEN_CODE)
    assert out == [["a", "id a"]]


# --- Label Track while files are being joined ---------------------------------------------------------

JOINING = "".join(ln + "\n" for ln in LABEL_JS.read_text("utf-8").splitlines() if ln.startswith("const JOINING"))


@needs_node
def test_run_detect_and_a_speaker_button_while_the_first_files_are_joined():
    """There is no waveform yet, so no regions either."""
    out = _js("""
regions = null; files = [{}, {}];
await runTranscribe(); out.push($("#label-status").textContent);
await $("#label-vad").onclick(); out.push($("#label-status").textContent);
assignSelectedTo({ name: "Ana" }); out.push(sent.length, !!$("#label-run").disabled);""",
              LABEL, JOINING, "const boundaryIds = new Set(), selection = new Set(), renderLanes = () => {};",
              *(_fn(n, LABEL_JS) for n in ("speechRegions", "assignSelectedTo", "collectSpeakerRegions", "runTranscribe")),
              _between(LABEL_JS, "const unassignedRegions", "async function runTranscribe"),
              _between(LABEL_JS, "// The regions as they were", "// Speech regions from a detection"),
              _between(LABEL_JS, '$("#label-vad").onclick', "// Region pad applies"))
    assert out == ["Couldn't start the run: the files are still being joined.",
                   "Couldn't detect speech: the files are still being joined.", 0, False]


@needs_node
def test_a_run_whose_labels_went_while_it_asked_is_not_started():
    """The join ended under the question: the waveform is another recording than the labels were made on."""
    out = _js("""
const f = { name: "a", file_id: "one", folder: "" }; onWave = [{ f, track_index: 0 }]; answers["/api/diarize"] = { job_id: "j" };
join = () => {}; await runTranscribe(); out.push(polled.length); $("#label-run").disabled = false;
join = () => { onWave = [{ f, track_index: 0 }, { f, track_index: 1 }]; activeFileId = "joined"; };
await runTranscribe(); out.push(polled.length, $("#label-run").disabled);""",
              LABEL, """let join; const mayDrop = async () => { join(); return true; }, unexported = () => "";
const collectSpeakerRegions = () => ({ Ana: [[0, 1]] }), unassignedRegions = () => [], polled = [], poll = (...a) => polled.push(a);""",
              _fn("recording", LABEL_JS), _fn("runTranscribe", LABEL_JS))
    assert out == [1, 1, False]


# --- Load another with the audio picker open ----------------------------------------------------------

@needs_node
def test_a_recording_picked_after_load_another_is_left_alone():
    out = _js("""
const pick = async (meanwhile) => { editMerged = A; editPreview = null; const p = attachEditAudio(); meanwhile(); await p; return [editMerged?.segments[0].text ?? null, editPreview?.file_id ?? null]; };
answers["/api/browse"] = [{ file_id: "f", folder: "C:/rec", path: "C:/rec/a.mkv", source: { filename: "a.mkv", duration: 3, tracks: [{}] } }];
out.push(await pick(() => { editMerged = null; }), await pick(() => { editMerged = B; }), exportFolder.has(B), await pick(() => {}), exportFolder.get(A));""",
              "let editMerged = null, editPreview = null; const withAudio = (items) => ({ items, refused: \"\" });", _fn("attachEditAudio"))
    assert out == [[None, None], ["changed", None], False, ["as it arrived", "f"], "C:/rec"]


# --- settings of two browser tabs ---------------------------------------------------------------------

SETTINGS = _between(APP_JS, "// Each tab's settings survive", "for (const id of [")


@needs_node
def test_two_tabs_keep_each_others_settings():
    out = _run("""
const store = {}, localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
const open = () => new Function("localStorage", "structuredClone", CODE + "; return { SAVED, save: saveSettings };")(localStorage, structuredClone);
const set = (tab, change) => { change(tab.SAVED); tab.save(); };
set(open(), (s) => { s["label-pad"] = "0.3"; s.export = { t: { max_lines: 1, formats: ["srt"] } }; });
const a = open(), b = open();
set(a, (s) => { s["batch-language"] = "pt"; s.export.t.chars_per_line = 30; });
set(b, (s) => { s["opt-language"] = "en"; s.export.t.formats = ["srt", "txt"]; s.export.u = { pad_seconds: 1 }; s.batch = { options: { a: 1 } }; });
set(a, (s) => { delete s["label-pad"]; delete s.export.t.max_lines; s.batch = { export: { b: 2 } }; });   // back to the default: no longer stored
out.push(open().SAVED, a.SAVED["opt-language"] ?? null);           // nothing changes under a run being set up
set(a, (s) => { s["batch-language"] = "de"; }); set(b, (s) => { s["batch-language"] = "fr"; }); out.push(open().SAVED["batch-language"]);
set(a, (s) => { s["batch-language"] = "es"; }); out.push(open().SAVED["batch-language"]);
store["wm-settings"] = "{cut"; set(b, (s) => { s.tab = "edit"; }); out.push(open().SAVED.tab);      // unreadable: written afresh
""", f"const CODE = {json.dumps(SETTINGS)};")
    assert out == [{"batch-language": "pt", "opt-language": "en", "batch": {"options": {"a": 1}, "export": {"b": 2}},
                    "export": {"t": {"chars_per_line": 30, "formats": ["srt", "txt"]}, "u": {"pad_seconds": 1}}},
                   None, "fr", "es", "edit"]


# --- Space on a foldable heading ----------------------------------------------------------------------

@needs_node
def test_space_on_a_folded_heading_plays_nothing():
    listener = _between(APP_JS, 'document.addEventListener("keydown", (e) => {\n  if (e.key !== " "', "const fmtTime")
    out = _run("""
for (const tagName of ["SUMMARY", "BUTTON", "INPUT", "DIV"]) {
  let stopped = false; played = 0; press({ key: " ", target: { tagName }, preventDefault() { stopped = true; } }); out.push([played, stopped]);
}""", """let press, played; const document = { addEventListener(_t, f) { press = f; } }, wmTransport = { toggle() { played++; return true; } };""",
               listener)
    assert out == [[0, False], [0, False], [0, False], [1, True]]
