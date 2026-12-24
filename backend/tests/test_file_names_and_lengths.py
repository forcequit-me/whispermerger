"""Recordings are added whatever letters their names, folders and tags have, a folder says which of its
files it couldn't read, and a file that stores no length gets a measured one, so that joined files don't
land on top of each other."""

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import probe as probe_mod, routes
from app.main import create_app
from app.probe import probe
from tests.test_actions import actions, api, cli  # noqa: F401  (api: the fixture)

NAMES = ["Ágora Ítaca.wav", "Интервью.wav", "録音 東京.wav", "Emoji 🎙️.wav"]
SINE = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration={}"]


def _wav(path: Path, *args, seconds=1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", *[a.format(seconds) for a in SINE], *args, str(path)], check=True, capture_output=True)
    return path


@pytest.mark.parametrize("name", NAMES)
def test_a_file_with_any_letters_in_its_name_folder_and_tags_is_added(tmp_path, name):
    f = _wav(tmp_path / Path(name).stem / name, "-metadata", f"title={Path(name).stem} Á Í 東")
    [item] = TestClient(create_app()).post("/api/add-path", json={"paths": [str(f)]}).json()
    assert item["source"]["filename"] == name and len(item["source"]["tracks"]) == 1
    assert item["source"]["duration"] == pytest.approx(1.0, abs=0.05) and not item["unreadable"]


def test_a_folder_adds_them_all(tmp_path):
    for name in NAMES:
        _wav(tmp_path / "Áudio 東京" / name)
    items = TestClient(create_app()).post("/api/add-folder", json={"path": str(tmp_path)}).json()
    assert sorted(Path(i["source"]["filename"]).name for i in items) == sorted(NAMES)


@pytest.fixture
def picked(tmp_path, monkeypatch):
    """The native pickers' own code, run for real, with a stand-in for the window: it "chooses" `picked`."""
    fake = tmp_path / "standin" / "tkinter"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("class Tk:\n    withdraw = destroy = lambda s: None\n    attributes = lambda s, *a: None\n", "utf-8")
    choice = tmp_path / "choice.json"
    (fake / "filedialog.py").write_text(
        f"import json\n_c = json.load(open({str(choice)!r}, encoding='utf-8'))\n"
        "askopenfilenames = lambda **k: tuple(_c)\naskdirectory = lambda **k: _c[0]\n", "utf-8")
    monkeypatch.setenv("PYTHONPATH", str(fake.parent))
    monkeypatch.delenv("PYTHONUTF8", raising=False)
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    return lambda *paths: choice.write_text(json.dumps([str(p) for p in paths]), "utf-8")


def test_the_file_picker_hands_on_every_chosen_name(tmp_path, picked):
    files = [_wav(tmp_path / n) for n in [*NAMES, "plain.wav"]]
    picked(*files)
    assert routes.api._native_pick() == [str(f) for f in files]
    items = TestClient(create_app()).post("/api/browse").json()
    assert [i["source"]["filename"] for i in items] == [f.name for f in files] and all(i["source"]["tracks"] for i in items)


def test_the_folder_picker_hands_on_the_chosen_folder(tmp_path, picked):
    folder = tmp_path / "Áudio Интервью 東京"
    folder.mkdir()
    picked(folder)
    assert TestClient(create_app()).post("/api/browse-folder").json() == {"path": str(folder)}


@pytest.fixture
def mixed(tmp_path):
    """A folder with a recording, one ffprobe can't read, a silent video and a text file."""
    d = tmp_path / "rec"
    good = _wav(d / "good.wav")
    (d / "sub").mkdir()
    (d / "sub" / "cut.mp4").write_bytes(b"\0" * 5000)
    (d / "notes.txt").write_text("not media")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=30:duration=1",
                    "-c:v", "mpeg4", str(d / "silent.mp4")], check=True, capture_output=True)
    return d, good


