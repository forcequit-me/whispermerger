"""The editor's Export into a folder, through the server: the same bytes as the browser download, the
refusals, names already there, and Open folder on a folder this server exported into (the opening is
replaced, so no window opens)."""

import io
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import routes
from app.main import create_app

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402


@pytest.fixture
def api(monkeypatch):
    opened = []
    monkeypatch.setattr(routes.api, "_open_in_explorer", opened.append)
    client = TestClient(create_app())
    client.opened = opened
    return client


def _w(word, start, end):
    return {"word": word, "start": start, "end": end}


def _edited_transcript() -> dict:
    """A transcript as the page sends it after edits: a speaker renamed everywhere, a line's text
    changed (its words no longer match), a line's times changed by hand (its safe cut times and marks
    gone), an added line with no words, a long line that splits into several subtitles, and text
    beyond ASCII. Lines of a speaker switched off in Include are already left out, as the page does."""
    return {"version": "1.0",
            "sources": [{"filename": "Show.mkv", "duration": 60.0,
                         "tracks": [{"track_index": 0, "speaker": "Ana"}, {"track_index": 1, "speaker": "Bruno"}]}],
            "segments": [
                {"speaker": "Ana", "start": 0.5, "end": 2.0, "text": "Olá, tudo bem?",
                 "words": [_w("Olá,", 0.5, 1.0), _w("tudo", 1.1, 1.5), _w("bem?", 1.6, 2.0)],
                 "flags": ["unsafe_cut_end"], "safe_start": 0.4, "safe_end": 2.0},
                {"speaker": "Presenter", "start": 2.2, "end": 9.8,
                 "text": "This is a much longer line that will not fit on one subtitle and so it splits on word timing",
                 "words": [_w(t, 2.2 + 0.4 * i, 2.5 + 0.4 * i) for i, t in enumerate(
                     "This is a much longer line that will not fit on one subtitle and so it splits on word timing".split())],
                 "flags": ["overlap"], "safe_start": 2.1, "safe_end": 9.95},
                {"speaker": "Ana", "start": 10.0, "end": 12.0, "text": "I changed these words entirely, yes",
                 "words": [_w("I", 10.0, 10.2), _w("said", 10.3, 10.6), _w("something", 10.7, 11.4), _w("else", 11.5, 12.0)],
                 "flags": ["edited"], "safe_start": 9.9, "safe_end": 12.1},
                {"speaker": "Presenter", "start": 13.25, "end": 14.0, "text": "Moved by hand",
                 "words": [_w("Moved", 13.0, 13.4), _w("by", 13.5, 13.7), _w("hand", 13.8, 14.0)],
                 "flags": ["edited"]},
                {"speaker": "Ana", "start": 15.0, "end": 15.3, "text": "(yeah) added line", "words": [], "flags": ["edited"]},
            ]}


OPTION_SETS = [
    {},
    {"apply_limits": False},
    {"chars_per_line": 20, "max_lines": 1, "min_duration": 2.5},
    {"pad_seconds": 0.25},
    {"safe_cut": True},
    {"safe_cut": True, "pad_seconds": 0.1},
    {"show_speakers": False, "txt_timestamps": False},
    {"label_on_change": True, "edited_timing": "whole"},
    {"edited_timing": "even"},
]
FORMATS = ["srt", "txt", "csv", "json"]


def _save(api, folder, formats, filename="Show Transcript (11-29-2026 3-04 PM)", options=None, merged=None, **kw):
    return api.post("/api/export-to-folder", json={
        "merged": merged or _edited_transcript(), "options": options or {}, "filename": filename,
        "folder": str(folder), "formats": formats, **kw})


def _download(api, fmt, filename="Show Transcript (11-29-2026 3-04 PM)", options=None):
    r = api.post(f"/api/export?format={fmt}", json={
        "merged": _edited_transcript(), "options": options or {}, "filename": filename})
    assert r.status_code == 200
    return r.content


@pytest.mark.parametrize("options", OPTION_SETS)
def test_each_format_written_into_a_folder_is_the_download_byte_for_byte(api, tmp_path, options):
    for fmt in FORMATS:
        out = tmp_path / fmt
        out.mkdir()
        r = _save(api, out, [fmt], options=options)
        assert r.status_code == 200, r.text
        [path] = r.json()["files"]
        assert Path(path) == out / f"Show Transcript (11-29-2026 3-04 PM).{fmt}"
        assert Path(path).read_bytes() == _download(api, fmt, options=options)


