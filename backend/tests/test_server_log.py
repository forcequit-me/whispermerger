"""The server log (#41): entries in files on disk, kept 7 days or 50 MB, read back with filters through
serverlog.read, GET /api/log, the CLI and the MCP server; and never any transcript text."""

import asyncio
import functools
import json
import logging
import os
import sys
import time
from pathlib import Path

import numpy as np
import pytest
import whisperx
from fastapi.testclient import TestClient

from app import serverlog, transcribe
from app.cache import Cache
from app.main import create_app

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """The log writes to a folder of this test's own (the app's too, when the test starts one)."""
    d = tmp_path / "logs"
    monkeypatch.setenv("WM_LOG_DIR", str(d))
    monkeypatch.setattr(serverlog, "_dir", None)
    monkeypatch.setattr(serverlog, "_file", None)
    serverlog.start(d)
    return d


def _all(d: Path) -> list[dict]:
    return [json.loads(line) for f in serverlog.files(d) for line in f.read_text("utf-8").splitlines()]


# --- writing -------------------------------------------------------------------------------

def test_an_entry_has_time_level_source_run_and_message(folder):
    serverlog.log("gpu", "loaded large-v3 in 4.2 s")
    with serverlog.run("job1"):
        serverlog.log("extract", "a.mov: 2 track(s)", "warning")
        try:
            raise RuntimeError("it broke")
        except RuntimeError:
            serverlog.log("run", "failed", "error", exc=True)
    entries = _all(folder)[-3:]
    assert [(e["level"], e["source"], e["job"], e["message"]) for e in entries] == [
        ("info", "gpu", None, "loaded large-v3 in 4.2 s"), ("warning", "extract", "job1", "a.mov: 2 track(s)"),
        ("error", "run", "job1", "failed")]
    assert "Traceback" in entries[2]["traceback"] and "RuntimeError: it broke" in entries[2]["traceback"]
    assert "traceback" not in entries[0] and "details" not in entries[0]
    t = entries[0]["time"]                         # local time with its offset, to the millisecond
    assert t[10] == "T" and t[19] == "." and t[23] in "+-"


