"""A file with no audio in it (here a text file named .mp4): refused where the page adds it, with one
plain sentence; answered by add_files with no tracks and that sentence beside it; refused by transcribe
and run_batch. A file that turns out unreadable during a run says so in plain words, the ffmpeg
command line going to the server log only."""

import asyncio
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import routes
from app.batch import BatchRegistry, ProjectInput, Status, run_batch
from app.main import create_app
from app.models import InputSource, Track
from app.pipeline import PreparedSource

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402
from tests.test_actions import api  # noqa: E402,F401  (the fixture)

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"


@pytest.fixture
def fake(tmp_path) -> Path:
    p = tmp_path / "fake.mp4"
    p.write_text("hello, this is not a recording\n", "utf-8")
    return p


def test_add_path_answers_a_file_without_audio_with_no_tracks(fake, two_stream_file):
    client = TestClient(create_app())
    r = client.post("/api/add-path", json={"paths": [str(fake)]})
    assert r.status_code == 200 and r.json()[0]["source"]["tracks"] == []
    good = client.post("/api/add-path", json={"paths": [str(two_stream_file)]})
    assert good.status_code == 200 and len(good.json()[0]["source"]["tracks"]) == 2


def test_browse_hands_back_a_file_without_audio_for_the_page_to_refuse(fake, two_stream_file, monkeypatch):
    client = TestClient(create_app())
    junk = fake.with_name("junk.mkv")
    junk.write_bytes(b"not media")
    real_probe = routes.api.probe

    def probe(p):                                # ffprobe exits non-zero on this one
        if Path(p) == junk:
            raise subprocess.CalledProcessError(1, "ffprobe")
        return real_probe(p)

    monkeypatch.setattr(routes.api, "probe", probe)
    monkeypatch.setattr(routes.api, "_native_pick", lambda: [str(fake), str(junk), str(two_stream_file)])
    items = client.post("/api/browse").json()
    assert [(i["source"]["filename"], len(i["source"]["tracks"])) for i in items] == \
        [("fake.mp4", 0), ("junk.mkv", 0), ("two_stream.mkv", 2)]
    assert list(client.app.state.uploads) == [items[2]["file_id"]]   # only the recording is kept


def test_add_files_answers_a_file_without_audio(api, fake, capsys):
    """Another program drives the CLI and depends on this: add-files on a file with no audio (a
    silent video is a normal input for it) exits 0 with an entry whose tracks is [], which it records
    as "(no audio)"; any non-zero exit it takes as a failure of the whole item. Keep it so."""
    import mcp_server
    [entry] = actions.add_files([str(fake)])                    # no error raised
    assert entry["tracks"] == [] and entry["warning"] == "no audio could be read from fake.mp4"
    assert set(entry) == {"file_id", "filename", "duration", "tracks", "warning"}
    assert cli.main(["--json", "add-files", str(fake)]) == 0
    [entry] = json.loads(capsys.readouterr().out)
    assert entry["tracks"] == [] and entry["warning"] == "no audio could be read from fake.mp4"
    assert "no audio could be read from fake.mp4" in str(asyncio.run(mcp_server.server.call_tool("add_files", {"paths": [str(fake)]})))


def test_a_recording_in_add_files_has_no_warning(api, two_stream_file):
    [entry] = actions.add_files([str(two_stream_file)])
    assert set(entry) == {"file_id", "filename", "duration", "tracks"} and len(entry["tracks"]) == 2


def test_transcribe_and_run_batch_refuse_a_file_without_audio(api, fake, two_stream_file, tmp_path, capsys):
    from mcp.server.mcpserver.exceptions import ToolError
    import mcp_server
    for act in (lambda: actions.transcribe([str(fake)]),
                lambda: actions.run_batch([str(two_stream_file), str(fake)], out=str(tmp_path))):
        with pytest.raises(actions.ActionError, match="^no audio could be read from fake.mp4$"):
            act()
    assert cli.main(["transcribe", str(fake)]) == 1
    assert capsys.readouterr().err.strip() == "error: no audio could be read from fake.mp4"
    with pytest.raises(ToolError, match="no audio could be read from fake.mp4"):
        asyncio.run(mcp_server.server.call_tool("transcribe", {"paths": [str(fake)]}))


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_page_refuses_it_with_the_same_sentence():
    src = APP_JS.read_text("utf-8")
    code = src[src.index("function failText"):src.index("window.failText")] + \
        src[src.index("// Picked files with no audio"):src.index("window.withAudio")]
    item = lambda name, n: {"file_id": name, "source": {"filename": name, "tracks": [{}] * n}}
    script = code + (f"\nconst one = withAudio({json.dumps([item('fake.mp4', 0), item('a.mkv', 2)])});"
                     f"\nconst two = withAudio({json.dumps([item('x.mp4', 0), item('y.mp4', 0)])});"
                     f"\nconst none = withAudio({json.dumps([item('a.mkv', 1)])});"
                     "\nprocess.stdout.write(JSON.stringify([one.items.map((i) => i.file_id), one.refused, two.refused, none.refused]));")
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    kept, one, two, none = json.loads(run.stdout)
    assert kept == ["a.mkv"]
    assert one == "Couldn't add the file: no audio could be read from fake.mp4."
    assert two == "Couldn't add 2 files: no audio could be read from x.mp4, y.mp4."
    assert none == ""


def _unreadable(fake, per_file):
    """A source the batch believes has a track (as one that changed after it was added would)."""
    src = InputSource(filename="fake.mp4", duration=2.0, tracks=[Track(track_index=0, speaker="A")])
    return ProjectInput("P", [PreparedSource(path=str(fake), input=src)], per_file=per_file, formats=["txt"])


def test_a_batch_row_says_it_couldnt_read_the_file(fake, tmp_path, capfd):
    for per_file in (True, False):
        proj = _unreadable(fake, per_file)
        batch = BatchRegistry().create([proj])
        run_batch(batch, [proj], lambda wav: {"segments": []}, output_mode="folder", output_folder=str(tmp_path))
        row = batch.projects[0].files[0] if per_file else batch.projects[0]
        assert (row.status, row.error) == (Status.ERROR, "couldn't read any audio from fake.mp4"), per_file
    log = capfd.readouterr().err
    assert "[ffmpeg] failed on" in log and "-map 0:a:0" in log      # the whole story is in the server log


def test_get_batch_and_get_progress_say_it_too(api, fake, two_stream_file, tmp_path):
    # a file added while it was a recording, and unreadable by the time it runs
    item = api.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()[0]
    api.app.state.uploads[item["file_id"]]["path"] = str(fake)
    tracks = [{"track_index": 0, "speaker": "A", "selected": True}]
    job = api.post("/api/transcribe", json={"sources": [{"file_id": item["file_id"], "tracks": tracks}]}).json()["job_id"]
    deadline = time.time() + 10
    while (p := actions.get_progress(job))["status"] not in ("done", "error") and time.time() < deadline:
        time.sleep(0.05)
    assert (p["status"], p["error"]) == ("error", "couldn't read any audio from fake.mp4")
    bid = api.post("/api/batch", json={"output_mode": "folder", "output_folder": str(tmp_path), "projects": [
        {"name": "P", "per_file": True, "sources": [{"file_id": item["file_id"], "tracks": tracks}]}]}).json()["batch_id"]
    while (b := actions.get_batch(bid))["status"] not in ("done", "canceled") and time.time() < deadline:
        time.sleep(0.05)
    assert [(i["status"], i["error"]) for i in b["items"]] == [("error", "couldn't read any audio from fake.mp4")]
