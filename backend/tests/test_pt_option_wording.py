"""The Models page's "When Auto-detect hears Portuguese" option for Portugal says nothing about
punctuation: whether Portugal runs get it is the "Portugal: add punctuation from large-v3" box beside
it, so a claim either way in the option would be wrong in one of the box's two states."""

import re
from pathlib import Path

import actions

INDEX = Path(__file__).resolve().parents[2] / "frontend" / "index.html"


def test_the_portugal_option_leaves_punctuation_to_the_box_beside_it():
    page = INDEX.read_text("utf-8")
    select = re.search(r'<select id="auto-portuguese">(.*?)</select>', page, re.S).group(1)
    option = re.search(r'<option value="pt-PT">(.*?)</option>', select).group(1)
    assert option == "treat as Portugal (CAMÕES)"
    assert re.search(r'id="pt-punctuation"> Portugal: add punctuation from large-v3', page)


def test_the_punctuation_box_gives_2x_as_the_upper_end_not_the_usual_cost():
    # Measured 2026-12-07: 40% longer on a 55-minute video; loading large-v3 weighs more on short files.
    page = INDEX.read_text("utf-8")
    title, label = re.search(r'<label class="opt" title="([^"]*)">\s*<input type="checkbox" id="pt-punctuation">'
                             r'([^<]*)</label>', page).groups()
    assert title.endswith("Up to 2× slower; less on long recordings.")
    assert label.strip() == "Portugal: add punctuation from large-v3 (up to 2× slower)"
    readme = (INDEX.parents[1] / "README.md").read_text("utf-8")
    assert "Portugal runs are up to 2× slower, less on long recordings" in readme
    assert "Up to 2x slower; less on long recordings." in actions.set_pt_punctuation.__doc__  # CLI and MCP help
