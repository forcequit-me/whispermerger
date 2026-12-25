"""What the page must not lose or mix up: a changed transcript before another run, Open in editor or Shutdown,
regions changed while speech is being detected, a digit typed in a text box on Label Track, a finished
transcript's own recording when the files changed during the run. And the text boxes of a long transcript
are sized together. The page's own code, run in Node."""

import json

from tests.test_fillers import APP_JS, _node
from tests.test_same_speaker_name import needs_node

LABEL_JS = APP_JS.parent / "labeltrack.js"

# A page of plain objects. `ask`: what the confirm box answers; `asked`: what it was asked.
PAGE = """
const nodes = {}, node = (id) => ({ id, disabled: false, style: { display: "" }, textContent: "", value: "", checked: true,
  classList: { add() {}, remove() {}, toggle() {}, contains: () => true } });
const $ = (id) => (nodes[id] ||= node(id));
// what labeltrack.js calls on window: this page's own
const window = new Proxy({}, { get: (set, name) => set[name] ?? eval(name) });
const out = [], asked = [], sent = [], later = [];
let ask = false;
const confirmBox = async (text, ok) => { asked.push([text, ok]); return ask; };
const failText = (what, why) => `Couldn't ${what}: ${why}.`, failReason = (e) => e.message, errorText = async () => "no";
const fmtElapsed = (s) => `${s}s`, sayCertainty = (s) => s, capFirst = (s) => s, labelPercents = (s) => s;
const showError = () => {}, showGpuNote = () => {}, showQuestion = () => {}, refreshCacheStats = () => {}, logShowRun = () => {};
const exportFolder = new Map(), document = { querySelectorAll: () => [], querySelector: () => null, addEventListener() {} };
const answers = {};            // address -> what the server says to it
const fetchTO = async (url, o) => { sent.push([url, o && o.body && JSON.parse(o.body)]);
  const a = answers[url] ?? answers[url.split("?")[0]]; return { ok: a !== undefined, status: a === undefined ? 503 : 200, json: async () => a }; };
const fetch = fetchTO, withFiles = async (_holders, send) => send();
// an editor and its panel: `was` as it arrived, `now` as it is
const editor = (id, was, now, saved = null) => { const note = { hidden: true }, panel = { note, style: { display: "" }, querySelectorAll: () => [], querySelector: () => note };
  return nodes[id] = { _merged: now, _arrived: JSON.stringify(was), _saved: saved, panel, closest: () => panel }; };
const A = { segments: [{ text: "as it arrived" }] }, B = { segments: [{ text: "changed" }] };
const setProgress = (frac, msg) => { $("#progress-msg").textContent = msg; };
const renderEditor = (box, merged, preview) => { box._merged = merged; box._preview = preview; };
const autoGrow = () => {};
"""


def _fn(name, src=APP_JS):
    code = src.read_text("utf-8")
    a = code.index(f"function {name}(")
    a = code.rindex("\n", 0, a) + 1                # "async function" too
    line_end = code.index("\n", a)
    return code[a:line_end + 1] if code[a:line_end].endswith("}") else code[a:code.index("\n}\n", a) + 3]


def _between(src, start, end):
    code = src.read_text("utf-8")
    a = code.index(start)
    return code[a:code.index(end, a)]


def _js(script, *code):
    return _node(PAGE + "\n".join(code) + f"\n(async () => {{{script}\nprocess.stdout.write(JSON.stringify(out)); }})();")


KEEP = ("mayDrop", "unexported")
CHANGES = "changes to the transcript that aren't exported yet"


# --- another run --------------------------------------------------------------------------------------

RUN = """const uploaded = [{ file_id: "f1", source: { sequence: 0, tracks: [{ track_index: 0, speaker: "Ana" }] } }];
const gatherOptions = () => ({}); let stageReached = -1; const polled = []; const pollJob = (...a) => polled.push(a);"""


@needs_node
def test_another_run_asks_only_when_the_transcript_was_changed():
    out = _js("""
editor("#editor-transcribe", A, A); answers["/api/transcribe"] = { job_id: "j" };
await runPipeline(); out.push(asked.length, sent.length);                 // never exported, but not changed
editor("#editor-transcribe", A, B); await runPipeline(); out.push(asked, sent.length);          // No: nothing is sent
editor("#editor-transcribe", A, B, JSON.stringify(B)); await runPipeline(); out.push(asked.length, sent.length);   // exported since
ask = true; editor("#editor-transcribe", A, B); await runPipeline(); out.push(asked.length, sent.length);""",
              RUN, *map(_fn, KEEP), _fn("runPipeline"))
    assert out == [0, 1, [[f"Transcribe again? This removes {CHANGES}.", "Transcribe again"]] * 2, 1, 1, 2, 2, 3]


