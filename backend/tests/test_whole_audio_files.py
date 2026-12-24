"""Label Track, the samples and the clips never use audio that is still being extracted: a file gets its
name once it is finished, a second request waits for the first, a failed extraction leaves nothing
behind, and a release ends one that is running."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from app import extract, routes
from app.main import create_app

KINDS = {"track": ("extract_track", "/api/track-audio/{}/0"), "sample": ("extract_sample", "/api/audition/{}/0"),
         "clip": ("extract_clip", "/api/clip/{}?start=0&dur=2")}


@pytest.fixture
def client():
    return TestClient(create_app(), raise_server_exceptions=False)


def _add(client, path):
    return client.post("/api/add-path", json={"paths": [str(path)]}).json()[0]["file_id"]


class Slow:
    """Stands in for one of extract's functions: it writes the first second of a 4 s file, holds until
    `go`, then writes it whole (or fails, or ends as an extraction told to stop does)."""

    def __init__(self, monkeypatch, fn, fail=False):
        self.half, self.go, self.calls, self.fail = threading.Event(), threading.Event(), 0, fail
        monkeypatch.setattr(routes.api, fn, self)

    def __call__(self, src, *args, **kw):
        self.calls += 1
        dest = next(a for a in args if hasattr(a, "name"))                  # extract_clip has it before the times
        stop = next((a for a in args if callable(a)), kw.get("stop"))
        sf.write(str(dest), np.zeros(16000, "float32"), 16000, format="WAV")
        self.half.set()
        deadline = time.monotonic() + 10
        while not self.go.wait(0.01) and time.monotonic() < deadline:
            if stop and stop():
                dest.unlink()
                raise extract.ExtractionStopped()
        if self.fail:
            raise RuntimeError("couldn't read any audio from it")
        sf.write(str(dest), np.zeros(64000, "float32"), 16000, format="WAV")
        return dest


def _seconds(r):
    assert r.status_code == 200, r.text
    return (len(r.content) - 44) / 32000


def _left(client):
    return [p.name for p in client.app.state.upload_dir.rglob("*") if p.is_file()]


@pytest.mark.parametrize("kind", KINDS)
def test_a_second_request_waits_for_the_whole_file(client, two_stream_file, monkeypatch, kind):
    fn, url = KINDS[kind]
    fid, slow = _add(client, two_stream_file), Slow(monkeypatch, fn)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(client.get, url.format(fid))
        assert slow.half.wait(5)
        second = pool.submit(client.get, url.format(fid))
        time.sleep(0.3)
        early = second.done()
        slow.go.set()
        assert (_seconds(first.result()), _seconds(second.result())) == (4.0, 4.0) and not early
    assert slow.calls == 1


def test_a_recording_joined_while_it_is_being_read_is_joined_whole(client, two_stream_file, monkeypatch):
    fid, slow = _add(client, two_stream_file), Slow(monkeypatch, "extract_track")
    body = {"files": [{"file_id": fid, "track_index": 0}]}
    with ThreadPoolExecutor(3) as pool:
        first = pool.submit(client.get, f"/api/track-audio/{fid}/0")
        assert slow.half.wait(5)
        joins = [pool.submit(client.post, "/api/combine", json=body) for _ in range(2)]
        time.sleep(0.3)
        slow.go.set()
        first.result()
        joins = [j.result().json() for j in joins]
    assert [j["duration"] for j in joins] == [4.0, 4.0]
    for j in joins:                                      # each answer has audio of its own, whole
        assert _seconds(client.get(f"/api/track-audio/{j['file_id']}/0")) == 4.0


@pytest.mark.parametrize("kind", KINDS)
def test_a_failed_extraction_leaves_nothing_and_the_next_request_makes_it(client, two_stream_file, monkeypatch, kind):
    fn, url = KINDS[kind]
    real = getattr(routes.api, fn)
    fid, slow = _add(client, two_stream_file), Slow(monkeypatch, fn, fail=True)
    slow.go.set()
    assert client.get(url.format(fid)).status_code == 500 and _left(client) == []
    monkeypatch.setattr(routes.api, fn, real)
    assert _seconds(client.get(url.format(fid))) == pytest.approx(2.0, abs=0.1)


def test_a_failed_join_leaves_nothing(client, two_stream_file, monkeypatch):
    fid = _add(client, two_stream_file)

    def fail(wavs, dest):
        dest.write_bytes(b"half")
        raise OSError("disk full")
    monkeypatch.setattr(routes.api, "concat_wavs", fail)
    assert client.post("/api/combine", json={"files": [{"file_id": fid}]}).status_code == 500
    assert _left(client) == [f"{fid}_t0.wav"]


def test_a_release_ends_an_extraction_and_nothing_of_it_stays(client, two_stream_file, monkeypatch):
    real = routes.api.extract_track
    fid, slow = _add(client, two_stream_file), Slow(monkeypatch, "extract_track")
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(client.get, f"/api/track-audio/{fid}/0")
        assert slow.half.wait(5)
        began = time.monotonic()
        assert client.post(f"/api/release/{fid}").status_code == 200
        assert first.result().status_code == 409 and time.monotonic() - began < 5
    assert _left(client) == []
    monkeypatch.setattr(routes.api, "extract_track", real)              # asked for again: made again
    assert _seconds(client.get(f"/api/track-audio/{fid}/0")) == pytest.approx(2.0, abs=0.1)
    client.post(f"/api/release/{fid}")
    assert _left(client) == []


def test_a_release_just_as_the_extraction_ends_leaves_nothing(client, two_stream_file, monkeypatch):
    real, fid = routes.api.extract_track, _add(client, two_stream_file)

    def released_at_the_end(*a, **k):
        real(*a, **k)
        client.post(f"/api/release/{fid}")
    monkeypatch.setattr(routes.api, "extract_track", released_at_the_end)
    assert client.get(f"/api/track-audio/{fid}/0").status_code == 409
    assert _left(client) == []
