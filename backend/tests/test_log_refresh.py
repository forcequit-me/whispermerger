"""The Log tab's live refresh (logPoll in app.js), run in Node: an answer that comes late, after Pause and
Resume asked again, adds nothing twice."""

import shutil

import pytest

from tests.test_fillers import _node, _page_fn


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_pause_and_resume_during_a_slow_answer_doubles_nothing():
    out = _node("""
const shown = [], asked = [], err = {}, document = { hidden: false }, $ = () => err, LOG_PAGE = 500;
const logView = { entries: [{ id: "f:0" }], paused: false, seq: 1, scannedTo: "f:0" }, logOpen = () => true;
let scheduled = 0;
const logSchedule = () => { scheduled++; }, logLoad = () => { throw new Error("no"); }, failText = (a, b) => a + b;
const logAppend = (items) => shown.push(...items);
const logFetch = ({ after }) => new Promise((answer) => asked.push({ after, answer }));
""" + _page_fn("logPoll") + """
(async () => {
  const late = logPoll();                                       // under way...
  logView.paused = true; logView.paused = false;                // ...Pause, Resume: that asks again
  const second = logPoll();
  const news = { entries: ["one", "two"], more: false, scanned_to: "f:9" };
  asked[0].answer(news); asked[1].answer(news);
  await late; await second;
  const held = logPoll(); logView.paused = true;                // Pause during one: nothing is added
  asked[2].answer({ entries: ["three"], more: false, scanned_to: "f:20" }); await held;
  const during = [...shown]; logView.paused = false;
  const after = logPoll(); asked[3].answer({ entries: ["three"], more: false, scanned_to: "f:20" }); await after;
  process.stdout.write(JSON.stringify([during, shown, asked.map((a) => a.after), scheduled]));
})();""")
    assert out == [["one", "two"], ["one", "two", "three"], ["f:0", "f:0", "f:9", "f:9"], 2]