@needs_node
def test_a_refused_run_leaves_the_transcript():
    out = _js("""
const box = editor("#editor-transcribe", A, A); nodes["#result-panel"] = box.panel;
await runPipeline(); out.push(polled.length, box.panel.style.display, $("#run-btn").disabled);""",
              RUN, *map(_fn, KEEP), _fn("runPipeline"))
    assert out == [0, "", False]


POLL = """const sendControl = async () => true, noAnswer = () => "", waitingText = () => "", serverGone = () => false;
const renewFile = async () => {}, trackOf = () => ({}), setTimeout = (f) => later.push(f);
const settle = async () => { for (let i = 0; i < 20; i++) await null; };"""


@needs_node
def test_a_run_that_brings_no_transcript_gives_the_old_one_back():
    out = _js("""
for (const status of ["canceled", "error", "done"]) {       // "done" with a result the server no longer has
  const box = editor("#editor-transcribe", A, B); nodes["#result-panel"] = box.panel;
  answers["/api/progress/j"] = { status: "running" };
  pollJob("j", $("#run-btn"), []); out.push(box.panel.style.display); await settle(); out.push(box.panel.style.display, box.panel.note.hidden);
  answers["/api/progress/j"] = { status }; later.pop()(); await settle();
  out.push(box.panel.style.display, box._merged === B, box.panel.note.hidden);
}""", POLL, _fn("setAside"), _fn("growWaiting"), _fn("pollJob"))
    assert out == ["none", "none", True, "", True, False] * 3


def test_a_transcript_from_an_earlier_run_can_say_so():
    html = (APP_JS.parent / "index.html").read_text("utf-8")
    for editor in ("editor-transcribe", "editor-label"):
        panel = html[:html.index(f'<div id="{editor}">')].rsplit('<div class="panel"', 1)[1]
        assert "hidden>This transcript is from an earlier run. The last run ended without one.</div>" in panel


@needs_node
def test_a_transcript_keeps_the_files_of_its_run():
    """One two-track file was run; on the page there is another one by the time it ends."""
    line = next(ln for ln in APP_JS.read_text("utf-8").splitlines() if ln.startswith("const tickedTracks"))
    out = _js("""
const ran = { file_id: "ran", folder: "C:/ran", source: { duration: 4, tracks: [{}, {}] } };
const uploaded = [{ file_id: "new", folder: "C:/new", source: { duration: 9, tracks: [{}] } }, { file_id: "x", source: { tracks: [{}] } }];
const box = editor("#editor-transcribe", A, A); nodes["#result-panel"] = box.panel;
const merged = { sources: [{ tracks: [{ track_index: 0 }, { track_index: 1 }, { track_index: 2, selected: false }] }], segments: [] };
answers["/api/progress/j"] = { status: "done", elapsed: 8 }; answers["/api/result/j"] = merged;
pollJob("j", $("#run-btn"), [ran]); await settle();
out.push(box._merged === merged, box.panel.style.display, box._preview?.file_id, box._preview?.duration, exportFolder.get(merged), $("#progress-msg").textContent);""",
              POLL, line, "const setAside = () => () => {};", _fn("pollJob"))
    assert out == [True, "", "ran", 4, "C:/ran", "Done in 8s · 2 tracks"]


# --- Label Track --------------------------------------------------------------------------------------

LABEL = """
let onWave = [], activeTrack = 0, activeFileId = "one", activeDuration = 4, files = [], assign = new Map(), lastSpans = null, regions = {};
const active = { get file_id() { return activeFileId; } }, renewed = [], joined = [];
const renewFile = async (h) => { renewed.push(h === active ? "active" : h.name); if (h !== active) h.file_id += "+"; };
const combine = async (wave) => { joined.push(wave.map((w) => `${w.f.name}:${w.track_index}`).join()); return { file_id: "joined" }; };
const busy = () => {}, setStatus = (s) => { $("#label-status").textContent = s; }, setLabelBar = (f, s) => { $("#label-progress-msg").textContent = s; };
"""


