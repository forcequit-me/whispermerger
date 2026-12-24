"""What is typed on the page stays or is refused in words: a line's times, the export file name, a track's
name typed during a run, a line's text on Escape. An SRT with names only on a speaker change gets its
speakers back, the same file can be chosen twice, and a chosen language that isn't the one spoken is said.
The page's own code, run in Node."""

import json

from app.language_check import of_transcript
from tests.test_fillers import APP_JS, _node
from tests.test_page_keeps_work import PAGE, POLL, _between, _fn
from tests.test_same_speaker_name import _merged, needs_node

# Plain objects in place of the page's elements.
DOM = """
const node = (tag, props = {}, ...kids) => {
  const n = { tagName: tag.toUpperCase(), children: [], dataset: {}, style: {}, handlers: {}, textContent: "", ...props };
  const names = new Set((props.className || "").split(" "));
  n.classList = { add: (c) => names.add(c), remove: (c) => names.delete(c), contains: (c) => names.has(c), toggle() {} };
  Object.defineProperty(n, "innerHTML", { set() { n.children = []; } });
  Object.defineProperty(n, "childNodes", { get: () => n.children });
  n.append = (...k) => { k.forEach((c) => { if (typeof c === "object") { n.children.push(c); c.parent = n; } }); };
  n.replaceChildren = (...k) => { n.children = []; n.append(...k); };
  n.after = (o) => { const at = n.parent.children; at.splice(at.indexOf(n) + 1, 0, o); o.parent = n.parent; };
  n.remove = () => { n.parent.children = n.parent.children.filter((c) => c !== n); };
  n.addEventListener = (type, f) => { n.handlers[type] = f; };
  n.closest = () => null;
  n.all = () => n.children.flatMap((c) => [c, ...c.all()]);
  n.has = (c) => names.has(c);
  n.querySelectorAll = (sel) => n.all().filter((c) => c.has(sel.split(".").at(-1)));
  for (const side of ["next", "previous"]) Object.defineProperty(n, side + "ElementSibling", { get() {
    const at = n.parent.children; return at[at.indexOf(n) + (side === "next" ? 1 : -1)] || null; } });
  n.append(...kids);
  return n;
};
const el = node, icon = () => node("svg"), out = [];
const document = { activeElement: null, querySelectorAll: () => [], body: node("body") };
const failText = (what, why) => `Couldn't ${what}: ${why}.`, showError = () => {};
"""


def _js(script, *code):
    return _node("\n".join(code) + f"\n(async () => {{{script}\nprocess.stdout.write(JSON.stringify(out)); }})();")


# --- a line's times, and Escape in its text -------------------------------------------------------------

ROW = DOM + """
const FILLERS = { on: false }, changedByHand = new WeakSet(), CUT_FLAGS = [], segTrack = new WeakMap();
const safeCutTitle = () => "", renderFlags = () => {}, autoGrow = () => {}, toggleClip = () => {};
let drawn = 0; const renderEditor = () => { drawn++; };
const fmtTime = (s) => s.toFixed(2), table = node("table"), rows = node("tbody"); table.append(rows);
const seg = { speaker: "Ana", start: 1, end: 2, text: "one", words: [{}], flags: [] }, merged = { segments: [seg] };
const tr = buildRow(table, merged, seg, 0, null), next = buildRow(table, merged, structuredClone(seg), 1, null); rows.append(tr, next);
const [start, end] = [tr.children[1].children[0], tr.children[2].children[0]], txt = tr._textInput;
const refused = () => table.querySelectorAll("tr.add-refused").map((r) => r.children[0].textContent);
"""
ROW_CODE = [_fn(n) for n in ("fmtTimeShort", "parseTime", "refuseAdd", "focusSibling", "buildRow")]


@needs_node
def test_a_typed_time_takes_a_comma_and_what_is_no_time_is_put_back_with_the_reason():
    out = _js("""
const type = (box, v) => { box.value = v; box.onchange(); };
for (const v of ["00:00:05,500", "00:00:05.500", "1:05", "01:00:05.5", " 7 ", "7,25", "0", "00:00:01."]) { type(start, v); out.push(seg.start); }
out.push(refused());
type(start, "3"); type(end, "4"); out.push(changedByHand.has(seg)); changedByHand.delete(seg);
for (const v of ["00:00:06:12", "00:00:06;12", "soon", "", "5,5,5", "-5", "1:", "1e3", "12abc"]) { type(end, v); out.push([seg.end, end.value]); }
out.push(changedByHand.has(seg), refused());
type(start, "x"); out.push(refused());                 // one reason at a time
let at = null; next._textInput.focus = () => { at = "next"; }; next._textInput.setSelectionRange = () => {};
focusSibling(tr, 1); out.push(at);                      // the reason's own row is no line
type(start, "2"); out.push(seg.start, refused());""", *ROW_CODE, ROW)
    why = "it must be a time such as 1:05:30, 1:05.5 or 65.5 (hours:minutes:seconds, minutes:seconds or seconds)."
    assert out[:9] == [5.5, 5.5, 65, 3605.5, 7, 7.25, 0, 1, []]
    assert out[9] is True
    assert out[10:19] == [[4, "4.00"]] * 9
    assert out[19:] == [False, [f"Couldn't change the end time: {why}"], [f"Couldn't change the start time: {why}"], "next", 2, []]


