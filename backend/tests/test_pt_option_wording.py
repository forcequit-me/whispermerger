"""The Models page's "When Auto-detect hears Portuguese" option for Portugal says nothing about the
model or punctuation: which model writes Portugal's Portuguese is the "Portugal model" setting beside
it, and whether CAMÕES runs get punctuation is the "Portugal: add punctuation from large-v3" box, so
a claim in the option would be wrong in one of their states."""

import re
from pathlib import Path

import actions

INDEX = Path(__file__).resolve().parents[2] / "frontend" / "index.html"


def test_the_portugal_option_leaves_punctuation_to_the_box_beside_it():
    page = INDEX.read_text("utf-8")
    select = re.search(r'<select id="auto-portuguese">(.*?)</select>', page, re.S).group(1)
    option = re.search(r'<option value="pt-PT">(.*?)</option>', select).group(1)
    assert option == "treat as Portugal"
    assert re.search(r'id="pt-punctuation" disabled> Portugal: add punctuation from large-v3', page)
    models = re.search(r'<select id="pt-model">(.*?)</select>', page, re.S).group(1)
    assert re.findall(r'<option value="([^"]+)">', models) == ["large-v3", "camoes"]   # large-v3 first: the default


def test_the_punctuation_box_says_why_it_is_greyed():
    # Greyed with large-v3 as the Portugal model (app.js disables it); the reason shows only then (styles.css).
    page = INDEX.read_text("utf-8")
    assert re.search(r'id="pt-punctuation" disabled>[^<]*<span class="why" hidden>· only with CAMÕES</span></label>', page)
    css = (INDEX.parent / "styles.css").read_text("utf-8")
    assert "label.opt:has(> #pt-punctuation:not(:disabled)) > .why { display: none; }" in css
    js = (INDEX.parent / "app.js").read_text("utf-8")
    assert '$("#pt-punctuation").disabled = data.pt_model !== "camoes";' in js
    # before the settings are known: disabled, and no reason, which would be wrong with CAMÕES chosen
    assert re.search(r'id="pt-punctuation" disabled>', page) and '$("#pt-punctuation ~ .why").hidden = false;' in js


def test_the_punctuation_box_gives_2x_as_the_upper_end_not_the_usual_cost():
    # Measured 2026-12-07: 40% longer on a 55-minute video; loading large-v3 weighs more on short files.
    page = INDEX.read_text("utf-8")
    title, label = re.search(r'<label class="opt" title="([^"]*)">\s*<input type="checkbox" id="pt-punctuation" disabled>'
                             r'([^<]*)<span class="why" hidden>', page).groups()
    assert title.endswith("Up to 2× slower; less on long recordings.")
    assert label.strip() == "Portugal: add punctuation from large-v3 (up to 2× slower)"
    readme = (INDEX.parents[1] / "README.md").read_text("utf-8")
    assert "Portugal runs are up to 2× slower, less on long recordings" in readme
    assert "Up to 2x slower; less on long recordings." in actions.set_pt_punctuation.__doc__  # CLI and MCP help
