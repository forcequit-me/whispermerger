"""The app's working folder: where it is by default, the "Working folder" setting (page, CLI, MCP),
what it refuses, that runs make their folders in it and delete them, and that a starting server
removes what was left in it, in the system temp folder and in a folder used before. No GPU."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

import actions
import cli
from app import NO_WINDOW, benchmark, leftovers, modelstore
from app.diarize import transcribe_regions
from app.main import create_app
from app.models import InputSource, Track
from app.pipeline import PreparedSource, run_merge_pipeline

REPO = Path(__file__).resolve().parents[2]
SCRATCH = "test-scratch"     # what the setting refuses in place of .test-tmp, in the tests that use `api`
STUB = {"segments": [{"start": 0.0, "end": 1.0, "text": "hi", "words": [{"word": "hi", "start": 0.0, "end": 1.0}]}]}


@pytest.fixture
def work(tmp_path, monkeypatch) -> Path:
    """WM_WORK_DIR, which the test run sets, points the working folder at a folder of this test."""
    path = tmp_path / "work"
    monkeypatch.setenv("WM_WORK_DIR", str(path))
    return path


@pytest.fixture
def default(tmp_path, monkeypatch) -> Path:
    """No WM_WORK_DIR, so the setting counts, and a default in this test's folder in place of .app-tmp
    in the app's folder, which a test never touches."""
    path = tmp_path / "default"
    monkeypatch.delenv("WM_WORK_DIR")
    monkeypatch.setattr(modelstore, "default_working_folder", lambda: path)
    monkeypatch.setattr(leftovers, "_checked", {})    # whether a saved folder can be used: asked afresh
    return path


@pytest.fixture
def api(default, monkeypatch):
    """The actions talk to an in-process app. A test's own folders are all in .test-tmp, which the
    setting refuses: here it refuses SCRATCH in its place (test_test_tmp_is_refused checks .test-tmp)."""
    monkeypatch.setattr(leftovers, "TEST_TMP", SCRATCH)
    client = TestClient(create_app())

    def request(method, path, body=None, timeout=120, raw=False):
        r = client.request(method, path, json=body)
        if r.status_code >= 400:
            raise actions.ActionError(f"{r.status_code}: {r.json().get('detail')}")
        return r.content if raw else r.json()

    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "_listening", lambda: True)
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    return client


def _made_in(work: Path) -> list[Path]:
    return list(work.iterdir()) if work.exists() else []


# --- where it is ---------------------------------------------------------------------------------

def test_by_default_it_is_app_tmp_in_the_apps_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("WM_WORK_DIR")
    assert modelstore.working_folder() == REPO / ".app-tmp"      # only the path: nothing is made there
    modelstore.set_working_folder(tmp_path / "mine")
    assert modelstore.working_folder() == tmp_path / "mine"
    monkeypatch.setenv("WM_WORK_DIR", str(tmp_path / "forced"))       # tests and dev runs: the setting doesn't count
    assert modelstore.working_folder() == tmp_path / "forced"


def test_app_tmp_is_ignored_by_git():
    assert ".app-tmp/" in (REPO / ".gitignore").read_text("utf-8").splitlines()


# --- the setting -----------------------------------------------------------------------------------

def test_the_setting_is_read_and_set_through_actions_cli_and_mcp(api, default, tmp_path, capsys):
    import asyncio
    import mcp_server
    assert actions.list_models()["working_folder"] == str(default)
    mine = tmp_path / "a" / "b"
    assert actions.set_working_folder(str(mine)) == {"working_folder": str(mine)}
    assert mine.is_dir() and list(mine.iterdir()) == []               # made; the write check left nothing
    assert actions.list_models()["working_folder"] == str(mine)
    assert api.get("/api/models").json()["working_folder_default"] == str(default)

    other = tmp_path / "c"
    assert cli.main(["--json", "set-working-folder", "--path", str(other)]) == 0
    assert json.loads(capsys.readouterr().out) == {"working_folder": str(other)}
    assert cli.main(["set-working-folder"]) == 0 and actions.list_models()["working_folder"] == str(default)
    # the folders used before are remembered, so a starting server clears what is left in them
    assert modelstore.working_folders_before() == sorted([str(mine), str(other)])   # the default is in use again

    tools = asyncio.run(mcp_server.server.list_tools())
    tool = next(t for t in tools if t.name == "set_working_folder")
    assert set(tool.input_schema["properties"]) == {"path"} and not tool.annotations.destructive_hint
    asyncio.run(mcp_server.server.call_tool("set_working_folder", {"path": str(mine)}))
    assert actions.list_models()["working_folder"] == str(mine)