def test_several_formats_are_separate_files_matching_the_downloaded_zip(api, tmp_path):
    options = {"safe_cut": True, "pad_seconds": 0.2, "chars_per_line": 30}
    r = _save(api, tmp_path, FORMATS, options=options)
    files = r.json()["files"]
    assert [Path(f).suffix for f in files] == [".srt", ".txt", ".csv", ".json"]
    z = zipfile.ZipFile(io.BytesIO(_download(api, ",".join(FORMATS), options=options)))
    for f in files:
        assert Path(f).read_bytes() == z.read(Path(f).name)
    # written as sent: Unicode as UTF-8, and no Windows line ends added
    srt = Path(files[0]).read_bytes()
    assert "Olá".encode("utf-8") in srt and b"\r\n" not in srt


def test_a_name_already_there_gets_2_and_3_as_batch_does(api, tmp_path):
    (tmp_path / "T.json").write_text("mine", "utf-8")
    first = _save(api, tmp_path, ["srt", "json"], filename="T").json()["files"]
    assert [Path(f).name for f in first] == ["T_2.srt", "T_2.json"]
    second = _save(api, tmp_path, ["srt"], filename="T").json()["files"]
    assert [Path(f).name for f in second] == ["T.srt"]          # only the chosen formats count
    third = _save(api, tmp_path, ["srt", "txt"], filename="T").json()["files"]
    assert [Path(f).name for f in third] == ["T_3.srt", "T_3.txt"]
    assert (tmp_path / "T.json").read_text("utf-8") == "mine"
    # The CLI's replace: True writes over, as export always has.
    _save(api, tmp_path, ["json"], filename="T", replace=True)
    assert (tmp_path / "T.json").read_text("utf-8") != "mine"


def test_refusals_say_why_and_write_nothing(api, tmp_path, monkeypatch):
    a_file = tmp_path / "a.txt"
    a_file.write_text("x", "utf-8")
    cases = [
        ("", ["srt"], "T", 400, "no folder given"),
        ("relative\\folder", ["srt"], "T", 400, "must be a full path"),
        (str(tmp_path / "missing"), ["srt"], "T", 404, f"the folder {tmp_path / 'missing'} doesn't exist"),
        (str(a_file), ["srt"], "T", 400, "is a file, not a folder"),
        (str(tmp_path), ["srt"], "a/b", 400, "a filename can't"),
        (str(tmp_path), ["srt"], "what?", 400, "a filename can't"),
        (str(tmp_path), [], "T", 400, "choose at least one format"),
        (str(tmp_path), ["srt", "docx"], "T", 400, "unsupported format docx"),
    ]
    for folder, formats, name, code, why in cases:
        r = _save(api, folder, formats, filename=name)
        assert r.status_code == code and why in r.json()["detail"], (folder, name, r.text)
    assert not (tmp_path / "missing").exists()                  # a missing folder is not made
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.txt"]


@pytest.fixture
def locked(tmp_path):
    """A real folder that refuses new files: denied to this user on Windows, read-only elsewhere."""
    d = tmp_path / "locked"
    d.mkdir()
    if sys.platform == "win32":
        user = subprocess.run(["whoami"], capture_output=True, text=True, check=True).stdout.strip()
        subprocess.run(["icacls", str(d), "/deny", f"{user}:(WD,AD)"], capture_output=True, check=True)
        yield d
        subprocess.run(["icacls", str(d), "/remove:d", user], capture_output=True, check=True)
    else:
        d.chmod(0o555)
        yield d
        d.chmod(0o755)


def test_a_folder_that_cannot_be_written_is_refused_at_once(api, locked):
    started = time.monotonic()
    r = _save(api, locked, ["srt", "json"])
    assert time.monotonic() - started < 5
    assert r.status_code == 403
    assert r.json()["detail"].startswith(f"the folder {locked} can't be written to (")
    assert not list(locked.iterdir())