def test_files_are_only_written_once_the_server_started_the_log(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(serverlog, "_dir", None)
    serverlog.log("gpu", "printed only", console="out")
    assert "[gpu] printed only" in capsys.readouterr().out
    monkeypatch.setenv("WM_LOG_DIR", str(tmp_path / "logs"))
    create_app()                                   # the server starts the log
    serverlog.log("gpu", "now in a file")
    assert any(e["message"] == "now in a file" for e in _all(tmp_path / "logs"))


def test_a_new_file_starts_past_the_size(folder, monkeypatch):
    monkeypatch.setattr(serverlog, "FILE_BYTES", 2000)
    for k in range(40):
        serverlog.log("t", f"entry {k} " + "x" * 50)
        time.sleep(0.002)                          # file names are to the millisecond
    names = [f.name for f in serverlog.files(folder)]
    assert len(names) > 1 and names == sorted(names)
    assert all(f.stat().st_size <= 2000 for f in serverlog.files(folder))
    assert [e["message"].split()[1] for e in _all(folder) if e["source"] == "t"] == [str(k) for k in range(40)]


def test_old_files_and_the_oldest_past_50_mb_are_removed_at_start(tmp_path, monkeypatch):
    d = tmp_path / "logs"
    d.mkdir()
    now = time.time()
    for name, age_days, size in [("server-2026-11-01_10-00-00-000.jsonl", 8, 10), ("server-2026-12-08_10-00-00-000.jsonl", 6, 40),
                                 ("server-2026-12-10_10-00-00-000.jsonl", 4, 40), ("server-2026-12-13_10-00-00-000.jsonl", 1, 40)]:
        f = d / name
        f.write_bytes(b"x" * size)
        os.utime(f, (now - age_days * 86400, now - age_days * 86400))
    (d / "notes.txt").write_text("not a log file")
    monkeypatch.setattr(serverlog, "KEEP_BYTES", 100)
    removed = serverlog.cleanup(d, now)
    assert removed == ["server-2026-11-01_10-00-00-000.jsonl", "server-2026-12-08_10-00-00-000.jsonl"]
    assert sorted(f.name for f in d.iterdir()) == ["notes.txt", "server-2026-12-10_10-00-00-000.jsonl",
                                                   "server-2026-12-13_10-00-00-000.jsonl"]


def test_the_limits_are_7_days_and_50_mb():
    assert serverlog.KEEP_DAYS == 7 and serverlog.KEEP_BYTES == 50_000_000


def test_uvicorn_errors_and_failed_threads_are_in_the_log(folder):
    try:
        raise ValueError("bad request body")
    except ValueError:
        logging.getLogger("uvicorn.error").error("Exception in ASGI application", exc_info=True)
    import threading
    t = threading.Thread(target=lambda: 1 / 0)
    t.start()
    t.join()
    entries = _all(folder)
    http = next(e for e in entries if e["source"] == "http")
    assert http["level"] == "error" and "ValueError: bad request body" in http["traceback"]
    thread = next(e for e in entries if e["source"] == "server")
    assert thread["level"] == "error" and "ZeroDivisionError" in thread["traceback"]


# --- reading -------------------------------------------------------------------------------

def _some(folder):
    serverlog.log("a", "alpha one", "debug")
    serverlog.log("b", "Beta two", "info", job="job-111")
    serverlog.log("c", "gamma three", "warning", job="job-222")
    serverlog.log("d", "delta four", "error", job="job-111", details={"path": "C:/x/Delta.mov"})


def test_read_filters_by_level_search_job_and_limit(folder):
    _some(folder)
    msgs = lambda **k: [e["message"] for e in serverlog.read(**k)["entries"] if e["source"] in "abcd"]
    assert msgs() == ["alpha one", "Beta two", "gamma three", "delta four"]
    assert msgs(level="warning") == ["gamma three", "delta four"]
    assert msgs(search="BETA") == ["Beta two"]
    assert msgs(search="delta.mov") == ["delta four"]           # in its details
    assert msgs(job="job-111") == ["Beta two", "delta four"]
    assert msgs(job="job-2") == ["gamma three"]                  # the start of an id
    r = serverlog.read(limit=2)
    assert [e["message"] for e in r["entries"]] == ["gamma three", "delta four"] and r["more"] is True
    assert r["folder"] == str(folder)
    with pytest.raises(ValueError, match="isn't one of debug, info, warning, error"):
        serverlog.read(level="loud")


def test_read_pages_back_and_follows_new_entries(folder):
    _some(folder)
    newest = serverlog.read(limit=2)["entries"]
    older = serverlog.read(limit=2, before=newest[0]["id"])
    assert [e["message"] for e in older["entries"]] == ["alpha one", "Beta two"]
    serverlog.log("e", "epsilon five")
    later = serverlog.read(after=newest[-1]["id"])
    assert [e["message"] for e in later["entries"]] == ["epsilon five"] and later["more"] is False
    assert serverlog.read(after=later["entries"][-1]["id"])["entries"] == []


def test_read_since_a_time(folder):
    serverlog.log("a", "before")
    time.sleep(0.05)
    cut = serverlog.read()["entries"][-1]["time"]
    time.sleep(0.05)
    serverlog.log("a", "after")
    assert serverlog.read(since="2000-01-01")["more"] is False
    msgs = lambda since: [e["message"] for e in serverlog.read(since=since)["entries"] if e["source"] == "a"]
    assert msgs(cut) == ["before", "after"]                    # from that time on
    assert msgs(_plus_ms(cut, 10)) == ["after"]
    with pytest.raises(ValueError, match="isn't a time"):
        serverlog.read(since="yesterday")


def _plus_ms(iso: str, ms: int) -> str:
    from datetime import datetime, timedelta
    return (datetime.fromisoformat(iso) + timedelta(milliseconds=ms)).isoformat()


def test_a_line_still_being_written_is_left_for_the_next_read(folder):
    serverlog.log("a", "whole")
    f = serverlog.files(folder)[-1]
    with open(f, "ab") as h:
        h.write(b'{"time": "2026-12-14T10:00:00.000+01:00", "level": "info", "source": "a", "mess')
    assert serverlog.read()["entries"][-1]["message"] == "whole"


def test_as_text_is_one_line_with_the_traceback_below():
    e = {"time": "2026-12-14T09:30:01.123+01:00", "level": "error", "source": "run", "job": "abc",
         "message": "transcription failed", "traceback": "Traceback (most recent call last):\nValueError: x"}
    assert serverlog.as_text(e) == ("2026-12-14 09:30:01.123  ERROR   [run] job abc  transcription failed\n"
                                    "    Traceback (most recent call last):\n    ValueError: x")


# --- the endpoints -------------------------------------------------------------------------

def test_the_log_endpoints(folder):
    client = TestClient(create_app())
    _some(folder)
    r = client.get("/api/log", params={"level": "error"}).json()
    assert [e["message"] for e in r["entries"]] == ["delta four"] and r["folder"] == str(folder)
    e = r["entries"][0]
    assert set(e) == {"id", "time", "level", "source", "job", "message", "details"}
    assert client.get("/api/log", params={"job": "job-222"}).json()["entries"][0]["message"] == "gamma three"
    after = client.get("/api/log", params={"after": e["id"]}).json()
    assert after["entries"] == [] and after["more"] is False
    assert client.get("/api/log", params={"level": "loud"}).status_code == 400
    assert client.get("/api/log", params={"since": "soon"}).status_code == 400
    assert client.get("/api/log", params={"before": "nonsense"}).status_code == 400
    text = client.get("/api/log/download")
    assert text.headers["content-type"].startswith("text/plain")
    assert "attachment" in text.headers["content-disposition"]
    assert "ERROR   [d] job job-111  delta four" in text.text and "[b] job job-111  Beta two" in text.text


# --- a run, the CLI and MCP: what goes in, and that no transcript text does ------------------

SECRET = ["zebracornflake", "quixotic", "marmalade"]          # words no log line would hold by chance


class _Words:
    """A speech model stand-in whose transcript is the secret words."""

    def __call__(self, inputs, *a, **k):          # the progress hook wraps it
        return iter(())

    def transcribe(self, audio, batch_size, language):
        return {"language": "en", "segments": [{"start": 0.2, "end": 1.5, "text": f" {SECRET[0]} {SECRET[1]}"}]}


@pytest.fixture
def run_app(folder, tmp_path, monkeypatch):
    """The app in-process with the real routes, pipeline and transcribe_track; only the models are
    stand-ins (no card). The actions (CLI, MCP) talk to it."""
    monkeypatch.setattr(whisperx, "load_audio", lambda p: np.zeros(16000, dtype=np.float32))
    monkeypatch.setattr(transcribe, "_load_model", functools.lru_cache(maxsize=1)(lambda *a: _Words()))
    monkeypatch.setattr(transcribe.modelstore, "ensure", lambda e: None)
    monkeypatch.setattr(transcribe, "_load_align", functools.lru_cache(maxsize=1)(lambda lang, device: ({}, {})))
    monkeypatch.setattr(whisperx, "align", lambda segs, *a, **k: {"segments": [
        {**s, "words": [{"word": w, "start": s["start"], "end": s["end"]} for w in s["text"].split()]} for s in segs]})
    import torch
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: None)
    monkeypatch.setattr("app.routes.api.unload_models", lambda: None)
    client = TestClient(create_app())
    client.app.state.cache = Cache(tmp_path / "cache")      # never the app's own cache

    def request(method, path, body=None, timeout=120, raw=False):
        r = client.request(method, path, json=body)
        if r.status_code >= 400:
            raise actions._refused(r.status_code, r.text)
        return r.content if raw else r.json()

    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "_listening", lambda timeout=0.5: True)
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    monkeypatch.setattr(actions.time, "sleep", lambda s: None)
    return client


