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


def test_the_filler_words_box_keeps_the_focus_and_takes_one_click_at_a_time():
    """As a browser does: a box that gets disabled loses the keyboard focus, and a click turns it unless
    the click is canceled."""
    src = APP_JS.read_text("utf-8").replace("\r\n", "\n")
    a = src.index("  const fillerBox = el(")
    out = _node("""const document = { activeElement: null }, FILLERS = { on: false }, saves = [];
let refreshes = 0, saved;
const refresh = () => refreshes++;
const setRemoveFillers = (on) => { saves.push(on); return new Promise((r) => { saved = () => { FILLERS.on = on; r(); }; }); };
const el = (tag, props) => ({ ...props, set disabled(v) { if (v && document.activeElement === this) document.activeElement = null; },
  focus() { document.activeElement = this; },
  press() { let off = false; this.checked = !this.checked; this.onclick?.({ preventDefault() { off = true; } });
    if (off) this.checked = !this.checked; else this.onchange(); } });
""" + src[a:src.index("  const fillerNote", a)] + """
(async () => {
  const out = [], look = () => out.push([document.activeElement === fillerBox, fillerBox.checked, saves.length, refreshes]);
  const settle = async () => { saved(); await new Promise((r) => setTimeout(r)); };
  fillerBox.focus();
  fillerBox.press(); look();                                  // being saved
  fillerBox.press(); look();                                  // pressed again meanwhile: nothing
  await settle(); look();
  fillerBox.press(); await settle(); look();                  // and off again
  process.stdout.write(JSON.stringify(out));
})();""")
    assert out == [[True, True, 1, 0], [True, True, 1, 0], [True, True, 1, 1], [True, False, 2, 2]]
