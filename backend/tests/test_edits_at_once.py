"""edit_lines called several times at once (an AI sending its tool calls together) keeps every edit, and a
save of an edited copy that fails leaves the copy as it was."""

import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.test_actions import actions, api  # noqa: F401  (api: the fixture)

N = 8


def _transcript(path: Path) -> Path:
    path.write_text(json.dumps({"version": "1.0", "sources": [], "segments": [
        {"speaker": "A", "start": float(k), "end": k + 1.0, "text": f"line {k}", "words": [], "flags": []} for k in range(N)]}), "utf-8")
    return path


def _at_once(calls):
    with ThreadPoolExecutor(len(calls)) as pool:
        return [f.result() for f in [pool.submit(c) for c in calls]]


def test_edits_of_a_job_sent_at_once_are_all_kept(api, two_stream_file, monkeypatch):
    job = actions.transcribe([str(two_stream_file)], wait=True)["job_id"]
    for k in range(N - 2):                                       # it has 2 lines, one a track
        actions.edit_lines(job, add_after=0, text="new", speaker="A", start=5.0 + k, end=5.5 + k)
    for _ in range(3):
        _at_once([lambda k=k: actions.edit_lines(job, line=k, text=f"edit {k}") for k in range(N)])
        assert sorted(ln["text"] for ln in actions.get_transcript(job)["lines"]) == [f"edit {k}" for k in range(N)]
        _at_once([lambda k=k: actions.edit_lines(job, line=k, text="reset") for k in range(N)])


def test_edits_of_a_transcript_file_sent_at_once_are_all_kept(tmp_path):
    copy = tmp_path / "copy.json"
    actions.edit_lines(str(_transcript(tmp_path / "t.json")), rename_from="A", rename_to="B", out=str(copy))
    for turn in range(3):
        _at_once([lambda k=k: actions.edit_lines(str(copy), line=k, text=f"edit {turn}.{k}") for k in range(N)])
        assert [s["text"] for s in json.loads(copy.read_text("utf-8"))["segments"]] == [f"edit {turn}.{k}" for k in range(N)]


def test_a_refused_edit_lets_the_next_one_through(tmp_path):
    src = str(_transcript(tmp_path / "t.json"))
    for _ in range(2):
        with pytest.raises(actions.ActionError, match="no line 99"):
            actions.edit_lines(src, line=99, text="x", out=str(tmp_path / "c.json"))
    assert actions.edit_lines(src, line=0, text="x", out=str(tmp_path / "c.json"))["changed_lines"] == 1


def test_the_tool_says_to_send_adding_and_deleting_edits_one_at_a_time():
    import mcp_server
    [tool] = [t for t in asyncio.run(mcp_server.server.list_tools()) if t.name == "edit_lines"]
    assert "add_after, delete, remove_speaker) one at a time" in " ".join(tool.description.split())
    assert {"source", "line", "add_after", "raw"} <= set(tool.input_schema["properties"])


@pytest.mark.parametrize("fails", ["write", "rename"])
def test_a_failed_save_leaves_the_edited_copy_as_it_was(tmp_path, monkeypatch, fails):
    copy = tmp_path / "copy.json"
    actions.edit_lines(str(_transcript(tmp_path / "t.json")), line=0, text="first", out=str(copy))
    before = copy.read_bytes()
    with monkeypatch.context() as m:
        if fails == "write":
            def full(self, data, *a, **k):                       # the file is opened, then the disk is full
                open(self, "w").close()
                raise OSError(28, "No space left on device")
            m.setattr(Path, "write_text", full)
        else:
            m.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError(13, "in use")))
        with pytest.raises(OSError):
            actions.edit_lines(str(copy), line=1, text="second")
    assert copy.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["copy.json", "t.json"]
    actions.edit_lines(str(copy), line=1, text="second")
    assert [s["text"] for s in json.loads(copy.read_text("utf-8"))["segments"]][:2] == ["first", "second"]
