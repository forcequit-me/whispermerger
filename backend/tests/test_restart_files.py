"""A server restart forgets the files registered with it (they are kept in memory only). An id from
before is then refused with a plain sentence and the id in a header, and the page registers the
file again by the path the server gave it."""

import os
import time

import pytest
from fastapi.testclient import TestClient

from app import routes
from app.main import create_app
from app.routes.api import UNKNOWN_FILE_HEADER


def _stub_transcribe(_wav, **_kw):
    return {"segments": [{"start": 0.0, "end": 1.0, "text": "hello",
                          "words": [{"word": "hello", "start": 0.0, "end": 1.0}]}]}


def _add(client, path):
    r = client.post("/api/add-path", json={"paths": [str(path)]})
    assert r.status_code == 200
    return r.json()[0]


def _source(file_id):
    return {"file_id": file_id, "sequence": 0, "tracks": [
        {"track_index": 0, "speaker": "Speaker 1", "selected": True},
        {"track_index": 1, "speaker": "Speaker 2", "selected": True}]}


def test_a_registered_file_says_its_full_path(two_stream_file, tmp_path):
    client = TestClient(create_app())
    assert _add(client, two_stream_file)["path"] == os.path.abspath(two_stream_file)
    nested = tmp_path / "sub"
    nested.mkdir()
    (nested / "x.mkv").write_bytes(two_stream_file.read_bytes())
    item = client.post("/api/add-folder", json={"path": str(tmp_path)}).json()[0]
    assert item["source"]["filename"] == os.path.join("sub", "x.mkv")   # the name stays relative
    assert item["path"] == str(nested / "x.mkv") and item["folder"] == str(nested)


# Every request that takes a file id, as the page sends it.
def _requests(fid):
    return [
        ("get", f"/api/audition/{fid}/0", None),
        ("get", f"/api/clip/{fid}?start=0&dur=1", None),
        ("get", f"/api/peaks/{fid}?buckets=10", None),
        ("get", f"/api/peaks/{fid}?buckets=10&track=1", None),
        ("get", f"/api/track-audio/{fid}/0", None),
        ("post", f"/api/vad/{fid}/0", None),
        ("post", "/api/diarize", {"file_id": fid, "speakers": {"A": [[0, 1]]}}),
        ("post", "/api/combine", {"files": [{"file_id": fid}, {"file_id": fid, "track_index": 1}]}),
        ("post", "/api/transcribe", {"sources": [_source(fid)]}),
        ("post", "/api/batch", {"output_mode": "source", "projects": [{"name": "P", "sources": [_source(fid)]}]}),
    ]


def test_after_a_restart_an_old_file_id_is_refused_in_plain_words(two_stream_file, monkeypatch):
    monkeypatch.setattr(routes.api, "transcribe_track", _stub_transcribe)
    old = _add(TestClient(create_app()), two_stream_file)["file_id"]
    client = TestClient(create_app())                      # the server started again
    for method, url, body in _requests(old):
        r = getattr(client, method)(url, **({"json": body} if body else {}))
        assert r.status_code == 404, url
        assert r.headers[UNKNOWN_FILE_HEADER] == old, url
        detail = r.json()["detail"]
        assert "restarted" in detail and "file_id" not in detail and old not in detail, url


def test_the_file_registered_again_by_its_path_works(two_stream_file, monkeypatch):
    monkeypatch.setattr(routes.api, "transcribe_track", _stub_transcribe)
    item = _add(TestClient(create_app()), two_stream_file)
    client = TestClient(create_app())
    again = _add(client, item["path"])
    assert again["file_id"] != item["file_id"] and again["source"] == item["source"]
    started = []
    for method, url, body in _requests(again["file_id"]):
        r = getattr(client, method)(url, **({"json": body} if body else {}))
        assert r.status_code == 200, (url, r.text)
        assert UNKNOWN_FILE_HEADER not in r.headers
        if url in ("/api/diarize", "/api/transcribe"):
            started.append(f"/api/progress/{r.json()['job_id']}")
        if url == "/api/batch":
            started.append(f"/api/batch/{r.json()['batch_id']}")
    # The runs end here, with the stand-in transcription: one still going after the test would go
    # on with the real one, on the GPU.
    deadline = time.time() + 30
    for url in started:
        while client.get(url).json()["status"] not in ("done", "error", "canceled"):
            assert time.time() < deadline, url
            time.sleep(0.05)
    assert len(started) == 3


def test_a_file_that_is_gone_is_refused_by_name(two_stream_file, tmp_path):
    copy = tmp_path / "gone.mkv"
    copy.write_bytes(two_stream_file.read_bytes())
    item = _add(TestClient(create_app()), copy)
    copy.unlink()
    r = TestClient(create_app()).post("/api/add-path", json={"paths": [item["path"]]})
    assert r.status_code == 404 and "gone.mkv" in r.json()["detail"]


@pytest.mark.parametrize("url", ["/api/progress/nope", "/api/batch/nope"])
def test_a_lost_run_is_still_a_404(url):
    # The page words these itself; the CLI and its users read this text, so it stays as it was.
    r = TestClient(create_app()).get(url)
    assert r.status_code == 404 and r.json()["detail"] in ("unknown job", "unknown batch")
