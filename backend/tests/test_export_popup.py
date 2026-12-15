"""The Export pop-up's own small pieces, run in Node with a stand-in page: the keyboard focus stays on the
format tab or speaker that was used, and "Show the Export pop-up again" is the same in every editor."""

import shutil

import pytest

from tests.test_fillers import APP_JS, _node, _page_fn

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")


def test_the_focus_stays_on_the_button_that_was_used():
    out = _node("const document = { activeElement: null };\n"
                "const button = (name) => ({ name, focus() { document.activeElement = this; } });\n"
                "const box = { children: [], replaceChildren(...n) { if (this.children.includes(document.activeElement)) "
                "document.activeElement = null; this.children = n; } };\n" + _page_fn("replaceButtons") + """
const out = [], draw = (...names) => { replaceButtons(box, names.map(button)); out.push(document.activeElement?.name ?? null); };
draw("srt", "txt", "csv");                                    // nothing focused: nothing is
box.children[1].focus(); draw("srt", "txt", "csv");           // the tab pressed
draw("srt");                                                  // its place is gone
const elsewhere = button("export"); elsewhere.focus(); draw("srt", "txt");
process.stdout.write(JSON.stringify(out));""")
    assert out == [None, "txt", None, "export"]


def test_show_the_popup_again_follows_in_every_editor():
    src = APP_JS.read_text("utf-8").replace("\r\n", "\n")
    a = src.index("const SKIP_EXPORT_POPUP =")
    out = _node("const kept = {}, localStorage = { getItem: (k) => kept[k] ?? null };\n"
                "const buttons = [{ hidden: true }, { hidden: true }];\n"
                "const document = { querySelectorAll: (q) => (q === '.popup-again' ? buttons : []) };\n"
                + src[a:src.index("\n\n", a)] + """
const out = [];
kept["wm-skip-export-summary"] = "1"; syncPopupAgain(); out.push(buttons.map((b) => b.hidden));
delete kept["wm-skip-export-summary"]; syncPopupAgain(); out.push(buttons.map((b) => b.hidden));
process.stdout.write(JSON.stringify(out));""")
    assert out == [[False, False], [True, True]]