@needs_node
def test_label_track_asks_before_another_run_and_a_refused_one_leaves_the_transcript():
    out = _js("""
const f = { name: "a", file_id: "one", folder: "C:/a" }; files = [f]; onWave = [{ f, track_index: 0 }];
const box = editor("#editor-label", A, B); nodes["#label-result-panel"] = box.panel;
await runTranscribe(); out.push(asked, sent.length);
ask = true; await runTranscribe(); out.push(sent.length, polled.length, box.panel.style.display, $("#label-run").disabled);
editor("#editor-label", A, A); answers["/api/diarize"] = { job_id: "j" }; await runTranscribe(); out.push(asked.length, polled.length);""",
              LABEL, """const collectSpeakerRegions = () => ({ Ana: [[0, 1]] }), unassignedRegions = () => [], polled = [], poll = (...a) => polled.push(a);""",
              *map(_fn, KEEP), _fn("recording", LABEL_JS), _fn("runTranscribe", LABEL_JS))
    assert out == [[[f"Transcribe again? This removes {CHANGES}.", "Transcribe again"]] * 2, 0, 1, 0, "", False, 2, 1]


@needs_node
def test_label_track_transcript_plays_the_recording_it_was_made_from():
    """Joined files a + b were run; the waveform shows something else later. Then the same with one file."""
    out = _js("""
const a = { name: "a", file_id: "ida", folder: "C:/a" }, b = { name: "b", file_id: "idb", folder: "C:/b" };
files = [a, b]; onWave = [{ f: a, track_index: 0 }, { f: b, track_index: 2 }]; activeFileId = "join1"; activeDuration = 9; activeTrack = 0;
let rec = recording(); out.push(rec.file_id, rec.duration, rec.folder, rec.trackOf.Anyone);
activeFileId = "join1 again"; await rec.renew(); out.push(rec.file_id);          // still on the waveform: as it is there
onWave = [{ f: b, track_index: 2 }]; activeFileId = "idb"; activeDuration = 5; activeTrack = 2; files = [b];
await rec.renew(); out.push(rec.file_id, rec.duration, rec.folder, rec.trackOf.Anyone, joined);
rec = recording(); onWave = [{ f: a, track_index: 0 }]; activeFileId = "ida"; activeTrack = 0;
await rec.renew(); out.push(rec.file_id, rec.trackOf.Anyone, renewed);""", LABEL, _fn("recording", LABEL_JS))
    assert out == ["join1", 9, "C:/a", 0, "join1 again", "joined", 9, "C:/a", 0, ["a:0,b:2"], "idb+", 2, ["active", "b"]]


@needs_node
def test_label_track_result_goes_with_the_runs_recording():
    out = _js("""
files = [{ folder: "C:/new" }]; activeFileId = "new"; let transcribed = "";
const box = editor("#editor-label", A, A), merged = { segments: [] }, rec = { file_id: "ran", folder: "C:/ran" }; nodes["#label-result-panel"] = box.panel;
answers["/api/progress/j"] = { status: "done" }; answers["/api/result/j"] = merged;
poll("j", $("#label-run"), 1, "{}", rec); await settle(); out.push(box._preview?.file_id, exportFolder.get(merged), box.panel.style.display);""",
              POLL.replace("const renewFile = async () => {}, ", "const "), LABEL, "const setAside = () => () => {};", _fn("poll", LABEL_JS))
    assert out == ["ran", "C:/ran", ""]


@needs_node
def test_a_digit_typed_in_a_text_box_is_no_speaker_key():
    listener = _between(LABEL_JS, 'document.addEventListener("keydown"', "// --- file list")
    # closest() for the few selectors the page may use here: a list of tags, and input's :not([type=...]) part
    out = _js(listener.replace("document.addEventListener", "listen", 1) + """
for (const [tag, type] of [["textarea"], ["input", "text"], ["input", "number"], ["select"], ["body"], ["button"], ["input", "range"], ["input", "checkbox"]]) {
  given.length = 0;
  press({ key: "2", target: { tagName: tag.toUpperCase(), closest: (sel) => (tag === "input" ? /\\binput\\b/.test(sel) && !sel.includes(`"${type}"`) : new RegExp(`\\\\b${tag}\\\\b`).test(sel)) || null } });
  out.push(given.length);
}""", """let press; const listen = (_, f) => { press = f; }, given = [], assignSelectedTo = (s) => given.push(s);
const selection = new Set(["r"]), speakers = [{ name: "Ana" }, { name: "Bo" }];""")
    assert out == [0, 0, 0, 0, 1, 1, 1, 1]


