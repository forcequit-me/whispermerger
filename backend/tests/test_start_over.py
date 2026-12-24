"""Start over (Batch, Transcribe & Merge, Label Track) and Load another (Edit Transcript): when it is refused
and when it asks first. The page's own code, run in Node."""

import json

from tests.test_same_speaker_name import needs_node
from tests.test_fillers import APP_JS, _node, _page_fn

PAGE = """
const nodes = {}, $ = (id) => (nodes[id] ||= { disabled: false, style: { display: "none" } });
const errors = [], showError = (n, msg) => errors.push(msg);
const failText = (what, why) => `Couldn't ${what}: ${why}.`;
const asked = [], confirmBox = async (text, ok) => { asked.push([text, ok]); return false; };
const editor = (merged, saved, display = "") => ({ _merged: merged, _saved: saved, closest: () => ({ style: { display } }) });
const out = [];
"""


def _js(script: str, *fns):
    return _node(PAGE + "\n".join(_page_fn(f) for f in fns)
                 + f"(async () => {{{script}\nprocess.stdout.write(JSON.stringify(out)); }})();")


@needs_node
def test_refused_while_the_tabs_run_is_going():
    """Also from the retry of a batch, where only Cancel says so."""
    out = _js("""
out.push(refusedByRun("head", "#run", "#cancel"));
$("#run").disabled = true; out.push(refusedByRun("head", "#run", "#cancel"));
$("#run").disabled = false; $("#cancel").style.display = ""; out.push(refusedByRun("head", "#run", "#cancel"));
out.push(errors);""", "refusedByRun")
    said = "Couldn't start over: a run is in progress; cancel it or let it finish first."
    assert out == [False, True, True, ["", said, said]]


@needs_node
def test_it_asks_only_when_something_would_be_lost():
    out = _js("""
out.push(await mayDrop("Start over?", "Start over", "", false), await mayDrop("Start over?", "Start over", "a", "", "b"), asked);""",
              "mayDrop")
    assert out == [True, False, [["Start over? This removes a and b.", "Start over"]]]


@needs_node
def test_what_an_editor_holds_that_no_file_has():
    m, was = {"segments": [{"text": "hi"}]}, json.dumps({"segments": [{"text": "hi"}]}, separators=(",", ":"))
    out = _js(f"""
const m = {json.dumps(m)}, was = {json.dumps(was)};
out.push(unexported(editor(null)), unexported(editor(m, was)), unexported(editor(m, null, "none")),
  unexported(editor(m, null)), unexported(editor(m, "{{}}")));""", "unexported")
    assert out == ["", "", "", "a transcript that isn't exported yet", "changes to the transcript that aren't exported yet"]


def test_every_tab_has_its_button():
    html = (APP_JS.parent / "index.html").read_text("utf-8")
    code = APP_JS.read_text("utf-8") + (APP_JS.parent / "labeltrack.js").read_text("utf-8")
    for tab in ("batch", "transcribe", "label"):
        assert html.count(f'id="{tab}-over"') == 1 and f'$("#{tab}-over").onclick = startOver' in code