def test_a_relative_path_is_refused_by_the_cli_and_mcp_as_by_the_page(api, default, tmp_path, monkeypatch, capsys):
    import asyncio
    import mcp_server
    monkeypatch.chdir(tmp_path)
    assert cli.main(["set-working-folder", "--path", "here"]) == 1
    assert "give a full path" in capsys.readouterr().err
    with pytest.raises(Exception, match="give a full path"):
        asyncio.run(mcp_server.server.call_tool("set_working_folder", {"path": "here"}))
    assert modelstore.working_folder() == default and not (tmp_path / "here").exists()


def test_a_saved_folder_it_cant_use_gives_way_to_the_default_and_says_why(api, default, tmp_path, monkeypatch, capsys):
    from app import main
    (tmp_path / "unplugged").write_text("x")      # no folder can be made in a file: like a drive that isn't there
    gone = tmp_path / "unplugged" / "work"
    modelstore.set_working_folder(gone)
    m = actions.list_models()
    assert m["working_folder"] == str(gone)       # the setting is kept: the drive may come back
    assert m["working_folder_problem"].startswith(f"can't use {gone} (")
    assert m["working_folder_problem"].endswith(f"the default {default} is in use until it can be")
    assert cli.main(["models"]) == 0 and f"working_folder_problem: can't use {gone}" in capsys.readouterr().out
    run = leftovers.make_dir("wm_pipe_")           # runs, the Benchmark and download logs use the default
    assert run.parent == default and leftovers.working_dir() == default
    run.rmdir()
    monkeypatch.delenv("WM_UPLOAD_DIR")
    assert main.upload_dir() == default / leftovers.UPLOADS                    # and so does the page
    assert f"[startup] can't use {gone}" in capsys.readouterr().err
    assert json.loads(modelstore.SETTINGS_FILE.read_text("utf-8"))["working_folder"] == str(gone)

    (tmp_path / "unplugged").unlink()             # the drive is back
    monkeypatch.setattr(leftovers, "CHECK_SECONDS", -1)
    assert leftovers.working_dir() == gone and actions.list_models()["working_folder_problem"] is None


@pytest.mark.parametrize("saved", [None, "blocked", "no drive"])
def test_the_models_are_listed_when_the_default_folder_cant_be_made(api, default, tmp_path, capsys, saved):
    import asyncio
    import mcp_server
    default.rmdir()                                # the starting app made it
    default.write_text("x")                        # no folder can be made where a file is
    why = "Cannot create a file when that file already exists" if os.name == "nt" else "File exists"
    said = f"can't use the default {default} ({why}); runs and model downloads need it"
    if saved:
        (tmp_path / "unplugged").write_text("x")
        gone = tmp_path / "unplugged" / "work" if saved == "blocked" else Path(_missing_drive())
        modelstore.set_working_folder(gone)
        said = f", nor the default {default} ({why}); runs and model downloads need one of them"
    m = actions.list_models()
    assert m["models"] and m["working_folder_problem"].endswith(said)
    if saved:
        first = leftovers.NO_DRIVE if saved == "no drive" else leftovers._checked[gone][1]
        assert m["working_folder_problem"] == f"can't use {gone} ({first}){said}"
    assert cli.main(["models"]) == 0 and m["working_folder_problem"] in capsys.readouterr().out
    got = asyncio.run(mcp_server.server.call_tool("list_models", {}))
    assert json.loads(got.content[0].text)["working_folder_problem"] == m["working_folder_problem"]
    for url in ("gpu", "cache/stats", "settings/fillers", "benchmarks", "benchmark/recording", "log", "log/runs"):
        assert api.get(f"/api/{url}").status_code == 200, url
    with pytest.raises(OSError):                   # what needs the folder still fails
        leftovers.make_dir("wm_pipe_")

    default.unlink()                               # it can be made again
    problem = actions.list_models()["working_folder_problem"]
    assert default.is_dir() and (problem is None if not saved else "is in use" in problem)


# --- the default folder can't be used ---------------------------------------------------------------

FILE_THERE = "Cannot create a file when that file already exists" if os.name == "nt" else "File exists"


