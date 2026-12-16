"""The Benchmark tab's "Benchmark downloaded models" button while its run is being started (the
click handler in app.js, run in Node). The first run after a server start waits about 10 s for the
speech library to load before the server answers; a second click meanwhile started a second
Benchmark. The button is off from the click, and on again when the start is refused or fails.
Meanwhile the status line says "Starting…", until the run is followed or the failure is said. The
table of an earlier run goes when the new one has started, and stays when the start is refused or fails."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"

STUBS = """
const els = {"#bench-run": {disabled: false}, "#bench-status": {textContent: "", classList: {add() {}, remove() {}}},
             "#bench-progress": {classList: {add() {}, remove() {}}},
             "#bench-results": {style: {display: ""}}, "#bench-shown": {style: {display: ""}}};
let benchShown = { id: "earlier" };
const $ = (s) => els[s];
let answer;                                   // what the pending POST resolves (or rejects) with
const fetch = () => new Promise((res, rej) => { answer = { res, rej }; });
const benchTextSaved = async () => {};
const followed = [], failed = [];
const followBench = (id) => followed.push(id);
const benchFail = (m) => failed.push(m);
const failText = (what, why) => `couldn't ${what}: ${why}`;
const errorText = async (r) => r.reason;
const tick = () => new Promise((r) => setTimeout(r, 0));
"""

CASES = """
(async () => {
  const out = [], said = [], table = [];
  for (const end of ["started", "refused", "no answer"]) {
    benchShown = { id: "earlier" };
    els["#bench-results"].style.display = els["#bench-shown"].style.display = "";
    els["#bench-run"].disabled = false;
    els["#bench-status"].textContent = "idle";
    const click = els["#bench-run"].onclick();
    await tick();
    const during = els["#bench-run"].disabled;
    said.push(els["#bench-status"].textContent);
    const shown = () => benchShown?.id === "earlier" && ["#bench-results", "#bench-shown"].every((s) => els[s].style.display === "");
    const before = shown();
    if (end === "started") answer.res({ ok: true, json: async () => ({ job_id: "j1" }) });
    else if (end === "refused") answer.res({ ok: false, reason: "download a speech model first" });
    else answer.rej(new Error("down"));
    await click;
    out.push([end, during, els["#bench-run"].disabled]);
    const gone = benchShown === null && ["#bench-results", "#bench-shown"].every((s) => els[s].style.display === "none");
    table.push([end, before, shown() ? "stays" : gone ? "gone" : "in part"]);
  }
  process.stdout.write(JSON.stringify({ out, said, table, followed, failed }));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_benchmark_button_is_off_while_its_run_is_being_started():
    src = APP_JS.read_text("utf-8")
    start = src.index('$("#bench-run").onclick')
    code = src[start:src.index("// A failed or refused run", start)]
    start = src.index("function clearBenchRun()")
    code += src[start:src.index("\n}\n", start) + 3]
    run = subprocess.run(["node", "-e", STUBS + code + CASES], capture_output=True, text=True,
                         encoding="utf-8", check=True)
    got = json.loads(run.stdout)
    # (how the start ended, off while it was asked, off afterwards): a started run is followed,
    # and followBench turns the button on again when the run ends.
    assert got["out"] == [["started", True, True], ["refused", True, False], ["no answer", True, False]]
    assert got["said"] == ["Starting…"] * 3
    # an earlier run's table is there until the server has started the new one, and stays if it doesn't
    assert got["table"] == [["started", True, "gone"], ["refused", True, "stays"], ["no answer", True, "stays"]]
    assert got["followed"] == ["j1"]
    assert got["failed"] == ["couldn't start the Benchmark: download a speech model first",
                             "couldn't start the Benchmark: the server didn't answer"]