@needs_node
def test_escape_undoes_only_what_was_typed_since_the_cursor_came_in():
    out = _js("""
const come = () => { document.activeElement = txt; txt.onfocus?.(); }, go = () => { document.activeElement = null; txt.onblur?.(); };
const type = (v) => { txt.value = v; txt.oninput(); }, esc = () => txt.onkeydown({ key: "Escape" });
come(); type("two"); go();                              // an earlier edit, and a new time
start.value = "1.5"; start.onchange();
come(); type("three"); esc(); out.push(seg.text, seg.start, seg.flags, changedByHand.has(seg), drawn);
go(); come(); type("four"); txt.onblur?.(); txt.onfocus?.(); type("five"); esc(); out.push(seg.text);   // another window in between""",
              *ROW_CODE, ROW)
    assert out == ["two", 1.5, ["edited"], True, 1, "two"]


@needs_node
def test_escape_takes_the_edited_mark_off_a_line_that_was_not_changed_before():
    out = _js("""document.activeElement = txt; txt.onfocus?.(); txt.value = "two"; txt.oninput(); out.push(seg.flags.length);
txt.onkeydown({ key: "Escape" }); out.push(seg.text, seg.flags, changedByHand.has(seg));""", *ROW_CODE, ROW)
    assert out == [1, "one", [], False]


# --- the export file name -------------------------------------------------------------------------------

@needs_node
def test_a_typed_export_name_is_kept_for_its_transcript_and_an_emptied_box_gets_the_default():
    out = _js("""
const merged = { segments: [], sources: [{ filename: "talk.mp4" }] }, other = structuredClone(merged);
const container = node("div"); container._disabled = new Set(); let was;
const nameBox = (m) => buildExportPanel(container, m).all().find((n) => n.tagName === "INPUT" && /Transcript|mine/.test(n.value));
const type = (box, v) => { box.value = v; box.oninput?.(); box.onchange?.(); };
let box = nameBox(merged); was = box.value; out.push(was.startsWith("talk Transcript ("));
type(box, "mine"); out.push(nameBox(merged).value, nameBox(other).value === was);
box = nameBox(merged); type(box, "  "); out.push(box.value === was, nameBox(merged).value === was);""",
              DOM, """const SAVED = {}, saveSettings = () => {}, FILLERS = { on: false }, openedName = new WeakMap(), localStorage = { getItem: () => null };""",
              _fn("distinctSpeakers"), _between(APP_JS, "function transcriptName(", "// What Export writes from this editor now")
              .replace("window.exportFolder = exportFolder;", ""))
    assert out == [True, "mine", True, True, True]


# --- an SRT with names only on a speaker change -----------------------------------------------------------

READ = [next(ln for ln in APP_JS.read_text("utf-8").splitlines() if ln.startswith("const JOINED = ")),
        *(_fn(n) for n in ("parseSrtTime", "speakerLines", "parseSrt", "parseTxt"))]


def _read(*bodies, fmt="Srt"):
    text = ("\n".join(f"{i}\n00:00:0{i},000 --> 00:00:0{i},500\n{b}\n" for i, b in enumerate(bodies, 1)) if fmt == "Srt"
            else "\n".join(f"[00:00:0{i},000 --> 00:00:0{i},500] {b}" for i, b in enumerate(bodies, 1)))
    out = _js(f"out.push(...parse{fmt}({json.dumps(text)}));", "const out = [];", *READ)
    return [(s["speaker"], s["text"]) for s in out]


