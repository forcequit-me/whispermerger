"""Which model button takes the keyboard focus after the Models lists are rebuilt (focusAfter in
app.js, run in Node). The focus never moves onto Remove from another button: Enter pressed as a
download ends would delete the model just downloaded."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"

# (the row's buttons after the rebuild, the focused button's label before it, its place from the
#  row's end before it, the button that takes the focus: None for none)
CASES = [
    (["Cancel"], "Download", 0, "Cancel"),              # a download started
    (["Use", "Remove"], "Remove", 0, "Remove"),         # the same button stays
    (["Download"], "Remove", 0, "Download"),            # the model was removed
    (["Use", "Remove"], "Cancel", 0, "Use"),            # a speech download ended: not onto Remove
    (["Remove"], "Cancel", 0, None),                    # a word-timing download ended: no other button
    (["Resume", "Remove"], "Cancel", 0, "Resume"),      # a download was canceled part-way
    (["Cancel"], "Resume", 1, "Cancel"),                # a download resumed
    ([], "Download", 0, None),                          # the row has no button left
]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_focus_never_moves_onto_remove_from_another_button():
    src = APP_JS.read_text("utf-8")
    code = src[src.index("function focusAfter"):src.index("window.focusAfter = focusAfter;")]
    script = (code + f"\nconst CASES = {json.dumps([c[:3] for c in CASES])};\n"
              "process.stdout.write(JSON.stringify(CASES.map(([texts, text, fromEnd]) =>"
              " texts[focusAfter(texts, { text, fromEnd })] ?? null)));\n")
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(run.stdout) == [want for *_, want in CASES]