def test_the_app_starts_and_works_again_without_a_restart(api, default, monkeypatch, capsys, two_stream_file):
    """With a file where the default folder belongs the server starts, what needs the folder is refused
    with the reason, and once the folder can be made everything works in the same server."""
    from app import main
    monkeypatch.delenv("WM_UPLOAD_DIR")            # as the app runs
    shutil.rmtree(default)
    default.write_text("x")
    said = f"can't use the default {default} ({FILE_THERE}); runs and model downloads need it"
    client = TestClient(create_app(), raise_server_exceptions=False)
    assert f"[startup] {said}" in capsys.readouterr().err
    assert client.get("/").status_code == 200
    assert client.get("/api/models").json()["working_folder_problem"] == said
    fid = client.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()[0]["file_id"]
    needs_it = [("GET", f"/api/audition/{fid}/0"), ("GET", f"/api/clip/{fid}?start=0&dur=1"), ("GET", f"/api/peaks/{fid}"),
                ("GET", f"/api/peaks/{fid}?track=1"), ("GET", f"/api/track-audio/{fid}/1"), ("POST", f"/api/vad/{fid}/1")]
    for method, url in needs_it:
        r = client.request(method, url)
        assert (r.status_code, r.json()) == (503, {"detail": said}), url
    run = client.post("/api/transcribe", json={"sources": [{"file_id": fid, "tracks": [{"track_index": 0, "speaker": "A"}]}]})
    assert _ended(client, run.json()["job_id"])["error"] == said

    default.unlink()
    assert client.get("/api/models").json()["working_folder_problem"] is None
    for method, url in needs_it:
        assert client.request(method, url).status_code == 200, url
    assert main.upload_dir() == default / leftovers.UPLOADS and list((default / leftovers.UPLOADS / "clips").iterdir())


def _ended(client, job_id) -> dict:
    for _ in range(200):
        p = client.get(f"/api/progress/{job_id}").json()
        if p["status"] in ("done", "error", "canceled"):
            return p
        time.sleep(0.05)
    raise AssertionError(f"still running: {p}")


def test_the_app_starts_when_only_the_pages_folder_cant_be_made(api, default, monkeypatch, two_stream_file):
    monkeypatch.delenv("WM_UPLOAD_DIR")
    uploads = default / leftovers.UPLOADS
    uploads.write_text("x")
    client = TestClient(create_app(), raise_server_exceptions=False)
    fid = client.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()[0]["file_id"]
    r = client.get(f"/api/audition/{fid}/0")
    assert (r.status_code, r.json()["detail"]) == (503, f"can't make {uploads} ({FILE_THERE}); the page's previews and Label Track need it")
    # a folder that can be used but for that is saved, and answers so
    assert client.post("/api/settings/working-folder", json={"value": None}).status_code == 200


@pytest.mark.parametrize("what", ["WD,AD", "WD", "AD"])       # new files and folders, files only, folders only
@pytest.mark.parametrize("used", [False, True])              # the page's folders in it aren't there yet, or are
def test_a_pages_folder_that_takes_no_new_files_is_answered_with_the_reason(
        api, default, monkeypatch, two_stream_file, read_only, what, used):
    monkeypatch.delenv("WM_UPLOAD_DIR")
    uploads = default / leftovers.UPLOADS
    client = TestClient(create_app(), raise_server_exceptions=False)
    fid = client.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()[0]["file_id"]
    needs_it = [("GET", f"/api/audition/{fid}/0"), ("GET", f"/api/clip/{fid}?start=0&dur=1"), ("GET", f"/api/peaks/{fid}"),
                ("GET", f"/api/track-audio/{fid}/1"), ("POST", f"/api/vad/{fid}/1"),
                ("POST", "/api/combine")]
    body = {"files": [{"file_id": fid, "track_index": 0}]}
    if used:
        for name in ("samples", "clips", "peaks", "diar", "combined"):
            (uploads / name).mkdir()
    read_only(uploads, f"OI)(CI)({what}")                    # for what is in it too, as a rule on a folder usually is
    for method, url in needs_it:
        r = client.request(method, url, json=body if "combine" in url else None)
        if used and what == "AD":                            # its own folders are there, and take files
            assert r.status_code == 200, (url, r.text)
            continue
        assert r.status_code == 503, (url, r.status_code, r.text)
        said = r.json()["detail"]
        assert said.startswith(f"can't write in {uploads} (") and "denied" in said
        assert said.endswith("); the page's previews and Label Track need it")
    read_only.allow(uploads)
    for method, url in needs_it:
        assert client.request(method, url, json=body if "combine" in url else None).status_code == 200, url
    assert not [p for p in uploads.rglob("*") if p.name.startswith("wm_write_check_")]