@needs_node
def test_an_srt_line_without_a_name_gets_the_one_before_it():
    assert _read("Ana: hi", "how are you", "Bo: fine", "thanks", "Ana: good") == [
        ("Ana", "hi"), ("Ana", "how are you"), ("Bo", "fine"), ("Bo", "thanks"), ("Ana", "good")]
    # a lone "Name:" is a line of that speaker without text, and any other lone word with a colon is text
    assert _read("Ana: hi", "Bo: yes", "Ana:", "well", "Listen:") == [
        ("Ana", "hi"), ("Bo", "yes"), ("Ana", ""), ("Ana", "well"), ("Ana", "Listen:")]
    assert _read("Ana:", "well", "Ana: hi") == [("Ana", ""), ("Ana", "well"), ("Ana", "hi")]


@needs_node
def test_an_srt_whose_first_line_has_no_name_and_a_txt_read_as_before():
    assert _read("hi", "Note: this", "how are you") == [("Speaker", "hi"), ("Note", "this"), ("Speaker", "how are you")]
    assert _read("Ana: hi", "how are you", fmt="Txt") == [("Ana", "hi"), ("Speaker", "how are you")]


# --- the same file chosen again ---------------------------------------------------------------------------

@needs_node
def test_the_same_transcript_file_can_be_chosen_again():
    """A file input says "change" only when its value is another one than before."""
    out = _js("""
const FRAME_RATES = [], setEditFrameRate = 0, setEditTimelineStart = 0, attachEditAudio = 0, resetEdit = 0, loadEdit = 0;
const nodes = {}, $ = (id) => (nodes[id] ||= node("div")), readTranscriptFile = (f) => out.push(f.name);
const input = $("#file-input-edit"); input.files = []; let value = "";
Object.defineProperty(input, "value", { get: () => value, set: (v) => { value = v; if (!v) input.files = []; } });
const choose = (name) => { if (value === name) return; value = name; input.files = [{ name }]; input.onchange(); };
INIT
choose("a.srt"); choose("a.srt"); choose("b.srt");""".replace("INIT", _between(APP_JS, "(function initEditTab()", "// Collapse the editor back")), DOM)
    assert out == ["a.srt", "a.srt", "b.srt"]


# --- names typed during a run -----------------------------------------------------------------------------

# One run from Transcribe & Merge to its end, by the page's own runPipeline and pollJob.
NAMES = [PAGE, POLL.replace("trackOf = () => ({}), ", ""), """
const el = (tag, props) => ({ ...props, dispatchEvent() { this.oninput(); } });
globalThis.Event = class {};
const gatherOptions = () => ({}), uploaded = []; let stageReached = -1, boxes = [];
document.querySelectorAll = (sel) => (sel === "#sources input" ? boxes : [{ focus() { out.push("starts on Cancel"); } }]);
const names = () => editorBox()._merged.segments.map((s) => s.speaker), editorBox = () => nodes["#editor-transcribe"];
// files: the names on each file's tracks; result: the transcript the run brings
function page(files) {
  asked.length = 0; document.activeElement = null;
  uploaded.splice(0, 9, ...files.map((tracks, i) => ({ file_id: `f${i}`, folder: "", source: { sequence: i, duration: 9, tracks: tracks.map((speaker, k) => ({ track_index: k, speaker })) } })));
  boxes = uploaded.flatMap((it) => it.source.tracks.map((t) => speakerInput(it, t)));
  const box = editor("#editor-transcribe", null, null); box._disabled = new Set(); nodes["#result-panel"] = box.panel; box.panel.style.display = "none";
}
async function start() { answers["/api/transcribe"] = { job_id: "j" }; answers["/api/progress/j"] = { status: "running" }; await runPipeline(); await settle(); }
async function end(result) { answers["/api/progress/j"] = result ? { status: "done" } : { status: "canceled" }; answers["/api/result/j"] = result; later.pop()(); await settle(); if (result) editorBox()._arrived = JSON.stringify(result); }
const come = (i) => { document.activeElement = boxes[i]; boxes[i].onfocus(); }, letters = (i, v) => { boxes[i].value = v; boxes[i].oninput(); };
const go = async (i) => { document.activeElement = null; await boxes[i].onchange(); };
const type = async (i, v) => { come(i); letters(i, v); await go(i); };
""", _between(APP_JS, "const trackOf = ", "function renderEditor("),
         *(_fn(n) for n in ("distinctSpeakers", "speakerInput", "setAside", "growWaiting", "mayDrop", "unexported")),
         _between(APP_JS, "const nameKey = ", "// Says under a file's tracks"),
         _between(APP_JS, "const tickedTracks = ", "function renderSources("), _fn("runPipeline"), _fn("pollJob")]


def _names(script):
    return _js(script, *NAMES)


