"""The Models page's "When Auto-detect hears Portuguese" option for Portugal says nothing about
punctuation: whether Portugal runs get it is the "Portugal: add punctuation from large-v3" box beside
it, so a claim either way in the option would be wrong in one of the box's two states."""

import re
from pathlib import Path

INDEX = Path(__file__).resolve().parents[2] / "frontend" / "index.html"


def test_the_portugal_option_leaves_punctuation_to_the_box_beside_it():
    page = INDEX.read_text("utf-8")
    select = re.search(r'<select id="auto-portuguese">(.*?)</select>', page, re.S).group(1)
    option = re.search(r'<option value="pt-PT">(.*?)</option>', select).group(1)
    assert option == "treat as Portugal (CAMÕES)"
    assert re.search(r'id="pt-punctuation"> Portugal: add punctuation from large-v3', page)