def test_back_to_a_default_that_cant_be_used_is_refused_and_nothing_changes(api, default, tmp_path, capsys):
    import asyncio
    import mcp_server
    mine = tmp_path / "mine"
    actions.set_working_folder(str(mine))
    shutil.rmtree(default)
    default.write_text("x")
    before = modelstore.SETTINGS_FILE.read_text("utf-8")
    said = f"can't use the default {default} ({FILE_THERE}), so the setting stays as it was"
    for value in (None, "", "  "):
        r = api.post("/api/settings/working-folder", json={"value": value})
        assert (r.status_code, r.json()["detail"]) == (400, said)
    assert cli.main(["set-working-folder"]) == 1 and said in capsys.readouterr().err
    with pytest.raises(Exception, match="so the setting stays as it was"):
        asyncio.run(mcp_server.server.call_tool("set_working_folder", {}))
    assert modelstore.SETTINGS_FILE.read_text("utf-8") == before
    assert leftovers.working_dir() == mine

    default.unlink()
    assert actions.set_working_folder() == {"working_folder": str(default)}


@pytest.fixture
def read_only():
    """Makes a folder one that nothing can be made in, with a real Windows rule, taken off again at the end."""
    if os.name != "nt":
        pytest.skip("a Windows access rule")
    ruled = []

    def rule(folder: Path, *args):
        subprocess.run(["icacls", str(folder), *args], check=True, capture_output=True, creationflags=NO_WINDOW)

    def deny(folder: Path, what: str = "WD,AD"):
        rule(folder, "/deny", f"*S-1-1-0:({what})")
        ruled.append(folder)

    def allow(folder: Path):
        rule(folder, "/remove:d", "*S-1-1-0")
        ruled.remove(folder)

    deny.allow = allow
    yield deny
    for folder in filter(Path.exists, list(ruled)):      # a run may have deleted its own
        allow(folder)


@pytest.mark.parametrize("what", ["WD,AD", "WD", "AD"])       # new files and folders, files only, folders only
def test_a_default_folder_it_cant_write_in_is_reported(api, default, tmp_path, capsys, read_only, what):
    import asyncio
    import mcp_server
    default.mkdir(exist_ok=True)
    read_only(default, what)
    problem = api.get("/api/models").json()["working_folder_problem"]
    assert problem.startswith(f"can't use the default {default} (") and "denied" in problem
    assert problem.endswith("); runs and model downloads need it")
    assert cli.main(["models"]) == 0 and f"working_folder_problem: {problem}" in capsys.readouterr().out
    got = asyncio.run(mcp_server.server.call_tool("list_models", {}))
    assert json.loads(got.content[0].text)["working_folder_problem"] == problem
    with pytest.raises(OSError) as e:
        leftovers.make_dir("wm_pipe_")
    assert str(e.value) == problem

    (tmp_path / "unplugged").write_text("x")       # and beside a saved folder that can't be used
    modelstore.set_working_folder(tmp_path / "unplugged" / "work")
    both = actions.list_models()["working_folder_problem"]
    assert f", nor the default {default} (" in both and both.endswith("; runs and model downloads need one of them")
    with pytest.raises(actions.ActionError, match="400: can't use the default .*denied.*so the setting stays as it was"):
        actions.set_working_folder()
    with pytest.raises(actions.ActionError, match="can't make or write in .*denied"):
        actions.set_working_folder(str(default))   # named as the folder to use: refused too

    read_only.allow(default)
    assert leftovers.working_dir() == default and "is in use" in actions.list_models()["working_folder_problem"]
    assert [p.name for p in default.iterdir() if p.name != leftovers.UPLOADS] == []      # the check left nothing


def test_the_page_uses_the_new_folder_for_its_own_files_at_once(api, tmp_path, monkeypatch):
    monkeypatch.delenv("WM_UPLOAD_DIR")                 # as the app runs (the app above was made with it)
    actions.set_working_folder(str(tmp_path / "w"))
    assert api.app.state.upload_dir == tmp_path / "w" / leftovers.UPLOADS and api.app.state.upload_dir.is_dir()