def test_a_folder_names_the_files_it_couldnt_read(mixed, monkeypatch):
    folder, _ = mixed
    client, logged = TestClient(create_app()), []
    monkeypatch.setattr(routes.api.serverlog, "log", lambda source, message, *a, **k: logged.append((source, message)))
    ask = lambda **body: [(Path(i["source"]["filename"]).name, len(i["source"]["tracks"]), i["unreadable"])
                          for i in client.post("/api/add-folder", json={"path": str(folder), **body}).json()]
    assert ask() == [("good.wav", 1, False)]                                      # the page's answer, as it was
    assert ask(unreadable=True) == [("good.wav", 1, False), ("cut.mp4", 0, True)]
    assert [m for s, m in logged if s == "add folder"] == [f"{folder}: couldn't read 1 file(s): {Path('sub') / 'cut.mp4'}"] * 2
    monkeypatch.setattr(routes.api, "_native_pick_dir", lambda: str(folder))      # and through the picker
    assert len(client.post("/api/add-folder").json()) == 1
    assert len(client.post("/api/add-folder", json={"unreadable": True}).json()) == 2


def test_the_cli_and_mcp_say_which_files_of_a_folder_were_left_out(api, mixed, tmp_path):
    folder, good = mixed
    cut = str(Path("sub") / "cut.mp4")
    good_entry, bad = actions.add_files([str(folder)])
    assert good_entry["filename"] == "good.wav" and "warning" not in good_entry
    assert (bad["filename"], bad["tracks"], bad["warning"]) == (cut, [], f"no audio could be read from {cut}")
    r = actions.transcribe([str(folder)], wait=True)                              # the rest still runs
    assert r["status"] == "done" and r["unreadable"] == [cut]
    b = actions.run_batch([str(folder)], out=str(tmp_path / "out"), wait=True)
    assert (b["status"], b["done"], b["files"], b["unreadable"]) == ("done", 1, 1, [cut])
    assert "unreadable" not in actions.run_batch([str(good)], out=str(tmp_path / "out"))
    good.unlink()
    with pytest.raises(actions.ActionError, match="^no audio could be read from "):
        actions.transcribe([str(folder)])


def _piped(path: Path, fmt: str, *args) -> Path:
    """Written to a pipe, so the file can't be gone back to and its length filled in."""
    path.write_bytes(subprocess.run(["ffmpeg", "-v", "error", *args, "-f", fmt, "-"], check=True, capture_output=True).stdout)
    return path


def _stored_length(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", str(path)], capture_output=True).stdout
    return json.loads(out)["format"].get("duration")


def test_a_file_that_stores_no_length_gets_a_measured_one(tmp_path):
    sine, video = [a.format(6) for a in SINE], ["-f", "lavfi", "-i", "testsrc=size=160x90:rate=30:duration=9", "-c:v", "mpeg4"]
    files = {_piped(tmp_path / "a.webm", "webm", *sine, "-c:a", "libopus"): 6,
             _piped(tmp_path / "a.mkv", "matroska", *sine, "-c:a", "aac"): 6,
             _piped(tmp_path / "a.flac", "flac", *sine): 6,
             _piped(tmp_path / "v.mkv", "matroska", *video[:4], *sine, *video[4:], "-c:a", "aac"): 9,     # the picture runs on
             _piped(tmp_path / "from 100.mkv", "matroska", *sine, "-c:a", "aac", "-output_ts_offset", "100"): 6}
    for f, seconds in files.items():
        assert _stored_length(f) is None, f.name                        # what the test is about
        assert probe(f).duration == pytest.approx(seconds, abs=0.11), f.name
    whole = _piped(tmp_path / "w.mkv", "matroska", *[a.format(60) for a in SINE], "-c:a", "aac")
    whole.write_bytes(whole.read_bytes()[:whole.stat().st_size // 2])   # its recording was cut off
    assert probe(whole).duration == pytest.approx(30, abs=1)


def test_a_file_that_stores_its_length_isnt_read_through(tmp_path, two_stream_file, monkeypatch):
    monkeypatch.setattr(probe_mod, "_measure_duration", lambda p: pytest.fail("read the whole file"))
    assert probe(two_stream_file).duration == pytest.approx(2.0, abs=0.2)


def test_joined_files_without_a_length_follow_each_other(api, tmp_path):
    a = _piped(tmp_path / "a.webm", "webm", *[x.format(6) for x in SINE], "-c:a", "libopus")
    b = _piped(tmp_path / "b.webm", "webm", *[x.format(4) for x in SINE], "-c:a", "libopus")
    job = actions.transcribe([str(a), str(b)], wait=True)["job_id"]
    starts = [round(line["start"], 1) for line in actions.get_transcript(job)["lines"]]
    assert starts == [0.0, 6.0]