def test_a_run_logs_its_steps_and_never_its_words(run_app, folder, two_stream_file, tmp_path, capsys):
    assert cli.main(["--json", "transcribe", str(two_stream_file), "--names", "Host,Guest", "--wait",
                     "--language", "en"]) == 0
    job = json.loads(capsys.readouterr().out)["job_id"]
    t = actions.get_transcript(job)
    assert SECRET[0] in t["lines"][0]["text"]                  # the transcript has the words...
    assert cli.main(["edit-lines", job, "--line", "0", "--text", f"{SECRET[2]} edited"]) == 0
    assert cli.main(["get-transcript", job]) == 0 and SECRET[2] in capsys.readouterr().out
    import mcp_server
    asyncio.run(mcp_server.server.call_tool("get_transcript", {"source": job}))
    asyncio.run(mcp_server.server.call_tool("export", {"source": job, "out": str(tmp_path / "out"), "formats": ["txt"]}))
    # the same file again: its tracks come from the cache
    again = actions.transcribe([str(two_stream_file)], language="en", wait=True)

    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in SECRET:
        assert word not in raw                                 # ...the log never has them

    mine = [e for e in _all(folder) if e["job"] == job]
    said = [(e["source"], e["message"]) for e in mine]
    assert said[0][0] == "run" and said[0][1].startswith("transcription of 1 file(s), 2 track(s) (")
    assert str(two_stream_file) in said[0][1]
    assert sum(1 for s, m in said if s == "extract" and "2 track(s) extracted in" in m) == 1
    assert sum(1 for s, m in said if s == "transcribe" and "1 piece(s) written by whisper:large-v3 (en) in" in m) == 2
    assert sum(1 for s, m in said if s == "align" and "word timing (en) in" in m) == 2
    assert any(s == "merge" and m.startswith("2 track(s) into 2 line(s) in") for s, m in said)
    assert any(s == "run" and m.startswith("transcription of") and ": done in" in m for s, m in said)
    assert any(e["source"] == "cache" and "saved result reused" in e["message"] for e in _all(folder)
               if e["job"] == again["job_id"])

    calls = [e for e in _all(folder) if e["source"] in ("cli", "mcp")]
    by = {(e["source"], e["details"]["action"]): e for e in calls}
    tr = by[("cli", "transcribe")]
    assert tr["job"] == job and tr["details"]["outcome"] == "ok" and tr["level"] == "info"
    assert tr["details"]["args"] == {"paths": [str(two_stream_file)], "names": ["Host", "Guest"],
                                     "language": "en", "wait": True}
    assert by[("cli", "edit_lines")]["details"]["args"] == {"source": job, "line": 0, "text": "(left out)"}
    assert by[("mcp", "export")]["job"] is None and by[("mcp", "export")]["details"]["outcome"] == "ok"
    assert by[("mcp", "get_transcript")]["details"]["args"] == {"source": job}