def _unplug(drive: Path) -> Path:
    """`drive` (a folder standing in for a removable drive) goes away and nothing can be made where
    it was, as when the drive is pulled out. Returns where it went, for _plug_in."""
    away = drive.with_name(drive.name + "-away")
    drive.rename(away)
    drive.write_text("x")
    return away


def _plug_in(drive: Path, away: Path) -> None:
    drive.unlink()
    away.rename(drive)


def test_a_drive_unplugged_and_plugged_in_while_the_app_runs(api, default, tmp_path, monkeypatch, two_stream_file):
    """The page's files (audition samples, preview clips, Label Track's tracks) and new runs follow the
    working folder in use as the drive goes and comes back, with no restart."""
    monkeypatch.delenv("WM_UPLOAD_DIR")
    drive = tmp_path / "drive"
    saved = drive / "work"
    actions.set_working_folder(str(saved))
    fid = api.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()[0]["file_id"]
    assert api.get(f"/api/audition/{fid}/0").status_code == 200
    assert (saved / leftovers.UPLOADS / "samples" / f"{fid}_t0.wav").is_file()

    away = _unplug(drive)                          # at once: not only after CHECK_SECONDS
    for url in (f"/api/audition/{fid}/1", f"/api/clip/{fid}?start=0.5&dur=1", f"/api/track-audio/{fid}/1",
                f"/api/peaks/{fid}?track=0"):
        assert api.get(url).status_code == 200, url
    uploads = default / leftovers.UPLOADS
    assert (uploads / "samples" / f"{fid}_t1.wav").is_file() and list((uploads / "clips").iterdir())
    assert (uploads / "diar" / f"{fid}_t1.wav").is_file()
    run = leftovers.make_dir("wm_pipe_")
    assert run.parent == default
    run.rmdir()
    assert actions.list_models()["working_folder_problem"].startswith(f"can't use {saved}")

    _plug_in(drive, away)
    monkeypatch.setattr(leftovers, "CHECK_SECONDS", -1)    # the 30 s since the last check have passed
    assert api.get(f"/api/clip/{fid}?start=1&dur=1").status_code == 200
    assert list((saved / leftovers.UPLOADS / "clips").iterdir())
    assert actions.list_models()["working_folder_problem"] is None


def _missing_drive() -> str:
    letter = next((c for c in "ZYXWVUTSRQPONMLKJI" if not os.path.exists(f"{c}:\\")), None)
    if letter is None:
        pytest.skip("every drive letter is in use")
    return f"{letter}:\\wm-work"


def test_a_saved_folder_on_a_drive_that_isnt_there_says_to_plug_it_in(api, default, monkeypatch, capsys):
    import asyncio
    import mcp_server
    gone = Path(_missing_drive())
    modelstore.set_working_folder(gone)
    said = (f"can't use {gone}: its drive isn't there. Plug the drive in or choose another folder; "
            f"until then the default {default} is in use")
    assert actions.list_models()["working_folder_problem"] == said
    assert cli.main(["models"]) == 0 and f"working_folder_problem: {said}" in capsys.readouterr().out
    got = asyncio.run(mcp_server.server.call_tool("list_models", {}))
    assert json.loads(got.content[0].text)["working_folder_problem"] == said


def test_saving_a_folder_on_a_drive_that_isnt_there_says_to_plug_it_in(api, default, capsys):
    import asyncio
    import mcp_server
    gone = _missing_drive()
    said = f"can't use {gone}: its drive isn't there. Plug the drive in or choose another folder"
    r = api.post("/api/settings/working-folder", json={"value": gone})
    assert r.status_code == 400 and r.json()["detail"] == said
    assert cli.main(["set-working-folder", "--path", gone]) == 1 and said in capsys.readouterr().err
    with pytest.raises(Exception, match="its drive isn't there. Plug the drive in"):
        asyncio.run(mcp_server.server.call_tool("set_working_folder", {"path": gone}))
    assert modelstore.working_folder() == default


