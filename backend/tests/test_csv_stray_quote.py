"""A CSV transcript with a stray quote in its text keeps every line, and a proper one reads as csv.reader reads it.
The reader of the CLI and MCP (actions._csv_rows) and the page's (parseCsvRows) give the same rows."""

import csv
import io
import json
import sys
from pathlib import Path

import pytest

from tests.test_fillers import _node
from tests.test_page_keeps_work import _fn
from tests.test_same_speaker_name import needs_node

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402

HEAD = "start,end,speaker,text,flags\n"
# the text column as written in the file -> as it is read, with the lines "before" and "after" around it
STRAY = [('5" pipe', '5" pipe'), ('he said "hi', 'he said "hi'), ('he said "hi" twice', 'he said "hi" twice'),
         ('"Hello', '"Hello'), ('"', '"'), ('"""', '"""'), ('"a ""b', '"a ""b'), ('"Hi" she said', "Hi she said")]
CELLS = ["", "a", 'say "hi"', "x, y", "one\ntwo", '"', '""', "é", " spaced ", '",\n"', "\n", "日本語、です"]
PROPER = [[[CELLS[(n * 5 + r * 3 + c * (n % 7 + 1)) % len(CELLS)] for c in range(5)] for r in range(3)] for n in range(24)]


def _written(rows, **how):
    buf = io.StringIO()
    csv.writer(buf, **how).writerows(rows)
    return buf.getvalue()


FILES = [_written(rows, lineterminator=end, quoting=quoting) for rows in PROPER for end in ("\n", "\r\n")
         for quoting in (csv.QUOTE_MINIMAL, csv.QUOTE_ALL)] + [
    "", "\n", "a", "a,", ",", "a,b\n\nc", '"a",', '"a"', '""', '"",""\n', 'a\rb,"c\rd"\r']
BROKEN = [f"{HEAD}0,1,Ana,before,\n1,2,Bo,{cell},\n2,3,Ana,\"after, all\",\n" for cell, _ in STRAY]


@pytest.mark.parametrize("cell, text", STRAY)
def test_a_stray_quote_takes_no_lines(cell, text):
    segs = actions._parse_csv(f"{HEAD}0,1,Ana,before,\n1,2,Bo,{cell},\n2,3,Ana,\"after, all\",edited\n")
    assert [(s["speaker"], s["text"], s["start"], s["flags"]) for s in segs] == [
        ("Ana", "before", 0.0, []), ("Bo", text, 1.0, []), ("Ana", "after, all", 2.0, ["edited"])]


@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_a_proper_csv_reads_as_before(end):
    for rows in PROPER:
        assert actions._csv_rows(_written(rows, lineterminator=end)) == rows
    for text in FILES[:-1]:                       # the last has lone \r, which csv.reader doesn't take from a string
        assert [r for r in actions._csv_rows(text) if any(r)] == [r for r in csv.reader(io.StringIO(text, newline="")) if any(r)]


@needs_node
def test_the_page_reads_the_same_rows():
    texts = FILES + BROKEN
    out = _node(_fn("parseCsvRows") + f"\nprocess.stdout.write(JSON.stringify({json.dumps(texts)}.map(parseCsvRows)));")
    assert out == [actions._csv_rows(t) for t in texts]


@needs_node
def test_the_page_keeps_every_line_too():
    out = _node(_fn("parseCsvRows") + _fn("parseCsv") + f"\nprocess.stdout.write(JSON.stringify({json.dumps(BROKEN)}.map(parseCsv)));")
    assert [[s["text"] for s in segs] for segs in out] == [["before", text, "after, all"] for _, text in STRAY]
