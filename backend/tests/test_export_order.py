"""Every exported file has its lines in start order (ties by end), whatever the order of the list it
was made from: the editor's list can be out of order after an added line or a start changed by hand.
Checked through each way out: the page's download (/api/export, one format or a zip), Export into a
folder (/api/export-to-folder), the CLI and MCP export, and a Batch project's files (export_all)."""

import asyncio
import csv
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.export import ExportOptions, export_all, export_times
from app.main import create_app
from app.models import MergedOutput

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402


def _w(word, start, end):
    return {"word": word, "start": start, "end": end}


def _out_of_order() -> dict:
    """As the editor leaves it: a line added after Ana's 0-5 s goes straight after it although Bo's
    4-9 s started earlier; Cy's start was changed by hand to 1 s and stayed at the bottom; a line with
    no timing follows Bo's."""
    return {"segments": [
        {"speaker": "Ana", "start": 0.0, "end": 5.0, "text": "one", "words": [_w("one", 0.0, 5.0)], "flags": []},
        {"speaker": "Ana", "start": 5.0, "end": 7.0, "text": "three", "words": [], "flags": []},
        {"speaker": "Bo", "start": 4.0, "end": 9.0, "text": "two", "words": [_w("two", 4.0, 9.0)], "flags": []},
        {"speaker": "Bo", "start": 0.0, "end": 0.0, "text": "untimed", "words": [], "flags": ["no_timing"]},
        {"speaker": "Ana", "start": 10.0, "end": 12.0, "text": "five", "words": [], "flags": []},
        {"speaker": "Cy", "start": 1.0, "end": 3.0, "text": "early", "words": [], "flags": []},
        {"speaker": "Bo", "start": 10.0, "end": 11.0, "text": "four", "words": [], "flags": []}]}


# the order every file should have: by start, ties by end; the untimed line stays after Bo's "two"
ORDER = ["one", "early", "two", "untimed", "three", "four", "five"]


def _texts(fmt: str, body: str) -> list[str]:
    if fmt == "srt":
        blocks = [b.split("\n") for b in body.strip().split("\n\n")]
        assert [int(b[0]) for b in blocks] == list(range(1, len(blocks) + 1))   # numbered in written order
        return [b[2].split(": ", 1)[1] for b in blocks]
    if fmt == "txt":
        return [ln.split(": ", 1)[1] for ln in body.splitlines()]
    if fmt == "csv":
        return [r["text"] for r in csv.DictReader(io.StringIO(body))]
    return [s["text"] for s in json.loads(body)["segments"]]


FORMATS = ["srt", "txt", "csv", "json"]


@pytest.fixture
def client():
    return TestClient(create_app())


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("options", [{}, {"pad_seconds": 0.5}, {"safe_cut": True}, {"apply_limits": False}])
def test_the_page_download_is_in_start_order(client, fmt, options):
    r = client.post(f"/api/export?format={fmt}", json={"merged": _out_of_order(), "options": options, "filename": "t"})
    assert r.status_code == 200
    assert _texts(fmt, r.content.decode("utf-8")) == ORDER


def test_a_zip_of_several_formats_is_in_start_order(client):
    r = client.post("/api/export?format=srt,txt,csv,json", json={"merged": _out_of_order(), "options": {}, "filename": "t"})
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        for fmt in FORMATS:
            assert _texts(fmt, z.read(f"t.{fmt}").decode("utf-8")) == ORDER, fmt


def test_export_into_a_folder_is_in_start_order(client, tmp_path):
    r = client.post("/api/export-to-folder", json={"merged": _out_of_order(), "options": {}, "filename": "t",
                                                   "folder": str(tmp_path), "formats": FORMATS})
    assert r.status_code == 200
    for fmt in FORMATS:
        assert _texts(fmt, (tmp_path / f"t.{fmt}").read_text("utf-8")) == ORDER, fmt


def test_safe_cut_times_order_what_is_written(client):
    """With safe cut times chosen, the lines go in the order of the times written."""
    merged = {"segments": [
        {"speaker": "Ana", "start": 1.0, "end": 3.0, "safe_start": 0.4, "safe_end": 3.0, "text": "a", "words": [], "flags": []},
        {"speaker": "Bo", "start": 0.8, "end": 2.0, "safe_start": 0.8, "safe_end": 2.0, "text": "b", "words": [], "flags": []}]}
    texts = lambda opts: _texts("txt", client.post("/api/export?format=txt", json={
        "merged": merged, "options": opts, "filename": "t"}).content.decode("utf-8"))
    assert texts({}) == ["b", "a"] and texts({"safe_cut": True}) == ["a", "b"]


def test_name_on_change_follows_the_written_order(client):
    """SRT's name-only-on-a-change looks at the line before in the file, so it must see time order."""
    merged = {"segments": [
        {"speaker": "Ana", "start": 0.0, "end": 1.0, "text": "a1", "words": [], "flags": []},
        {"speaker": "Ana", "start": 4.0, "end": 5.0, "text": "a3", "words": [], "flags": []},
        {"speaker": "Bo", "start": 2.0, "end": 3.0, "text": "b2", "words": [], "flags": []}]}
    body = client.post("/api/export?format=srt", json={"merged": merged, "options": {"label_on_change": True},
                                                        "filename": "t"}).content.decode("utf-8")
    assert [b.split("\n")[2] for b in body.strip().split("\n\n")] == ["Ana: a1", "Bo: b2", "Ana: a3"]


def test_a_batch_project_writes_in_start_order(tmp_path):
    merged = MergedOutput.model_validate(_out_of_order())
    ex = ExportOptions()
    export_all(export_times(merged, ex), tmp_path, "t", ex)
    for fmt in FORMATS:
        assert _texts(fmt, (tmp_path / f"t.{fmt}").read_text("utf-8")) == ORDER, fmt
    assert [s.text for s in merged.segments][:3] == ["one", "three", "two"]   # the list itself is left alone


@pytest.fixture
def api(monkeypatch, client):
    """The actions pointed at an in-process app instead of the local server."""
    def request(method, path, body=None, timeout=120, raw=False):
        r = client.request(method, path, json=body)
        if r.status_code >= 400:
            raise actions.ActionError(f"{r.status_code}: {r.json().get('detail')}")
        return r.content if raw else r.json()
    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    return client


def test_the_cli_and_mcp_export_are_in_start_order(api, tmp_path):
    import mcp_server
    src = tmp_path / "edited.json"
    src.write_text(json.dumps(_out_of_order()), "utf-8")
    # line numbers edit_lines takes stay the list's order, as get_transcript shows them
    assert [ln["text"] for ln in actions.get_transcript(str(src))["lines"]][:3] == ["one", "three", "two"]
    assert cli.main(["export", str(src), "--formats", "srt,txt,csv,json", "--out", str(tmp_path / "cli")]) == 0
    asyncio.run(mcp_server.server.call_tool("export", {"source": str(src), "formats": FORMATS,
                                                       "out": str(tmp_path / "mcp")}))
    for where in ("cli", "mcp"):
        for fmt in FORMATS:
            assert _texts(fmt, (tmp_path / where / f"edited.{fmt}").read_text("utf-8")) == ORDER, (where, fmt)