def test_a_path_with_tilde(api, default, tmp_path, monkeypatch, capsys):
    """~ at the start stands for the user's folder; a folder named ~ further in is a folder like any
    other; ~ followed by a name (another user's folder) is refused with the reason, not a crash."""
    import asyncio
    import mcp_server
    home = tmp_path / "users" / os.environ.get("USERNAME", "me")   # so ~someone could mean users\someone
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("HOME", raising=False)
    assert actions.set_working_folder("~/work") == {"working_folder": str(home / "work")}
    assert actions.set_working_folder("~\\w2") == {"working_folder": str(home / "w2")}
    literal = tmp_path / "~" / "w3"
    assert actions.set_working_folder(str(literal)) == {"working_folder": str(literal)} and literal.is_dir()
    said = "give a full path, such as D:\\WhisperMerger work, not ~someone\\work (only ~ on its own"
    r = api.post("/api/settings/working-folder", json={"value": "~someone\\work"})
    assert r.status_code == 400 and r.json()["detail"].startswith(said)
    assert cli.main(["set-working-folder", "--path", "~someone\\work"]) == 1 and said in capsys.readouterr().err
    with pytest.raises(Exception, match="give a full path"):
        asyncio.run(mcp_server.server.call_tool("set_working_folder", {"path": "~someone\\work"}))
    assert modelstore.working_folder() == literal and not (tmp_path / "users" / "someone").exists()


def test_test_tmp_is_refused(tmp_path):
    for bad in (REPO / ".test-tmp", REPO / ".Test-Tmp" / "x", tmp_path, Path("D:/elsewhere/.test-tmp/x")):
        with pytest.raises(ValueError, match=r"is in a \.test-tmp folder, which every test run empties"):
            leftovers.check_working_folder(str(bad))


@pytest.mark.parametrize("bad, said", [
    ("relative\\folder", "give a full path"),
    (SCRATCH, "every test run empties"),
    (f"inside/{SCRATCH.upper()}/x", "every test run empties"),
    ("a_file", "is a file, not a folder"),
])
def test_a_folder_it_cant_use_is_refused_and_nothing_changes(api, default, tmp_path, bad, said):
    (tmp_path / "a_file").write_text("x")
    value = bad if bad.startswith("relative") else str(tmp_path / bad)
    r = api.post("/api/settings/working-folder", json={"value": value})
    assert r.status_code == 400 and said in r.json()["detail"]
    assert modelstore.working_folder() == default and "working_folder" not in json.loads(
        modelstore.SETTINGS_FILE.read_text("utf-8") if modelstore.SETTINGS_FILE.exists() else "{}")


def test_a_folder_it_cant_write_in_is_refused(api, default, tmp_path, read_only):
    (tmp_path / "locked").mkdir()
    read_only(tmp_path / "locked")                 # the check tries once: it used to try without end
    with pytest.raises(actions.ActionError, match="can't make or write in .*denied"):
        actions.set_working_folder(str(tmp_path / "locked"))
    assert modelstore.working_folder() == default


def test_it_cant_change_while_a_run_or_a_download_is_in_progress(api, default, tmp_path, monkeypatch):
    from app.routes import api as routes
    monkeypatch.setattr(routes, "_gpu_runs", lambda state: [{"kind": "batch", "id": "b1", "state": "running"}])
    with pytest.raises(actions.ActionError, match="409: a batch is in progress"):
        actions.set_working_folder(str(tmp_path / "w"))
    monkeypatch.setattr(routes, "_gpu_runs", lambda state: [])

    class Downloading:
        active = True
    monkeypatch.setitem(modelstore.downloads.downloads, "whisper:tiny", Downloading())
    with pytest.raises(actions.ActionError, match="409: a model download is in progress"):
        actions.set_working_folder(str(tmp_path / "w"))
    assert modelstore.working_folder() == default and not (tmp_path / "w").exists()


# --- runs make their folders there and delete them -----------------------------------------------

def test_a_runs_folder_is_made_in_the_working_folder_and_deleted(work, two_stream_file, monkeypatch):
    seen = []

    def transcribe(wav):
        seen.append(Path(wav))
        return STUB
    src = InputSource(filename="x.mkv", duration=2.0, tracks=[Track(track_index=0, speaker="A")])
    run_merge_pipeline([PreparedSource(str(two_stream_file), src)], transcribe)
    assert seen and all(work in p.parents for p in seen)
    assert seen[0].parents[1].name.startswith(leftovers.owned("wm_pipe_"))
    assert _made_in(work) == []


def test_a_canceled_runs_folder_is_deleted(work, two_stream_file):
    def cancel(wav):
        assert work in Path(wav).parents
        raise RuntimeError("canceled")
    src = InputSource(filename="x.mkv", duration=2.0, tracks=[Track(track_index=0, speaker="A")])
    with pytest.raises(RuntimeError, match="canceled"):
        run_merge_pipeline([PreparedSource(str(two_stream_file), src)], cancel)
    assert _made_in(work) == []