def test_a_failed_run_has_its_traceback_and_a_refused_command_is_a_warning(run_app, folder, two_stream_file, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("the stand-in model fell over")
    monkeypatch.setattr(transcribe, "_load_model", broken)
    job = actions.transcribe([str(two_stream_file)], language="en")["job_id"]
    deadline = time.time() + 10
    while actions.get_progress(job)["status"] not in ("error", "done") and time.time() < deadline:
        pass
    failed = next(e for e in _all(folder) if e["job"] == job and e["level"] == "error")
    assert failed["source"] == "run" and "the stand-in model fell over" in failed["message"]
    assert "Traceback" in failed["traceback"] and "RuntimeError" in failed["traceback"]

    assert cli.main(["edit-lines", job, "--line", "99", "--text", "nothing"]) == 1
    refused = [e for e in _all(folder) if e["source"] == "cli"][-1]
    assert refused["level"] == "warning" and refused["details"]["outcome"] == "refused"
    assert refused["message"].startswith("edit_lines: refused in ")


def test_polls_are_debug_and_reading_the_log_is_not_logged(run_app, folder, capsys):
    assert cli.main(["status"]) == 0
    assert cli.main(["get-log"]) == 0
    calls = [e for e in _all(folder) if e["source"] == "cli"]
    assert [(e["details"]["action"], e["level"]) for e in calls] == [("status", "debug")]


def test_the_log_never_starts_the_server(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(actions, "_listening", lambda: False)
    monkeypatch.setattr(actions, "_request", lambda *a, **k: asked.append(a))
    monkeypatch.setattr(actions, "ensure_server", lambda: asked.append("start"))
    assert actions.call(actions.status, {})["running"] is False
    assert asked == []


# --- get_log: the CLI and the MCP server ------------------------------------------------------

def test_get_log_through_the_cli_and_mcp(folder, monkeypatch, capsys):
    monkeypatch.setattr(actions, "_listening", lambda: False)  # no server: get_log reads the files itself
    _some(folder)
    assert cli.main(["--json", "get-log", "--level", "warning", "--limit", "5"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert [e["message"] for e in r["entries"]] == ["gamma three", "delta four"]
    assert r["folder"] == str(folder) and r["files"][0]["name"].startswith("server-") and r["files"][0]["bytes"] > 0
    assert cli.main(["--json", "get-log", "--job", "job-111", "--search", "delta"]) == 0
    assert [e["message"] for e in json.loads(capsys.readouterr().out)["entries"]] == ["delta four"]
    assert cli.main(["--json", "get-log", "--since", "2000-01-01", "--limit", "1"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert [e["message"] for e in r["entries"]] == ["delta four"] and r["more"] is True
    assert cli.main(["get-log", "--level", "error"]) == 0         # as text, as the Log view copies it
    out = capsys.readouterr().out
    assert out.startswith(f"log files in {folder}") and "ERROR   [d] job job-111  delta four" in out
    assert cli.main(["get-log", "--level", "loud"]) == 1
    assert "isn't one of debug, info, warning, error" in capsys.readouterr().err

    import mcp_server
    tools = {t.name: t for t in asyncio.run(mcp_server.server.list_tools())}
    assert tools["get_log"].annotations.read_only_hint is True
    assert {"level", "search", "job", "since", "limit"} <= set(tools["get_log"].input_schema["properties"])
    out = asyncio.run(mcp_server.server.call_tool("get_log", {"level": "warning", "job": "job-222"}))
    assert "gamma three" in str(out) and "delta four" not in str(out)


# --- review fixes ----------------------------------------------------------------------------

LEAK = ["pomegranatexylo", "thundermuffin", "glockenwhistle", "saxifragebloom"]   # in damaged transcripts


def _damaged(tmp_path) -> list:
    """Transcript files (.json) with one damaged line each, the LEAK words in every line."""
    def line(start, *words):
        return {"speaker": "Host", "start": start, "end": start + 1.0, "text": " ".join(words),
                "words": [{"word": w, "start": start, "end": start + 0.5} for w in words]}
    good = [line(0.0, LEAK[0], LEAK[1]), line(2.0, LEAK[2], LEAK[3])]
    no_end = [dict(good[0]), dict(good[1])]
    del no_end[1]["end"]
    bad_word = [dict(good[0]), dict(good[1], words=[{"word": LEAK[3], "start": f"{LEAK[2]} at two"}])]
    bad_start = [dict(good[0]), dict(good[1], start=f"{LEAK[1]} {LEAK[0]}")]
    out = []
    for name, segs in [("no_end", no_end), ("bad_word", bad_word), ("bad_start", bad_start)]:
        f = tmp_path / f"{name}.json"
        f.write_text(json.dumps({"segments": segs}), "utf-8")
        out.append(f)
    return out


def test_a_damaged_transcript_never_puts_its_words_in_the_log(run_app, folder, tmp_path, capsys):
    import mcp_server
    out = tmp_path / "out"
    said = []
    for f in _damaged(tmp_path):
        for argv in (["export", str(f), "--preview", "--formats", "srt,json"],
                     ["export", str(f), "--out", str(out), "--formats", "srt"],
                     ["edit-lines", str(f), "--line", "0", "--speaker", "Guest", "--out", str(out / "e.json")]):
            cli.main(argv)
            said.append(capsys.readouterr().err)
        for tool, args in (("export", {"source": str(f), "preview": True}),
                           ("export", {"source": str(f), "out": str(out)}),
                           ("edit_lines", {"source": str(f), "line": 1, "start": 0.5, "out": str(out / "m.json")})):
            try:
                asyncio.run(mcp_server.server.call_tool(tool, args))
            except Exception as e:
                said.append(str(e))
    assert any(LEAK[2] in s or LEAK[3] in s for s in said)      # the errors shown repeat the words...
    calls = [e for e in _all(folder) if e["source"] in ("cli", "mcp")]
    assert len(calls) == 18 and any(e["details"]["outcome"] != "ok" for e in calls)
    assert any("422: merged.segments.1.end: Field required" in e["message"] for e in calls)   # ...the log: where and what
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in LEAK:
        assert word not in raw                                 # ...and never the words


def test_errors_and_tracebacks_in_the_log_never_hold_the_data_they_were_given(folder):
    from app.models import MergedOutput
    try:
        MergedOutput.model_validate({"segments": [{"text": LEAK[0], "start": 0}]})
    except Exception as e:
        assert LEAK[0] in str(e)                               # pydantic repeats the input
        serverlog.log("http", "Exception in ASGI application", "error", exc=e)
    try:
        try:
            float(LEAK[2])
        except ValueError as e:
            raise RuntimeError(f"couldn't read 'C:\\\\x\\\\talk.json': {e}") from e
    except RuntimeError as e:
        serverlog.log("run", f"failed: {serverlog.error_text(e)}", "error", exc=e)
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in LEAK:
        assert word not in raw
    http, run = _all(folder)[-2:]
    assert "segments.0.end: Field required" in http["traceback"] and "ValidationError: 2 validation error(s)" in http["traceback"]
    assert run["message"] == "failed: couldn't read 'C:\\\\x\\\\talk.json': could not convert string to float: '…'"
    tb = run["traceback"]                                      # the chain, as Python prints it
    assert tb.index("ValueError: could not convert") < tb.index("direct cause") < tb.index("RuntimeError: couldn't read")
    assert serverlog.error_text(TypeError("'<' not supported")) == "'<' not supported"
    assert serverlog.error_text(FileNotFoundError(2, "No such file", "C:/x/a b.json")).endswith("'C:/x/a b.json'")


# --- review fixes ----------------------------------------------------------------------------

LEAK = ["pomegranatexylo", "thundermuffin", "glockenwhistle", "saxifragebloom"]   # in damaged transcripts


def _damaged(tmp_path) -> list:
    """Transcript files (.json) with one damaged line each, the LEAK words in every line."""
    def line(start, *words):
        return {"speaker": "Host", "start": start, "end": start + 1.0, "text": " ".join(words),
                "words": [{"word": w, "start": start, "end": start + 0.5} for w in words]}
    good = [line(0.0, LEAK[0], LEAK[1]), line(2.0, LEAK[2], LEAK[3])]
    no_end = [dict(good[0]), dict(good[1])]
    del no_end[1]["end"]
    bad_word = [dict(good[0]), dict(good[1], words=[{"word": LEAK[3], "start": f"{LEAK[2]} at two"}])]
    bad_start = [dict(good[0]), dict(good[1], start=f"{LEAK[1]} {LEAK[0]}")]
    out = []
    for name, segs in [("no_end", no_end), ("bad_word", bad_word), ("bad_start", bad_start)]:
        f = tmp_path / f"{name}.json"
        f.write_text(json.dumps({"segments": segs}), "utf-8")
        out.append(f)
    return out


def test_a_damaged_transcript_never_puts_its_words_in_the_log(run_app, folder, tmp_path, capsys):
    import mcp_server
    out = tmp_path / "out"
    said = []
    for f in _damaged(tmp_path):
        for argv in (["export", str(f), "--preview", "--formats", "srt,json"],
                     ["export", str(f), "--out", str(out), "--formats", "srt"],
                     ["edit-lines", str(f), "--line", "0", "--speaker", "Guest", "--out", str(out / "e.json")]):
            cli.main(argv)
            said.append(capsys.readouterr().err)
        for tool, args in (("export", {"source": str(f), "preview": True}),
                           ("export", {"source": str(f), "out": str(out)}),
                           ("edit_lines", {"source": str(f), "line": 1, "start": 0.5, "out": str(out / "m.json")})):
            try:
                asyncio.run(mcp_server.server.call_tool(tool, args))
            except Exception as e:
                said.append(str(e))
    assert any(LEAK[2] in s or LEAK[3] in s for s in said)      # the errors shown repeat the words...
    calls = [e for e in _all(folder) if e["source"] in ("cli", "mcp")]
    assert len(calls) == 18 and any(e["details"]["outcome"] != "ok" for e in calls)
    assert any("422: merged.segments.1.end: Field required" in e["message"] for e in calls)   # ...the log: where and what
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in LEAK:
        assert word not in raw                                 # ...and never the words


def test_errors_and_tracebacks_in_the_log_never_hold_the_data_they_were_given(folder):
    from app.models import MergedOutput
    try:
        MergedOutput.model_validate({"segments": [{"text": LEAK[0], "start": 0}]})
    except Exception as e:
        assert LEAK[0] in str(e)                               # pydantic repeats the input
        serverlog.log("http", "Exception in ASGI application", "error", exc=e)
    try:
        try:
            float(LEAK[2])
        except ValueError as e:
            raise RuntimeError(f"couldn't read 'C:\\\\x\\\\talk.json': {e}") from e
    except RuntimeError as e:
        serverlog.log("run", f"failed: {serverlog.error_text(e)}", "error", exc=e)
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in LEAK:
        assert word not in raw
    http, run = _all(folder)[-2:]
    assert "segments.0.end: Field required" in http["traceback"] and "ValidationError: 2 validation error(s)" in http["traceback"]
    assert run["message"] == "failed: couldn't read 'C:\\\\x\\\\talk.json': could not convert string to float: '…'"
    tb = run["traceback"]                                      # the chain, as Python prints it
    assert tb.index("ValueError: could not convert") < tb.index("direct cause") < tb.index("RuntimeError: couldn't read")
    assert serverlog.error_text(TypeError("'<' not supported")) == "'<' not supported"
    assert serverlog.error_text(FileNotFoundError(2, "No such file", "C:/x/a b.json")).endswith("'C:/x/a b.json'")


def test_tests_never_reach_the_apps_port(monkeypatch, capsys):
    """A command a test runs ends by sending its log entry to the server; a running app would keep it
    in its own log. wm_test_scratch points every test at a free port instead."""
    assert actions.PORT != 8756 and os.environ["WHISPERMERGER_PORT"] == str(actions.PORT)
    tried = []
    real = actions.socket.create_connection
    monkeypatch.setattr(actions.socket, "create_connection", lambda a, *k, **kw: tried.append(a) or real(a, *k, **kw))
    assert cli.main(["status"]) == 0
    assert tried and all(port == actions.PORT for _, port in tried)


# --- review fixes ----------------------------------------------------------------------------

LEAK = ["pomegranatexylo", "thundermuffin", "glockenwhistle", "saxifragebloom"]   # in damaged transcripts


def _damaged(tmp_path) -> list:
    """Transcript files (.json) with one damaged line each, the LEAK words in every line."""
    def line(start, *words):
        return {"speaker": "Host", "start": start, "end": start + 1.0, "text": " ".join(words),
                "words": [{"word": w, "start": start, "end": start + 0.5} for w in words]}
    good = [line(0.0, LEAK[0], LEAK[1]), line(2.0, LEAK[2], LEAK[3])]
    no_end = [dict(good[0]), dict(good[1])]
    del no_end[1]["end"]
    bad_word = [dict(good[0]), dict(good[1], words=[{"word": LEAK[3], "start": f"{LEAK[2]} at two"}])]
    bad_start = [dict(good[0]), dict(good[1], start=f"{LEAK[1]} {LEAK[0]}")]
    out = []
    for name, segs in [("no_end", no_end), ("bad_word", bad_word), ("bad_start", bad_start)]:
        f = tmp_path / f"{name}.json"
        f.write_text(json.dumps({"segments": segs}), "utf-8")
        out.append(f)
    return out


def test_a_damaged_transcript_never_puts_its_words_in_the_log(run_app, folder, tmp_path, capsys):
    import mcp_server
    out = tmp_path / "out"
    said = []
    for f in _damaged(tmp_path):
        for argv in (["export", str(f), "--preview", "--formats", "srt,json"],
                     ["export", str(f), "--out", str(out), "--formats", "srt"],
                     ["edit-lines", str(f), "--line", "0", "--speaker", "Guest", "--out", str(out / "e.json")]):
            cli.main(argv)
            said.append(capsys.readouterr().err)
        for tool, args in (("export", {"source": str(f), "preview": True}),
                           ("export", {"source": str(f), "out": str(out)}),
                           ("edit_lines", {"source": str(f), "line": 1, "start": 0.5, "out": str(out / "m.json")})):
            try:
                asyncio.run(mcp_server.server.call_tool(tool, args))
            except Exception as e:
                said.append(str(e))
    assert any(LEAK[2] in s or LEAK[3] in s for s in said)      # the errors shown repeat the words...
    calls = [e for e in _all(folder) if e["source"] in ("cli", "mcp")]
    assert len(calls) == 18 and any(e["details"]["outcome"] != "ok" for e in calls)
    assert any("422: merged.segments.1.end: Field required" in e["message"] for e in calls)   # ...the log: where and what
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in LEAK:
        assert word not in raw                                 # ...and never the words


def test_errors_and_tracebacks_in_the_log_never_hold_the_data_they_were_given(folder):
    from app.models import MergedOutput
    try:
        MergedOutput.model_validate({"segments": [{"text": LEAK[0], "start": 0}]})
    except Exception as e:
        assert LEAK[0] in str(e)                               # pydantic repeats the input
        serverlog.log("http", "Exception in ASGI application", "error", exc=e)
    try:
        try:
            float(LEAK[2])
        except ValueError as e:
            raise RuntimeError(f"couldn't read 'C:\\\\x\\\\talk.json': {e}") from e
    except RuntimeError as e:
        serverlog.log("run", f"failed: {serverlog.error_text(e)}", "error", exc=e)
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in LEAK:
        assert word not in raw
    http, run = _all(folder)[-2:]
    assert "segments.0.end: Field required" in http["traceback"] and "ValidationError: 2 validation error(s)" in http["traceback"]
    assert run["message"] == "failed: couldn't read 'C:\\\\x\\\\talk.json': could not convert string to float: '…'"
    tb = run["traceback"]                                      # the chain, as Python prints it
    assert tb.index("ValueError: could not convert") < tb.index("direct cause") < tb.index("RuntimeError: couldn't read")
    assert serverlog.error_text(TypeError("'<' not supported")) == "'<' not supported"
    assert serverlog.error_text(FileNotFoundError(2, "No such file", "C:/x/a b.json")).endswith("'C:/x/a b.json'")


def test_tests_never_reach_the_apps_port(monkeypatch, capsys):
    """A command a test runs ends by sending its log entry to the server; a running app would keep it
    in its own log. wm_test_scratch points every test at a free port instead."""
    assert actions.PORT != 8756 and os.environ["WHISPERMERGER_PORT"] == str(actions.PORT)
    tried = []
    real = actions.socket.create_connection
    monkeypatch.setattr(actions.socket, "create_connection", lambda a, *k, **kw: tried.append(a) or real(a, *k, **kw))
    assert cli.main(["status"]) == 0
    assert tried and all(port == actions.PORT for _, port in tried)


def test_a_live_read_goes_on_from_what_it_looked_at(folder, monkeypatch):
    serverlog.log("a", "the one error", "error")
    for k in range(30):
        serverlog.log("a", f"busy {k}")
    first = serverlog.read(level="error")
    assert [e["message"] for e in first["entries"]] == ["the one error"]
    newest = serverlog.read()["entries"][-1]["id"]
    assert first["scanned_to"] == newest                         # the newest entry, not the last match
    for k in range(5):
        serverlog.log("a", f"later {k}")
    read = []
    lines = serverlog._lines
    monkeypatch.setattr(serverlog, "_lines", lambda f, start=0: (read.append(1) or x for x in lines(f, start)))
    poll = serverlog.read(level="error", after=first["scanned_to"])
    assert poll["entries"] == [] and len(read) == 6              # the one it started from and the 5 new ones
    assert poll["scanned_to"] == serverlog.read()["entries"][-1]["id"]
    read.clear()
    again = serverlog.read(level="error", after=poll["scanned_to"])
    assert again["entries"] == [] and again["scanned_to"] == poll["scanned_to"] and len(read) == 1
    paged = serverlog.read(after=newest, limit=2)                # past the limit: goes on after the last taken
    assert paged["more"] is True and paged["scanned_to"] == paged["entries"][-1]["id"]
    assert serverlog.read(before=newest)["scanned_to"] is None
    client = TestClient(create_app())                           # its start writes an entry too
    r = client.get("/api/log", params={"level": "error", "after": poll["scanned_to"]}).json()
    assert r["entries"] == [] and r["scanned_to"] == serverlog.read()["entries"][-1]["id"]


# --- review fixes ----------------------------------------------------------------------------

LEAK = ["pomegranatexylo", "thundermuffin", "glockenwhistle", "saxifragebloom"]   # in damaged transcripts


def _damaged(tmp_path) -> list:
    """Transcript files (.json) with one damaged line each, the LEAK words in every line."""
    def line(start, *words):
        return {"speaker": "Host", "start": start, "end": start + 1.0, "text": " ".join(words),
                "words": [{"word": w, "start": start, "end": start + 0.5} for w in words]}
    good = [line(0.0, LEAK[0], LEAK[1]), line(2.0, LEAK[2], LEAK[3])]
    no_end = [dict(good[0]), dict(good[1])]
    del no_end[1]["end"]
    bad_word = [dict(good[0]), dict(good[1], words=[{"word": LEAK[3], "start": f"{LEAK[2]} at two"}])]
    bad_start = [dict(good[0]), dict(good[1], start=f"{LEAK[1]} {LEAK[0]}")]
    out = []
    for name, segs in [("no_end", no_end), ("bad_word", bad_word), ("bad_start", bad_start)]:
        f = tmp_path / f"{name}.json"
        f.write_text(json.dumps({"segments": segs}), "utf-8")
        out.append(f)
    return out


def test_a_damaged_transcript_never_puts_its_words_in_the_log(run_app, folder, tmp_path, capsys):
    import mcp_server
    out = tmp_path / "out"
    said = []
    for f in _damaged(tmp_path):
        for argv in (["export", str(f), "--preview", "--formats", "srt,json"],
                     ["export", str(f), "--out", str(out), "--formats", "srt"],
                     ["edit-lines", str(f), "--line", "0", "--speaker", "Guest", "--out", str(out / "e.json")]):
            cli.main(argv)
            said.append(capsys.readouterr().err)
        for tool, args in (("export", {"source": str(f), "preview": True}),
                           ("export", {"source": str(f), "out": str(out)}),
                           ("edit_lines", {"source": str(f), "line": 1, "start": 0.5, "out": str(out / "m.json")})):
            try:
                asyncio.run(mcp_server.server.call_tool(tool, args))
            except Exception as e:
                said.append(str(e))
    assert any(LEAK[2] in s or LEAK[3] in s for s in said)      # the errors shown repeat the words...
    calls = [e for e in _all(folder) if e["source"] in ("cli", "mcp")]
    assert len(calls) == 18 and any(e["details"]["outcome"] != "ok" for e in calls)
    assert any("422: merged.segments.1.end: Field required" in e["message"] for e in calls)   # ...the log: where and what
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in LEAK:
        assert word not in raw                                 # ...and never the words


def test_errors_and_tracebacks_in_the_log_never_hold_the_data_they_were_given(folder):
    from app.models import MergedOutput
    try:
        MergedOutput.model_validate({"segments": [{"text": LEAK[0], "start": 0}]})
    except Exception as e:
        assert LEAK[0] in str(e)                               # pydantic repeats the input
        serverlog.log("http", "Exception in ASGI application", "error", exc=e)
    try:
        try:
            float(LEAK[2])
        except ValueError as e:
            raise RuntimeError(f"couldn't read 'C:\\\\x\\\\talk.json': {e}") from e
    except RuntimeError as e:
        serverlog.log("run", f"failed: {serverlog.error_text(e)}", "error", exc=e)
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in LEAK:
        assert word not in raw
    http, run = _all(folder)[-2:]
    assert "segments.0.end: Field required" in http["traceback"] and "ValidationError: 2 validation error(s)" in http["traceback"]
    assert run["message"] == "failed: couldn't read 'C:\\\\x\\\\talk.json': could not convert string to float: '…'"
    tb = run["traceback"]                                      # the chain, as Python prints it
    assert tb.index("ValueError: could not convert") < tb.index("direct cause") < tb.index("RuntimeError: couldn't read")
    assert serverlog.error_text(TypeError("'<' not supported")) == "'<' not supported"
    assert serverlog.error_text(FileNotFoundError(2, "No such file", "C:/x/a b.json")).endswith("'C:/x/a b.json'")


def test_tests_never_reach_the_apps_port(monkeypatch, capsys):
    """A command a test runs ends by sending its log entry to the server; a running app would keep it
    in its own log. wm_test_scratch points every test at a free port instead."""
    assert actions.PORT != 8756 and os.environ["WHISPERMERGER_PORT"] == str(actions.PORT)
    tried = []
    real = actions.socket.create_connection
    monkeypatch.setattr(actions.socket, "create_connection", lambda a, *k, **kw: tried.append(a) or real(a, *k, **kw))
    assert cli.main(["status"]) == 0
    assert tried and all(port == actions.PORT for _, port in tried)


def test_a_live_read_goes_on_from_what_it_looked_at(folder, monkeypatch):
    serverlog.log("a", "the one error", "error")
    for k in range(30):
        serverlog.log("a", f"busy {k}")
    first = serverlog.read(level="error")
    assert [e["message"] for e in first["entries"]] == ["the one error"]
    newest = serverlog.read()["entries"][-1]["id"]
    assert first["scanned_to"] == newest                         # the newest entry, not the last match
    for k in range(5):
        serverlog.log("a", f"later {k}")
    read = []
    lines = serverlog._lines
    monkeypatch.setattr(serverlog, "_lines", lambda f, start=0: (read.append(1) or x for x in lines(f, start)))
    poll = serverlog.read(level="error", after=first["scanned_to"])
    assert poll["entries"] == [] and len(read) == 6              # the one it started from and the 5 new ones
    assert poll["scanned_to"] == serverlog.read()["entries"][-1]["id"]
    read.clear()
    again = serverlog.read(level="error", after=poll["scanned_to"])
    assert again["entries"] == [] and again["scanned_to"] == poll["scanned_to"] and len(read) == 1
    paged = serverlog.read(after=newest, limit=2)                # past the limit: goes on after the last taken
    assert paged["more"] is True and paged["scanned_to"] == paged["entries"][-1]["id"]
    assert serverlog.read(before=newest)["scanned_to"] is None
    client = TestClient(create_app())                           # its start writes an entry too
    r = client.get("/api/log", params={"level": "error", "after": poll["scanned_to"]}).json()
    assert r["entries"] == [] and r["scanned_to"] == serverlog.read()["entries"][-1]["id"]


def _no_server(monkeypatch):
    """No server on the port: every connection is refused at once; what was tried is kept."""
    tried = {"connect": [], "request": []}

    def connect(addr, timeout=None):
        tried["connect"].append(timeout)
        raise ConnectionRefusedError("refused")
    monkeypatch.setattr(actions.socket, "create_connection", connect)
    monkeypatch.setattr(actions.urllib.request, "urlopen", lambda *a, **k: tried["request"].append(k.get("timeout")))
    return tried


def test_a_command_that_found_the_server_down_logs_nothing_and_waits_for_nothing(monkeypatch):
    tried = _no_server(monkeypatch)
    began = time.monotonic()
    assert actions.call(actions.status, {}, "cli")["running"] is False
    assert time.monotonic() - began < 0.2
    assert tried == {"connect": [0.5], "request": []}            # status's own look, and no other


def test_the_log_entry_waits_at_most_a_moment(monkeypatch):
    def local():                                                 # an action that never asked the server
        return {"ok": True}
    tried = _no_server(monkeypatch)
    assert actions.call(local, {}, "cli") == {"ok": True}
    assert tried == {"connect": [actions.LOG_TIMEOUT_S], "request": []} and actions.LOG_TIMEOUT_S <= 0.3

    sent = []                                                    # a server that takes the connection, then hangs
    monkeypatch.setattr(actions.socket, "create_connection", lambda a, timeout=None: type("S", (), {"close": lambda s: None})())
    monkeypatch.setattr(actions, "_request", lambda m, p, b=None, timeout=120, raw=False: sent.append(timeout) or (_ for _ in ()).throw(TimeoutError()))
    assert actions.call(local, {}, "cli") == {"ok": True} and sent == [actions.LOG_TIMEOUT_S]

    def ctrl_c(*a, **k):                                         # Ctrl+C while it sends: the command's own answer stands
        raise KeyboardInterrupt
    monkeypatch.setattr(actions, "_request", ctrl_c)
    assert actions.call(local, {}, "cli") == {"ok": True}


# --- review fixes ----------------------------------------------------------------------------

LEAK = ["pomegranatexylo", "thundermuffin", "glockenwhistle", "saxifragebloom"]   # in damaged transcripts


def _damaged(tmp_path) -> list:
    """Transcript files (.json) with one damaged line each, the LEAK words in every line."""
    def line(start, *words):
        return {"speaker": "Host", "start": start, "end": start + 1.0, "text": " ".join(words),
                "words": [{"word": w, "start": start, "end": start + 0.5} for w in words]}
    good = [line(0.0, LEAK[0], LEAK[1]), line(2.0, LEAK[2], LEAK[3])]
    no_end = [dict(good[0]), dict(good[1])]
    del no_end[1]["end"]
    bad_word = [dict(good[0]), dict(good[1], words=[{"word": LEAK[3], "start": f"{LEAK[2]} at two"}])]
    bad_start = [dict(good[0]), dict(good[1], start=f"{LEAK[1]} {LEAK[0]}")]
    out = []
    for name, segs in [("no_end", no_end), ("bad_word", bad_word), ("bad_start", bad_start)]:
        f = tmp_path / f"{name}.json"
        f.write_text(json.dumps({"segments": segs}), "utf-8")
        out.append(f)
    return out


def test_a_damaged_transcript_never_puts_its_words_in_the_log(run_app, folder, tmp_path, capsys):
    import mcp_server
    out = tmp_path / "out"
    said = []
    for f in _damaged(tmp_path):
        for argv in (["export", str(f), "--preview", "--formats", "srt,json"],
                     ["export", str(f), "--out", str(out), "--formats", "srt"],
                     ["edit-lines", str(f), "--line", "0", "--speaker", "Guest", "--out", str(out / "e.json")]):
            cli.main(argv)
            said.append(capsys.readouterr().err)
        for tool, args in (("export", {"source": str(f), "preview": True}),
                           ("export", {"source": str(f), "out": str(out)}),
                           ("edit_lines", {"source": str(f), "line": 1, "start": 0.5, "out": str(out / "m.json")})):
            try:
                asyncio.run(mcp_server.server.call_tool(tool, args))
            except Exception as e:
                said.append(str(e))
    assert any(LEAK[2] in s or LEAK[3] in s for s in said)      # the errors shown repeat the words...
    calls = [e for e in _all(folder) if e["source"] in ("cli", "mcp")]
    assert len(calls) == 18 and any(e["details"]["outcome"] != "ok" for e in calls)
    assert any("422: merged.segments.1.end: Field required" in e["message"] for e in calls)   # ...the log: where and what
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in LEAK:
        assert word not in raw                                 # ...and never the words


def test_errors_and_tracebacks_in_the_log_never_hold_the_data_they_were_given(folder):
    from app.models import MergedOutput
    try:
        MergedOutput.model_validate({"segments": [{"text": LEAK[0], "start": 0}]})
    except Exception as e:
        assert LEAK[0] in str(e)                               # pydantic repeats the input
        serverlog.log("http", "Exception in ASGI application", "error", exc=e)
    try:
        try:
            float(LEAK[2])
        except ValueError as e:
            raise RuntimeError(f"couldn't read 'C:\\\\x\\\\talk.json': {e}") from e
    except RuntimeError as e:
        serverlog.log("run", f"failed: {serverlog.error_text(e)}", "error", exc=e)
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in LEAK:
        assert word not in raw
    http, run = _all(folder)[-2:]
    assert "segments.0.end: Field required" in http["traceback"] and "ValidationError: 2 validation error(s)" in http["traceback"]
    assert run["message"] == "failed: couldn't read 'C:\\\\x\\\\talk.json': could not convert string to float: '…'"
    tb = run["traceback"]                                      # the chain, as Python prints it
    assert tb.index("ValueError: could not convert") < tb.index("direct cause") < tb.index("RuntimeError: couldn't read")
    assert serverlog.error_text(TypeError("'<' not supported")) == "'<' not supported"
    assert serverlog.error_text(FileNotFoundError(2, "No such file", "C:/x/a b.json")).endswith("'C:/x/a b.json'")


def test_tests_never_reach_the_apps_port(monkeypatch, capsys):
    """A command a test runs ends by sending its log entry to the server; a running app would keep it
    in its own log. wm_test_scratch points every test at a free port instead."""
    assert actions.PORT != 8756 and os.environ["WHISPERMERGER_PORT"] == str(actions.PORT)
    tried = []
    real = actions.socket.create_connection
    monkeypatch.setattr(actions.socket, "create_connection", lambda a, *k, **kw: tried.append(a) or real(a, *k, **kw))
    assert cli.main(["status"]) == 0
    assert tried and all(port == actions.PORT for _, port in tried)


def test_a_live_read_goes_on_from_what_it_looked_at(folder, monkeypatch):
    serverlog.log("a", "the one error", "error")
    for k in range(30):
        serverlog.log("a", f"busy {k}")
    first = serverlog.read(level="error")
    assert [e["message"] for e in first["entries"]] == ["the one error"]
    newest = serverlog.read()["entries"][-1]["id"]
    assert first["scanned_to"] == newest                         # the newest entry, not the last match
    for k in range(5):
        serverlog.log("a", f"later {k}")
    read = []
    lines = serverlog._lines
    monkeypatch.setattr(serverlog, "_lines", lambda f, start=0: (read.append(1) or x for x in lines(f, start)))
    poll = serverlog.read(level="error", after=first["scanned_to"])
    assert poll["entries"] == [] and len(read) == 6              # the one it started from and the 5 new ones
    assert poll["scanned_to"] == serverlog.read()["entries"][-1]["id"]
    read.clear()
    again = serverlog.read(level="error", after=poll["scanned_to"])
    assert again["entries"] == [] and again["scanned_to"] == poll["scanned_to"] and len(read) == 1
    paged = serverlog.read(after=newest, limit=2)                # past the limit: goes on after the last taken
    assert paged["more"] is True and paged["scanned_to"] == paged["entries"][-1]["id"]
    assert serverlog.read(before=newest)["scanned_to"] is None
    client = TestClient(create_app())                           # its start writes an entry too
    r = client.get("/api/log", params={"level": "error", "after": poll["scanned_to"]}).json()
    assert r["entries"] == [] and r["scanned_to"] == serverlog.read()["entries"][-1]["id"]


def _no_server(monkeypatch):
    """No server on the port: every connection is refused at once; what was tried is kept."""
    tried = {"connect": [], "request": []}

    def connect(addr, timeout=None):
        tried["connect"].append(timeout)
        raise ConnectionRefusedError("refused")
    monkeypatch.setattr(actions.socket, "create_connection", connect)
    monkeypatch.setattr(actions.urllib.request, "urlopen", lambda *a, **k: tried["request"].append(k.get("timeout")))
    return tried


def test_a_command_that_found_the_server_down_logs_nothing_and_waits_for_nothing(monkeypatch):
    tried = _no_server(monkeypatch)
    began = time.monotonic()
    assert actions.call(actions.status, {}, "cli")["running"] is False
    assert time.monotonic() - began < 0.2
    assert tried == {"connect": [0.5], "request": []}            # status's own look, and no other


def test_the_log_entry_waits_at_most_a_moment(monkeypatch):
    def local():                                                 # an action that never asked the server
        return {"ok": True}
    tried = _no_server(monkeypatch)
    assert actions.call(local, {}, "cli") == {"ok": True}
    assert tried == {"connect": [actions.LOG_TIMEOUT_S], "request": []} and actions.LOG_TIMEOUT_S <= 0.3

    sent = []                                                    # a server that takes the connection, then hangs
    monkeypatch.setattr(actions.socket, "create_connection", lambda a, timeout=None: type("S", (), {"close": lambda s: None})())
    monkeypatch.setattr(actions, "_request", lambda m, p, b=None, timeout=120, raw=False: sent.append(timeout) or (_ for _ in ()).throw(TimeoutError()))
    assert actions.call(local, {}, "cli") == {"ok": True} and sent == [actions.LOG_TIMEOUT_S]

    def ctrl_c(*a, **k):                                         # Ctrl+C while it sends: the command's own answer stands
        raise KeyboardInterrupt
    monkeypatch.setattr(actions, "_request", ctrl_c)
    assert actions.call(local, {}, "cli") == {"ok": True}


def test_file_names_are_in_utc_so_a_clock_change_keeps_their_order(folder, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import app.serverlog as sl
    summer, winter = timezone(timedelta(hours=1)), timezone(timedelta(hours=0))
    clock = iter([datetime(2026, 10, 25, 2, 30, tzinfo=summer),   # 01:30 UTC
                  datetime(2026, 10, 25, 2, 10, tzinfo=winter)])  # 02:10 UTC, 20 minutes on: the clock went back

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return next(clock).astimezone(tz) if tz else datetime.now()
    monkeypatch.setattr(sl, "datetime", Clock)
    monkeypatch.setattr(sl, "FILE_BYTES", 300)
    monkeypatch.setattr(sl, "_file", None)
    sl.log("a", "first " + "x" * 200)
    sl.log("a", "second " + "x" * 200)
    names = [f.name for f in sl.files(folder) if f.name.startswith("server-2026-10")]
    assert names == ["server-2026-10-25_01-30-00-000Z.jsonl", "server-2026-10-25_02-10-00-000Z.jsonl"]
    assert [e["message"].split()[0] for f in sl.files(folder) if f.name in names
            for e in map(json.loads, f.read_text("utf-8").splitlines())] == ["first", "second"]