@needs_node
def test_regions_changed_during_the_detection_are_not_replaced_without_asking():
    out = _js("""
document.querySelectorAll = () => [{ focus() { out.push("starts on Cancel"); } }];
answers["/api/vad/one/0"] = [{ start: 0, end: 1 }];
let edit = () => {};
const server = withFilesNow; withFilesNow = async (h, send) => { const r = await server(h, send); edit(); return r; };
await runVad(); out.push(asked.length, applied);                       // nothing changed
edit = () => { now = { Ana: [[0, 1]] }; }; await runVad(); out.push(asked, applied);             // a label, answered No
ask = true; now = {}; await runVad(); out.push(asked.length, applied);
edit = () => {}; await runVad(); out.push(asked.length, applied);      // labels from before it started: Detect again asked about them""",
              LABEL, """let now = {}, applied = 0, withFilesNow = async (h, send) => send(); window.withFiles = (...a) => withFilesNow(...a);
const collectSpeakerRegions = () => now, unassignedRegions = () => [], applySpans = () => { applied++; };""",
              _fn("mayDrop"), _between(LABEL_JS, "// The regions as they were", "// Speech regions from a detection"))
    question = ["Use the detected speech regions on Label Track? This removes the current regions and their speaker labels, "
                "which changed while speech was being detected.", "Use detected regions"]
    assert out == [0, 1, "starts on Cancel", [question] * 2, 1, "starts on Cancel", 2, 2, 2, 3]


# --- Open in editor, Shutdown -------------------------------------------------------------------------

@needs_node
def test_open_in_editor_asks_before_a_changed_transcript_goes():
    out = _js("""
const was = JSON.stringify(A);
document.querySelector = () => ({ click() {} });
const b = { disabled: false, focus() { out.push("focus"); } }; answers["/r"] = { merged: A, output_dir: "C:/out" };
editor("#editor-edit", A, A, was); await openBatchResult("/r", b); out.push(asked.length, loaded.length);
editor("#editor-edit", A, B, was); await openBatchResult("/r", b); out.push(asked, loaded.length, b.disabled);
ask = true; await openBatchResult("/r", b); out.push(asked.length, loaded.length, b.disabled);""",
              "const loaded = [], loadEdit = (text) => loaded.push(text), rowError = () => {};", *map(_fn, KEEP), "let batchOpening = 0, editMerged = null;", _fn("openBatchResult"))
    assert out == [0, 1, "focus", [[f"Replace the transcript in Edit Transcript? This removes {CHANGES}.", "Replace"]] * 2, 1, False,
                   2, 2, False]


@needs_node
def test_shutdown_names_the_transcripts_with_changes():
    handler = _between(APP_JS, "// The changed transcripts", "// --- clear cache")
    out = _js("""
const texts = async () => { asked.length = 0; await $("#shutdown-btn").onclick(); return asked[0][0]; };
editor("#editor-transcribe", A, A); editor("#editor-label", A, A); editor("#editor-edit", A, A, JSON.stringify(A)); out.push(await texts());
editor("#editor-edit", A, B, JSON.stringify(A)); out.push(await texts());
editor("#editor-transcribe", A, B); runs = "Not finished yet: 1 download.\\n\\n"; out.push(await texts());
runs = ""; editor("#editor-label", A, B); out.push(await texts());""",
              """let runs = ""; const cutOffByShutdown = async () => runs;""", _fn("unexported"), handler)
    ask, lost = "Stop the WhisperMerger server?", "changes that aren't exported yet. They will be lost.\n\n"
    assert out == [ask, f"The transcript in Edit Transcript has {lost}{ask}",
                   f"Not finished yet: 1 download.\n\nThe transcripts in Transcribe & Merge and Edit Transcript have {lost}{ask}",
                   f"The transcripts in Transcribe & Merge, Label Track and Edit Transcript have {lost}{ask}"]


# --- closing or reloading the page ---------------------------------------------------------------------

LEAVE = ("let runs = ''; const cutOffByShutdown = async () => runs; document.body = {};\n"
         "const asks = () => window.onbeforeunload() !== undefined;")   # the browser asks when it gets an answer