def test_label_tracks_speaker_clips_go_in_the_working_folder(work, tmp_path):
    sf.write(str(tmp_path / "t.wav"), np.zeros(16000 * 10, dtype=np.float32), 16000, subtype="PCM_16")
    seen = []
    transcribe_regions(str(tmp_path / "t.wav"), {"A": [(1, 3)]}, lambda w: seen.append(Path(w)) or STUB)
    assert seen[0].parent.name.startswith(leftovers.owned("wm_diar_")) and seen[0].parent.parent == work
    assert _made_in(work) == []


def test_the_benchmarks_tests_go_in_the_working_folder(work, monkeypatch):
    seen = []

    def tests(tmp, names):
        seen.append(tmp)
        raise RuntimeError("stop here")
    monkeypatch.setattr(benchmark, "_tests", tests)
    with pytest.raises(RuntimeError, match="stop here"):
        benchmark.run(lambda f, m, *_: None, names=["tiny"])
    assert seen[0].parent == work and seen[0].name.startswith(leftovers.owned("wm_bench_"))
    assert _made_in(work) == []


# --- a folder that stops taking new files after its check -------------------------------------------

def _within(seconds: float, do):
    """What `do` returns or raises, on a thread of its own: a call that never ends fails the test instead."""
    import threading
    got = []

    def run():
        try:
            got.append(("returned", do()))
        except Exception as exc:
            got.append(("raised", exc))
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    assert got, f"still busy after {seconds} s"
    return got[0]


def _download():
    """A download of a model that isn't there, as far as its log file."""
    d = modelstore.downloads.start(modelstore.ModelEntry("whisper:standin", "whisper", "Stand-in", 1, repo="acme/tiny"))
    while d.active:
        time.sleep(0.02)
    raise RuntimeError(d.error)


@pytest.mark.parametrize("what", ["run", "label track", "benchmark", "download", "extracted_audio"])
def test_a_folder_that_stops_taking_files_after_its_check_ends_a_run_with_the_reason(
        api, default, tmp_path, monkeypatch, read_only, two_stream_file, what):
    from app import extract
    mine = tmp_path / "mine"
    actions.set_working_folder(str(mine))                       # checked now, and remembered for CHECK_SECONDS
    read_only(mine)
    monkeypatch.setattr(modelstore, "is_installed", lambda e: False)
    monkeypatch.setattr(modelstore, "_plan", lambda e: ({}, lambda: 0, 1))
    monkeypatch.setattr(modelstore, "_free_bytes", lambda p: 10**12)
    monkeypatch.setattr(modelstore, "downloads", modelstore.DownloadManager())
    sf.write(str(tmp_path / "t.wav"), np.zeros(16000 * 10, dtype=np.float32), 16000, subtype="PCM_16")
    src = InputSource(filename="x.mkv", duration=2.0, tracks=[Track(track_index=0, speaker="A")])

    def extracted():
        with extract.extracted_audio(two_stream_file, [0]):
            pass
    start = {"run": lambda: run_merge_pipeline([PreparedSource(str(two_stream_file), src)], lambda w: STUB),
             "label track": lambda: transcribe_regions(str(tmp_path / "t.wav"), {"A": [(1, 3)]}, lambda w: STUB),
             "benchmark": lambda: benchmark.run(lambda f, m, *_: None, names=["tiny"]),
             "download": _download, "extracted_audio": extracted}[what]
    how, exc = _within(10, start)
    assert how == "raised"
    said = str(exc).removeprefix("the download stopped on an error: ")
    assert said.startswith(f"can't make a new {'file' if what == 'download' else 'folder'} in {mine} (") and "denied" in said
    assert said.endswith("); runs and model downloads need it")
    # the check is forgotten: the next run looks again, and uses the default folder
    assert leftovers.working_dir() == default


def test_a_runs_own_folder_that_stops_taking_files_ends_it_with_the_reason(work, two_stream_file, read_only, monkeypatch):
    """The folder of a run takes no more folders for its later files."""
    from app import pipeline
    made = []

    def locked(prefix):
        made.append(leftovers.make_dir(prefix))
        read_only(made[0])
        return made[0]
    monkeypatch.setattr(pipeline, "make_dir", locked)
    src = InputSource(filename="x.mkv", duration=2.0, tracks=[Track(track_index=0, speaker="A")])
    how, exc = _within(10, lambda: run_merge_pipeline([PreparedSource(str(two_stream_file), src)], lambda w: STUB))
    assert how == "raised" and str(exc).startswith(f"can't make a new folder in {made[0]} (")