@needs_node
def test_a_name_typed_during_a_run_is_in_its_transcript_without_a_question():
    out = _names(f"""
page([["Guest", "Host", "Host"]]); await start(); await type(0, "Ana"); await type(2, "Bo");
out.push($("#run-btn").disabled); await end({json.dumps(_merged(["Guest", "Host (track 2)", "Host (track 3)"]))});
out.push(names(), asked.length, editorBox()._merged.sources[0].tracks.map((t) => t.speaker), editorBox()._merged.languages.map((x) => x.speaker),
  {{ ...editorBox()._preview.trackOf }});
await type(0, "Cam"); out.push(names());                       // after the run, as before
page([["Ana", "Bo"]]); await start(); await type(0, "Bo"); await type(1, "Ana"); await end({json.dumps(_merged(["Ana", "Bo"]))});
out.push(names(), asked.length);                               // swapped
page([["Ana", "Bo"], ["Cam", "Dee"]]); await start(); await type(0, "Cam"); await type(2, "Ana");
await end({json.dumps(_merged(["Ana", "Bo"], ["Cam", "Dee"]))}); out.push(names(), asked.length);       // swapped between joined files
page([["Ana", "Bo"]]); await start(); await type(0, "Bo"); await end({json.dumps(_merged(["Ana", "Bo"]))});
out.push(names(), asked.length);                               // one file's tracks stay apart, by the number
page([["Ana", "Bo"]]); await start(); await type(0, "Cam"); await type(0, "Ana "); await end({json.dumps(_merged(["Ana", "Bo"]))});
out.push(names(), asked.length);                               // back as it was""")
    assert out == [True, ["Ana", "Host (track 2)", "Bo"], 0, ["Ana", "Host (track 2)", "Bo"], ["Ana", "Host (track 2)", "Bo"],
                   {"Ana": 0, "Host (track 2)": 1, "Bo": 2}, ["Cam", "Host (track 2)", "Bo"],
                   ["Bo", "Ana"], 0, ["Cam", "Bo", "Ana", "Dee"], 0, ["Bo (track 1)", "Bo"], 0, ["Ana", "Bo"], 0]


@needs_node
def test_a_name_typed_during_a_run_that_joins_two_speakers_is_asked_about_when_the_transcript_comes():
    m = json.dumps(_merged(["Ana", "Bo"], ["Cam", "Dee"]))
    out = _names(f"""
page([["Ana", "Bo"], ["Cam", "Dee"]]); await start(); await type(0, "Dee"); out.push(asked.length); await end({m});
out.push([...asked], names(), boxes[0].value, uploaded[0].source.tracks[0].speaker);
ask = true; page([["Ana", "Bo"], ["Cam", "Dee"]]); await start(); await type(0, "Dee"); await end({m});
out.push(asked.length, names(), boxes[0].value);
ask = false; page([["Ana"], ["Cam"], ["Eve"]]); await start(); await type(0, "Cam"); await type(1, "Eve");
await end({json.dumps(_merged(["Ana"], ["Cam"], ["Eve"]))}); out.push(asked.length, names(), boxes[1].value);   // called off, but another one has its old name by now: kept apart""")
    q = ['Join "Ana" (1 line) with "Dee" (1 line)? This transcript already has a speaker "Dee". All these lines get that '
         "name and can't be separated again.", "Join speakers"]
    assert out == [0, "starts on Cancel", [q], ["Ana", "Bo", "Cam", "Dee"], "Ana", "Ana",
                   "starts on Cancel", 1, ["Dee", "Bo", "Cam", "Dee"], "Dee",
                   "starts on Cancel", 1, ["Cam", "Cam (track 1)", "Eve"], "Cam"]


@needs_node
def test_a_name_half_typed_when_the_transcript_comes_goes_in_once_it_is_finished():
    out = _names(f"""
page([["Guest", "Host"]]); await start(); await type(0, "Ana"); come(0); letters(0, "An"); await end({json.dumps(_merged(["Guest", "Host"]))});
out.push(names()); letters(0, "Anton"); await go(0); out.push(names(), asked.length);""")
    assert out == [["Ana", "Host"], ["Anton", "Host"], 0]


@needs_node
def test_a_run_without_a_transcript_leaves_its_names_to_the_one_that_is_back():
    m = _merged(["Guest", "Host"])
    out = _names(f"""
page([["Guest", "Host"]]); await start(); await end({json.dumps(m)});
await start(); await type(0, "Ana"); out.push(names(), editorBox().panel.style.display);         // out of sight: not yet
await end(null); out.push(names(), editorBox().panel.style.display, asked.length);
ask = true; await start(); await end({json.dumps(_merged(["Ana", "Host"]))}); out.push(names(), asked.length);        // "Transcribe again?" only""")
    assert out == [["Guest", "Host"], "none", ["Ana", "Host"], "", 0, ["Ana", "Host"], 1]