@needs_node
def test_leaving_the_page_asks_only_about_changes_that_are_not_exported():
    handler = _between(APP_JS, "// The changed transcripts", "// --- clear cache")
    out = _js("""
const ids = ["#editor-transcribe", "#editor-label", "#editor-edit"], was = JSON.stringify(A);
const none = () => ids.forEach((id) => editor(id, null, null));
none(); out.push(asks());                                                  // no transcript anywhere
for (const id of ids) {
  none();
  editor(id, A, A, id === "#editor-edit" ? was : null); out.push(asks());  // only looked at
  const box = editor(id, A, B, id === "#editor-edit" ? was : null); out.push(asks());
  box._saved = JSON.stringify(B); out.push(asks());                        // exported
  box._merged = A; out.push(asks());                                       // back to how it arrived
}""", LEAVE, _fn("unexported"), handler)
    assert out == [False] + [False, True, False, False] * 3


@needs_node
def test_a_time_still_being_typed_counts_when_leaving():
    """It reaches the transcript when its box is left. Another box keeps the cursor."""
    handler = _between(APP_JS, "// The changed transcripts", "// --- clear cache")
    out = _js("""
const box = editor("#editor-edit", A, A, JSON.stringify(A));
const typing = (time) => ({ matches: (sel) => time && sel === ".tc input", blur() { box._merged = B; } });
for (const id of ["#editor-transcribe", "#editor-label"]) editor(id, null, null);
document.activeElement = typing(false); out.push(asks());
document.activeElement = typing(true); out.push(asks());""", LEAVE, _fn("unexported"), handler)
    assert out == [False, True]


@needs_node
def test_no_second_question_after_shutdown():
    handler = _between(APP_JS, "// The changed transcripts", "// --- clear cache")
    out = _js("""
for (const id of ["#editor-transcribe", "#editor-label"]) editor(id, null, null);
editor("#editor-edit", A, B, JSON.stringify(A));
await $("#shutdown-btn").onclick(); out.push(asks());                      // Cancel: the page stays
ask = true; await $("#shutdown-btn").onclick(); out.push(Object.getOwnPropertyDescriptor(window, "onbeforeunload").value === null);""", LEAVE, _fn("unexported"), handler)
    assert out == [True, True]


# --- text boxes ---------------------------------------------------------------------------------------

# Boxes on a page that counts its layouts: one for the first measure after a change. A box needs one more
# line once the page has a scrollbar, which it gets when the boxes together are taller than `room`.
BOXES = """
let layouts = 0, dirty = true, bar = false, room = 1e9, hidden = false;
const all = [], layout = () => { if (!dirty) return; dirty = false; layouts++; bar = all.reduce((n, t) => n + (parseInt(t.h) || 20), 0) > room; };
const box = (lines) => { const t = { h: "", dataset: {}, style: { get height() { return t.h; }, set height(v) { if (v !== t.h) { t.h = v; dirty = true; } } },
  get clientWidth() { layout(); return bar ? 85 : 100; },
  get scrollHeight() { layout(); return hidden ? 0 : Math.max(20 * (lines + (bar && lines > 1 ? 1 : 0)), parseInt(t.h) || 0); } }; all.push(t); return t; };
"""


@needs_node
def test_text_boxes_are_measured_in_one_go():
    out = _js("""
for (let i = 0; i < 300; i++) box(1 + i % 4);
grow(...all); out.push(all.slice(0, 5).map((t) => t.h), layouts <= 3);
all.length = 0; room = 100; [1, 2, 3].forEach(box); dirty = true; grow(...all); out.push(all.map((t) => t.h));   // the scrollbar comes with the last one
hidden = true; const t = box(2); dirty = true; grow(t); out.push(t.h, t.dataset.grow);     // a hidden tab: left for later
hidden = false; dirty = true; grow(t); out.push(t.h, "grow" in t.dataset);""", BOXES, _fn("autoGrow").replace("function autoGrow", "function grow"))
    assert out == [["20px", "40px", "60px", "80px", "20px"], True, ["20px", "60px", "80px"], "", "1", "60px", False]


def test_the_editor_sizes_its_boxes_together():
    assert "autoGrow" not in _fn("buildRow").split("txt.onkeydown", 1)[1]
    assert "autoGrow(...table.querySelectorAll" in _fn("renderEditor")
    assert "growWaiting(" in _fn("showTab")
