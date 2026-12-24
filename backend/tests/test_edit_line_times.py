"""edit_lines and a line's times: a line given times is no longer marked as having none, and no line can
be made to end before it starts, by an edit or by a padding below 0."""

import json

import pytest

import actions
import cli
from tests.test_actions import api  # noqa: F401  (a fixture)


def _file(tmp_path, *lines):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({actions._EDITED_COPY: True, "segments": [
        {"speaker": "A", "start": s, "end": e, "text": t, "words": [], "flags": flags} for s, e, t, flags in lines]}), "utf-8")
    return str(p)


def _lines(path):
    return actions.get_transcript(path)["lines"]


def test_a_line_given_times_loses_no_timing_and_exports_in_order(api, tmp_path):  # noqa: F811
    p = _file(tmp_path, (0, 0, "late", ["no_timing", "overlap"]), (0, 0, "early", ["no_timing"]), (0, 0, "never", ["no_timing"]))
    actions.edit_lines(p, line=0, start=20, end=22)
    actions.edit_lines(p, line=1, end=2)                     # from 0, where it was
    actions.edit_lines(p, line=2, text="never timed")
    actions.edit_lines(p, line=2, speaker="B")
    assert [ln["flags"] for ln in _lines(p)] == [["overlap"], [], ["no_timing", "edited"]]
    txt = actions.export(p, formats=["txt"], txt_timestamps=False, show_speakers=False)["files"][0]
    assert open(txt, encoding="utf-8").read().split("\n") == ["early", "never timed", "late"]


def test_a_line_cannot_be_made_to_end_before_it_starts(api, tmp_path, capsys):  # noqa: F811
    p = _file(tmp_path, (1, 3, "one", []), (0, 0, "two", ["no_timing"]))
    before = open(p, "rb").read()
    for kw in ({"line": 0, "start": 50}, {"line": 0, "end": 0.5}, {"line": 0, "start": 9, "end": 8, "text": "x"},
               {"line": 1, "start": 5}):
        with pytest.raises(actions.ActionError, match=r"line \d would end \(.* s\) before it starts"):
            actions.edit_lines(p, **kw)
    assert cli.main(["edit-lines", p, "--line", "0", "--start", "50"]) == 1
    assert "before it starts" in capsys.readouterr().err
    assert open(p, "rb").read() == before


def test_a_line_that_already_ends_before_it_starts_stays_editable(api, tmp_path):  # noqa: F811
    p = _file(tmp_path, (50, 2, "bad", []))
    actions.edit_lines(p, line=0, text="better")
    actions.edit_lines(p, line=0, speaker="B")
    actions.edit_lines(p, line=0, text="best", start=50, end=2)   # its own times again: only the text changes
    assert (_lines(p)[0]["text"], _lines(p)[0]["speaker"]) == ("best", "B")
    with pytest.raises(actions.ActionError, match="before it starts"):
        actions.edit_lines(p, line=0, start=40)
    actions.edit_lines(p, line=0, end=52)
    assert (_lines(p)[0]["start"], _lines(p)[0]["end"]) == (50, 52)


def test_a_padding_below_0_is_refused(api, tmp_path):  # noqa: F811
    p = _file(tmp_path, (1, 2, "one", []))
    for kw in ({}, {"preview": True}):
        with pytest.raises(actions.ActionError, match="padding can't be below 0"):
            actions.export(p, pad=-3, **kw)
    assert not (tmp_path / "t.srt").exists()
    assert actions.export(p, pad=0.5)["files"]


def test_help_says_files_of_the_same_name_are_written_over(capsys):
    import asyncio
    import mcp_server
    tools = {t.name: t.description for t in asyncio.run(mcp_server.server.list_tools())}
    for name in ("transcribe", "export"):
        assert "written over" in " ".join(tools[name].split())
        with pytest.raises(SystemExit):
            cli.main([name, "--help"])
        assert "written over" in " ".join(capsys.readouterr().out.split())
