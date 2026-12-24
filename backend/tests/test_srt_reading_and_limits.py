"""SRT: a file that names the speaker only on a change opens with every line's speaker, a blank line in a
line's text doesn't end its subtitle, and limits of 0 count as 1."""

import sys
from pathlib import Path

import pytest

from app.export import ExportOptions, to_srt
from app.models import MergedOutput

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402


def _m(*lines, words=False):
    segs = []
    for k, (who, text) in enumerate(lines):
        toks = text.split()
        segs.append({"speaker": who, "start": 10.0 * k, "end": 10.0 * k + 8, "text": text, "words": [
            {"word": t, "start": 10.0 * k + 8 * i / len(toks), "end": 10.0 * k + 8 * (i + 1) / len(toks)}
            for i, t in enumerate(toks)] if words else []})
    return MergedOutput.model_validate({"segments": segs})


def _who(srt):
    return [(s["speaker"], s["text"]) for s in actions._parse_srt(srt)]


def _srt(*bodies):
    return "\n".join(f"{k + 1}\n00:00:{k:02d},000 --> 00:00:{k:02d},900\n{b}\n" for k, b in enumerate(bodies))


def test_an_srt_named_on_a_change_opens_with_every_speaker():
    lines = [("Ana", "one"), ("Ana", "two"), ("Bo", "three"), ("Bo", "four"), ("Ana", "five")]
    assert _who(to_srt(_m(*lines), ExportOptions(label_on_change=True))) == lines


def test_only_an_srt_whose_first_subtitle_is_named_carries_names_on():
    assert _who(_srt("no name", "Ana: hi", "more")) == [("Speaker", "no name"), ("Ana", "hi"), ("Speaker", "more")]
    # the rule for a lone "Name:" stays: a speaker with no text only where that name is used elsewhere
    assert _who(_srt("Ana: hi", "Listen:", "Bo:", "Bo: yes", "Ana:")) == [
        ("Ana", "hi"), ("Ana", "Listen:"), ("Bo", ""), ("Bo", "yes"), ("Ana", "")]
    assert _who(_srt("Listen:", "ok")) == [("Speaker", "Listen:"), ("Speaker", "ok")]


def test_txt_and_csv_are_read_as_before():
    assert [s["speaker"] for s in actions._parse_txt("Ana: hi\nmore")] == ["Ana", "Speaker"]
    assert [s["speaker"] for s in actions._parse_csv("start,end,speaker,text\n0,1,Ana,hi\n1,2,,more")] == ["Ana", "Speaker"]


@pytest.mark.parametrize("text, body", [
    ("one\n\ntwo", "one\ntwo"), ("one\n  \n\t\ntwo", "one\ntwo"), ("one\r\n\r\ntwo", "one\ntwo"),
    ("\n\none", "one"), ("one\n\n", "one"), ("one\ntwo", "one\ntwo"), ("", "")])
@pytest.mark.parametrize("names", [False, True])
def test_a_blank_line_in_the_text_does_not_end_the_subtitle(text, body, names):
    m = MergedOutput.model_validate({"segments": [
        {"speaker": "A", "start": 0, "end": 2, "text": text}, {"speaker": "B", "start": 3, "end": 4, "text": "next"}]})
    a, b = ("A: ", "B: ") if names else ("", "")
    assert to_srt(m, ExportOptions(apply_limits=False, show_speakers=names)) == (
        f"1\n00:00:00,000 --> 00:00:02,000\n{a}{body}\n\n2\n00:00:03,000 --> 00:00:04,000\n{b}next\n")


@pytest.mark.parametrize("words", [False, True])
@pytest.mark.parametrize("extra", [{}, {"label_on_change": True}, {"edited_timing": "whole"}])
def test_limits_of_0_count_as_1(words, extra):
    m = _m(("Ana", "one two three four"), ("Bo", "five six"), words=words)
    of = lambda lines, chars: to_srt(m, ExportOptions(max_lines=lines, chars_per_line=chars, **extra))
    for chars in (42, 8):
        assert of(0, chars) == of(-1, chars) == of(1, chars)
    for lines in (0, 1, 2):
        assert of(lines, 0) == of(lines, 1)
    for srt in (of(0, 42), of(0, 0), of(2, 0)):
        assert " ".join(t for _, t in _who(srt)) == "one two three four five six"
