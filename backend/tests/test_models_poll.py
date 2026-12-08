"""When the Models page asks for its list again (refreshModels and pollModels in app.js, run in Node).
A download started by a transcription, a batch or a Benchmark appears on the open page without a
click: the list is asked every few seconds while the page is shown, each second during a download,
and not at all once the person is on another page with nothing downloading. A check that finds the
list unchanged redraws nothing."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"

STUBS = """
let shown = true, timer = null, draws = 0, asks = 0, built = 0;
const setTimeout = (fn, ms, ...args) => (timer = { fn, ms, args });
const clearTimeout = (t) => { if (t && t === timer) timer = null; };
const load = { style: { display: "none" }, firstChild: null, className: "",
               replaceChildren(text) { this.firstChild = { textContent: text }; } };
const els = { "#models-load": load, "#models-whisper": { rows: [] }, "#auto-portuguese": {}, "#pt-model": {}, "#pt-punctuation": {}, "#pt-punctuation ~ .why": {},
              "#tab-models": { classList: { contains: () => shown } } };
const $ = (s) => els[s];
const el = () => { built++; return {}; };
let answers = [];                          // one per pending request, oldest first
const fetchTO = () => { asks++; return new Promise((res, rej) => answers.push({ res, rej })); };
const errorText = async () => "refused";
const renderModels = () => { draws++; els["#models-whisper"].rows = [1]; };
const renderGroup = () => {}, annotateLanguages = () => {}, renderMyLanguages = () => {}, fillersFromModels = () => {}, renderWorkingFolder = () => {};
"""

CASES = """
const list = (downloading, free) => ({ disk_free: free,
  models: [{ id: "whisper:tiny", download: downloading ? { active: true, done: downloading } : null }] });
const ok = (data) => ({ ok: true, json: async () => data });
const out = [];
const state = (what) => out.push([what, draws, timer && timer.ms]);
const tick = () => new Promise((r) => process.nextTick(() => setImmediate(r)));
const fire = async (data) => {
  const t = timer; timer = null; t.fn(...t.args);
  if (data) { answers.shift().res(ok(data)); await tick(); }
};
const call = async (data) => { const p = refreshModels(); answers.shift().res(ok(data)); await p; };
(async () => {
  await call(list(0, 100));                state("opened");
  await fire(list(0, 90));                 state("unchanged, only free space moved");
  await fire(list(5, 90));                 state("a run started a download");
  await fire(list(9, 80));                 state("downloading");
  await fire(list(0, 70));                 state("download over");
  let t = timer; timer = null; t.fn(...t.args); answers.shift().rej(new Error("down")); await tick();
  state("no answer");
  const errors = built;
  t = timer; timer = null; t.fn(...t.args); answers.shift().rej(new Error("down")); await tick();
  state("still no answer");
  const rebuilt = built - errors;
  await fire(list(0, 70));                 state("answers again");
  // A check still on its way when a click asks again: its older answer is dropped.
  await fire(null);
  const clicked = refreshModels();
  answers.pop().res(ok(list(3, 70))); await clicked;
  state("clicked Download");
  answers.shift().res(ok(list(0, 70))); await tick();
  state("older answer arrives");
  await call(list(0, 70));
  shown = false; const before = asks;
  await fire(null);                        state("left, timer already set");
  const askedAfterLeaving = asks - before;
  await call(list(0, 70));                 state("on another page");
  await call(list(4, 70));                 state("downloading, on another page");
  process.stdout.write(JSON.stringify({ out, rebuilt, askedAfterLeaving }));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_models_page_keeps_checking_while_it_is_shown():
    src = APP_JS.read_text("utf-8")
    code = src[src.index("let modelsPoll"):src.index("// A refused model button's sentence")]
    run = subprocess.run(["node", "-e", STUBS + code + CASES], capture_output=True, text=True,
                         encoding="utf-8", check=True)
    got = json.loads(run.stdout)
    # (what happened, times the lists were drawn so far, ms until the next check: None for none)
    assert got["out"] == [
        ["opened", 1, 3000],
        ["unchanged, only free space moved", 1, 3000],
        ["a run started a download", 2, 1000],
        ["downloading", 3, 1000],
        ["download over", 4, 3000],
        ["no answer", 4, 3000],
        ["still no answer", 4, 3000],
        ["answers again", 5, 3000],
        ["clicked Download", 6, 1000],
        ["older answer arrives", 6, 1000],
        ["left, timer already set", 7, None],
        ["on another page", 8, None],
        ["downloading, on another page", 9, 1000],
    ]
    assert got["rebuilt"] == 0            # "Try again" stays the same button while checks keep failing
    assert got["askedAfterLeaving"] == 0
