"""Open folder on a finished Batch project, with the opening itself replaced so no window opens,
and the one way the app writes a duration."""

import time

import pytest
from fastapi.testclient import TestClient

from app import routes
from app.batch import FileStatus, ProjectStatus, Status
from app.jobs import fmt_duration
from app.main import create_app


@pytest.fixture
def api(monkeypatch):
    opened = []
    monkeypatch.setattr(routes.api, "_open_in_explorer", opened.append)
    client = TestClient(create_app())
    client.opened = opened
    return client


def _batch(api, *projects):
    b = api.app.state.batches.create([])
    b.projects.extend(projects)
    return b.id


def _open(api, batch_id, pidx):
    return api.post(f"/api/batch/{batch_id}/project/{pidx}/open-folder")


def test_opens_a_finished_projects_folder(api, tmp_path):
    bid = _batch(api, ProjectStatus(name="P", status=Status.DONE, output_dir=str(tmp_path)))
    r = _open(api, bid, 0)
    assert r.status_code == 200 and r.json() == {"opened": str(tmp_path)}
    assert api.opened == [str(tmp_path)]


def test_a_partly_done_per_file_project_opens_where_its_files_went(api, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    files = [FileStatus(name="x", status=Status.ERROR), FileStatus(name="y", status=Status.DONE, output_dir=str(b))]
    # The project's own folder (first source's, in "source" mode) got nothing: its file failed.
    bid = _batch(api, ProjectStatus(name="P", status=Status.DONE, output_dir=str(a), files=files))
    assert _open(api, bid, 0).json() == {"opened": str(b)}
    # A canceled batch keeps the files it finished: their folder still opens.
    files2 = [FileStatus(name="x", status=Status.DONE, output_dir=str(a)), FileStatus(name="y", status=Status.CANCELED)]
    bid2 = _batch(api, ProjectStatus(name="Q", status=Status.CANCELED, files=files2))
    assert _open(api, bid2, 0).json() == {"opened": str(a)}
    assert api.opened == [str(b), str(a)]


@pytest.mark.parametrize("project", [
    ProjectStatus(name="running", status=Status.RUNNING, output_dir="C:/somewhere"),
    ProjectStatus(name="failed", status=Status.ERROR, output_dir="C:/somewhere"),
    ProjectStatus(name="canceled", status=Status.CANCELED, output_dir="C:/somewhere"),
    # every file canceled: the project's folder is on record, but nothing was written there
    ProjectStatus(name="all canceled", status=Status.CANCELED, output_dir="C:/somewhere",
                  files=[FileStatus(name="x", status=Status.CANCELED)]),
])
def test_refuses_a_project_that_wrote_nothing(api, project):
    r = _open(api, _batch(api, project), 0)
    assert r.status_code == 409 and "hasn't written any transcripts" in r.json()["detail"]
    assert api.opened == []


def test_refuses_an_unknown_batch_or_project(api, tmp_path):
    bid = _batch(api, ProjectStatus(name="P", status=Status.DONE, output_dir=str(tmp_path)))
    assert _open(api, "nope", 0).status_code == 404
    assert _open(api, bid, 1).status_code == 404
    assert _open(api, bid, -1).status_code == 404
    assert api.opened == []


def test_takes_no_path_from_the_request(api, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    bid = _batch(api, ProjectStatus(name="P", status=Status.DONE, output_dir=str(tmp_path)))
    r = api.post(f"/api/batch/{bid}/project/0/open-folder?path={other}", json={"path": str(other)})
    assert r.json() == {"opened": str(tmp_path)} and api.opened == [str(tmp_path)]


def test_a_folder_that_no_longer_exists(api, tmp_path):
    gone = tmp_path / "gone"
    bid = _batch(api, ProjectStatus(name="P", status=Status.DONE, output_dir=str(gone)))
    r = _open(api, bid, 0)
    assert r.status_code == 404 and r.json()["detail"] == f"the folder {gone} no longer exists"
    assert api.opened == []


def test_opens_the_folder_a_real_batch_wrote_to(api, two_stream_file, tmp_path, monkeypatch):
    monkeypatch.setattr(routes.api, "transcribe_track", lambda _w, **_k: {"segments": [
        {"start": 0.0, "end": 1.0, "text": "hello", "words": [{"word": "hello", "start": 0.0, "end": 1.0}]}]})
    file_id = api.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()[0]["file_id"]
    bid = api.post("/api/batch", json={"output_mode": "folder", "output_folder": str(tmp_path),
                                       "projects": [{"name": "Show", "sources": [{"file_id": file_id, "sequence": 0,
                                           "tracks": [{"track_index": 0, "speaker": "A", "selected": True}]}]}]}).json()["batch_id"]
    deadline = time.time() + 10
    while api.get(f"/api/batch/{bid}").json()["status"] != "done" and time.time() < deadline:
        time.sleep(0.02)
    assert _open(api, bid, 0).json() == {"opened": str(tmp_path / "Show")}
    assert list((tmp_path / "Show").glob("*.srt"))


@pytest.mark.parametrize("seconds, text", [
    (0, "0s"), (0.4, "0s"), (42.4, "42s"), (59.6, "1m 00s"), (492, "8m 12s"),
    (3599, "59m 59s"), (3600, "1h 00m 00s"), (3912, "1h 05m 12s"), (36000, "10h 00m 00s")])
def test_fmt_duration(seconds, text):
    assert fmt_duration(seconds) == text