def test_open_folder_opens_only_a_folder_this_server_exported_into(api, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    ra = _save(api, a, ["srt"]).json()
    assert ra["folder"] == str(a) and len(ra["folder_id"]) == 32
    assert _save(api, a, ["txt"]).json()["folder_id"] == ra["folder_id"]    # one id per folder
    rb = _save(api, b, ["srt"]).json()
    assert rb["folder_id"] != ra["folder_id"]

    r = api.post(f"/api/export-folder/{ra['folder_id']}/open")
    assert r.status_code == 200 and r.json() == {"opened": str(a)}
    assert api.opened == [str(a)]

    # Any other id: one it never gave, or a path in its place. Nothing opens.
    for bad in ("0" * 32, "C:\\Windows", str(tmp_path).replace("\\", "%5C")):
        r = api.post(f"/api/export-folder/{bad}/open")
        assert r.status_code == 404
    assert api.post(f"/api/export-folder/{ra['folder_id']}/open?folder={tmp_path}").json() == {"opened": str(a)}

    # A restarted server knows nothing of the folders the last one wrote into.
    other = TestClient(create_app())
    r = other.post(f"/api/export-folder/{ra['folder_id']}/open")
    assert r.status_code == 404
    assert r.json()["detail"] == "this server hasn't exported into that folder since it started"

    # A folder deleted since: the plain reason, nothing opens.
    for f in b.iterdir():
        f.unlink()
    b.rmdir()
    r = api.post(f"/api/export-folder/{rb['folder_id']}/open")
    assert r.status_code == 404 and r.json()["detail"] == f"the folder {b} no longer exists"
    assert api.opened == [str(a), str(a)]


def test_a_downloaded_export_gives_no_folder_to_open(api):
    """The browser download stays as it was: the files come back, the server writes and remembers nothing."""
    r = api.post("/api/export?format=srt", json={"merged": _edited_transcript(), "filename": "T"})
    assert r.status_code == 200 and r.headers["content-disposition"] == 'attachment; filename="T.srt"'
    assert api.app.state.export_folders == {}


def test_where_export_starts(api, two_stream_file):
    """The page's start folder: a file added by path carries its folder."""
    [item] = api.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()
    assert item["folder"] == str(two_stream_file.parent)


def test_the_cli_export_goes_through_the_same_route(api, tmp_path, monkeypatch):
    calls = []

    def request(method, path, body=None, timeout=120, raw=False):
        calls.append(path)
        r = api.request(method, path, json=body)
        if r.status_code >= 400:
            raise actions.ActionError(f"{r.status_code}: {r.json().get('detail')}")
        return r.content if raw else r.json()

    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    src = tmp_path / "t.json"
    src.write_text(__import__("json").dumps(_edited_transcript()), "utf-8")
    out = tmp_path / "new" / "deeper"                           # the CLI still makes its folder
    files = actions.export(str(src), out=str(out), formats=["srt", "csv"], filename="cut", safe_cut=True)["files"]
    assert calls == ["/api/export-to-folder"]
    assert files == [str(out / "cut.srt"), str(out / "cut.csv")]
    assert Path(files[0]).read_bytes() == _download(api, "srt", options={"safe_cut": True})
    again = actions.export(str(src), out=str(out), formats=["srt"], filename="cut")["files"]
    assert again == [str(out / "cut.srt")]                      # and still writes over its own name


def test_export_never_writes_over_the_file_it_reads_whatever_the_spaces(api, tmp_path, monkeypatch):
    """The server writes a name without the spaces around it."""
    def request(method, path, body=None, timeout=120, raw=False):
        r = api.request(method, path, json=body)
        assert r.status_code == 200, r.text
        return r.json()

    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    src = tmp_path / "talk.srt"
    src.write_text("1\n00:00:00,000 --> 00:00:01,000\nAna: hello there\n", "utf-8")
    was = src.read_bytes()
    for name in ("talk ", " talk", "TALK  ", "talk\u3000", "talk"):
        for out in (None, str(tmp_path), f"{tmp_path} ", f"{tmp_path}.", f"{tmp_path} ."):
            with pytest.raises(actions.ActionError, match="that would write over talk.srt, the transcript being read"):
                actions.export(str(src), out=out, filename=name)
    assert src.read_bytes() == was and list(tmp_path.iterdir()) == [src]
    assert actions.export(str(src), filename="talk ", formats=["txt"])["files"] == [str(tmp_path / "talk.txt")]
    assert actions.export(str(src), filename="talk.")["files"] == [str(tmp_path / "talk..srt")]      # another file
    spaced = tmp_path / "part .srt"                             # its default name is written without the space
    spaced.write_bytes(was)
    assert actions.export(str(spaced))["files"] == [str(tmp_path / "part.srt")]
    assert src.read_bytes() == spaced.read_bytes() == was


def test_a_batch_transcript_opens_with_its_output_folder(api, tmp_path):
    from app.batch import ProjectStatus, Status
    from app.models import MergedOutput
    b = api.app.state.batches.create([])
    b.projects.append(ProjectStatus(name="P", status=Status.DONE, output_dir=str(tmp_path),
                                    result=MergedOutput(**_edited_transcript())))
    r = api.get(f"/api/batch/{b.id}/project/0/result").json()
    assert r["output_dir"] == str(tmp_path)