# --- a chosen language that isn't the one spoken --------------------------------------------------------------

SAID = "This sounds like English, but Language is set to Portuguese."


def _heard(*tracks, lines=None):
    """A transcript with a line of each speaker (or of `lines`), its tracks given as (speaker, language, heard)."""
    return {"segments": [{"speaker": name} for name in (lines or [t[0] for t in tracks])],
            "languages": [{"speaker": who, "language": language, **({"heard": heard, "heard_confidence": 0.98} if heard else {})}
                          for who, language, heard in tracks]}


@needs_node
def test_the_editor_says_over_a_transcript_that_it_was_in_another_language():
    """In the words the server uses for the run, the CLI and MCP."""
    transcripts = [_heard(("Ann", "pt", "en")), _heard(("Ann", "pt-PT", "en")),
                   _heard(("Ann", "pt", "en"), ("Bob", "pt", None)), _heard(("Ann", "pt", "en"), ("Bob", "pt", "en")),
                   _heard(("Ann", "pt", "en"), ("Bob", "pt", "fr")), _heard(*[(f"S{n}", "pt", "en") for n in range(5)]),
                   _heard(("Ann", "pt", "en"), ("Ann", "pt", "de")),
                   _heard(("Ann", "pt", "en"), ("Bob", "pt", None), lines=["Bob"]),       # Ann's lines are all removed
                   _heard(("Ann", "en", None)), {"segments": []}]
    out = _js(f"""
const box = node("div");
for (const merged of {json.dumps(transcripts)}) {{ renderEditor(box, merged, null); out.push(box.children[0].has("warn") ? box.children[0].textContent : ""); }}""",
              DOM, "const buildToolbar = () => node('div'), buildSpeakerBar = buildToolbar, buildExportPanel = buildToolbar, "
              'langNames = {}, displayNames = new Intl.DisplayNames(["en"], { type: "language" }), '
              "buildTable = buildToolbar, setShow = () => {}, requestAnimationFrame = () => {};",
              _fn("langName"), _between(APP_JS, "const segTrack = ", "// Per-line ▶ on a multi-track file"))
    assert out[0] == SAID and out[2] == "Ann sounds like English, but Language is set to Portuguese."
    assert out == [of_transcript(t) or "" for t in transcripts]


@needs_node
def test_a_runs_progress_says_it_beside_the_other_warnings():
    out = _js(f"""
const box = node("div"), told = (p) => {{ showGpuNote(box, p); out.push(box.children.map((c) => [c.tagName, c.textContent]), box.hidden); }};
told({{ language_warning: {json.dumps(SAID)} }}); told({{ language_warning: null }}); told({{}});
told({{ gpu_warning: "the card is busy", language_warning: {json.dumps(SAID)} }});""",
              DOM, "const capFirst = (s) => s[0].toUpperCase() + s.slice(1), CARD_FREED = '';", _fn("showGpuNote"))
    assert out == [[["DIV", SAID]], False, [], True, [], True, [["SPAN", "The card is busy."], ["DIV", SAID]], False]


@needs_node
def test_a_batch_row_says_it_on_the_row_it_is_about():
    out = _js(f"""
const SAID = {json.dumps(SAID)}, told = (n) => n.all().filter((c) => c.has("warn") && c.textContent).map((c) => [c.className.split(" ")[0], c.textContent]);
const row = (more) => ({{ status: "running", progress: 0, name: "a.mp4", ...more }});
out.push(told(buildBatchItem(row({{ language_warning: SAID }}), 0, "b", null, false)));               // one transcript
out.push(told(buildBatchItem(row({{ language_warning: SAID, files: [row({{ language_warning: SAID }}), row()] }}), 0, "b", null, false)));   // one per file
out.push(told(buildBatchItem(row({{ files: [row()] }}), 0, "b", null, false)));""",
              DOM, """const projectMeta = () => ({}), fileMeta = projectMeta, projectHead = () => node("div"), projectDetail = projectHead, glideItem = () => {}, glideFile = () => {};
const batchSingle = false, rowPct = () => "", fileDetailText = () => "", fileTiming = () => null, fileActionBtn = projectHead;""",
              _between(APP_JS, "// A project's language_warning", "// One project row:") if "const projectWarning" in APP_JS.read_text("utf-8") else "",
              _fn("buildBatchItem"), _fn("buildBatchFile"))
    assert out == [[["bi-msg", SAID]], [["bf-warn", SAID]], []]