def test_a_downloads_log_is_gone_once_it_is_closed(work):
    work.mkdir()
    with leftovers.new_file("wm_download_log_") as log:
        assert [p.name.startswith("wm_download_log_") for p in work.iterdir()] == [True]
        subprocess.run([sys.executable, "-c", "import sys; print('a reason', file=sys.stderr)"], stderr=log, check=True)
        log.seek(0)
        assert log.read().strip() == b"a reason"
    assert _made_in(work) == []


# --- a starting server clears what was left -------------------------------------------------------

def _left(root: Path, name: str) -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "track_0.wav").write_bytes(b"\0" * 10)
    return d


@pytest.fixture
def ended():
    proc = subprocess.Popen([sys.executable, "-c", "pass"], creationflags=NO_WINDOW)
    owner = f"o{proc.pid}-{leftovers._started(int(proc._handle)) if os.name == 'nt' else 0}_"
    proc.wait()
    return owner


@pytest.mark.skipif(os.name != "nt", reason="the app runs on Windows")
def test_a_starting_server_clears_the_working_folder_the_system_temp_and_folders_used_before(
        default, tmp_path, monkeypatch, ended):
    system_temp, old, current = tmp_path / "temp", tmp_path / "old", tmp_path / "current"
    monkeypatch.setattr(tempfile, "tempdir", str(system_temp))
    modelstore.set_working_folder(old)
    modelstore.set_working_folder(current)
    assert modelstore.working_folders_before() == sorted([str(default), str(old)])
    gone = [_left(system_temp, f"wm_pipe_{ended}abcd1234"), _left(current, f"wm_perfile_{ended}abcd1234"),
            _left(old, f"wm_diar_{ended}abcd1234"),
            _left(old, f"wm_uploads_{ended}files")]
    mine = Path(tempfile.mkdtemp(prefix=leftovers.owned("wm_bench_"), dir=current))    # this server's: kept
    theirs = _left(old, "notes")                                                     # not the app's: kept
    leftovers.clear_all_left_over()
    assert not any(d.exists() for d in gone) and mine.exists() and theirs.exists()
    # the default (never made here) and the old folder hold nothing of the app's now: forgotten
    assert modelstore.working_folders_before() == []


@pytest.mark.skipif(os.name != "nt", reason="the app runs on Windows")
@pytest.mark.parametrize("set_for_tests", [False, True])      # in the working folder, or in WM_UPLOAD_DIR
def test_a_second_start_leaves_the_running_apps_files(work, tmp_path, monkeypatch, ended, two_stream_file, set_for_tests):
    """The app started again while it runs (a second Startup.bat, the CLI when the app is slow to answer)
    ends at once, since its port is taken, but it first emptied the running app's `wm_uploads`: Label
    Track's audio and the previews were gone. It removes only those of an app that no longer runs."""
    root = work
    if set_for_tests:
        monkeypatch.setenv("WM_UPLOAD_DIR", str(tmp_path / "up"))
        root = tmp_path / "up"
    else:
        monkeypatch.delenv("WM_UPLOAD_DIR")
    client = TestClient(create_app())
    fid = client.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()[0]["file_id"]
    assert client.get(f"/api/track-audio/{fid}/1").status_code == 200
    mine = [p for p in root.rglob("*.wav")]
    crashed = _left(root, f"wm_uploads_{ended}files")
    before, old = _left(root, "wm_uploads"), time.time() - 73 * 3600        # an earlier version's, long unused
    for p in (before / "track_0.wav", before):
        os.utime(p, (old, old))
    code = ("import sys, time; from pathlib import Path; from app import modelstore; "
            "modelstore.SETTINGS_FILE = Path(sys.argv[1]); import app.main; "
            "import threading; [t.join() for t in threading.enumerate() if t.name == 'clear-left-over']")
    subprocess.run([sys.executable, "-c", code, str(modelstore.SETTINGS_FILE)], check=True, creationflags=NO_WINDOW,
                   cwd=str(REPO / "backend"), timeout=100)
    assert mine and all(p.is_file() for p in mine)
    assert not crashed.exists() and not before.exists()


def test_the_app_starting_clears_the_working_folder(work, monkeypatch, ended):
    left = _left(work, f"wm_pipe_{ended}abcd1234")
    create_app()
    deadline = time.monotonic() + 10
    while left.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not left.exists()
