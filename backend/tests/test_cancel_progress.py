"""A canceled run's bar stands at what was really reached, next to a message that says the same: what ended
between the cancel and the moment it took effect counts. Real ffmpeg files, a stub transcribe (no GPU)."""

import time

import pytest
from fastapi.testclient import TestClient

from app import routes
from app.batch import BatchRegistry, ProjectInput, run_batch
from app.main import create_app
from app.models import InputSource, Track
from app.pipeline import PreparedSource
from app.transcribe import _chunk


@pytest.fixture
def client():
    return TestClient(create_app())


def _canceled_in_call(client, monkeypatch, path, body, at, before=lambda: None):
    """Start the run and cancel it while its transcription number `at` (from 1) runs; its last /progress."""
    calls, job = [], {}

    def stub(_wav, **_kw):
        calls.append(1)
        before()
        while "id" not in job:
            time.sleep(0.005)
        if len(calls) == at:
            assert client.post(f"/api/cancel/{job['id']}").status_code == 200
        return {"segments": []}

    monkeypatch.setattr(routes.api, "transcribe_track", stub)
    job["id"] = client.post(path, json=body).json()["job_id"]
    deadline = time.time() + 20
    while (p := client.get(f"/api/progress/{job['id']}").json())["status"] in ("pending", "running") \
            and time.time() < deadline:
        time.sleep(0.01)
    assert p["status"] == "canceled" and len(calls) == at
    return p


def _file(client, path):
    return client.post("/api/add-path", json={"paths": [str(path)]}).json()[0]["file_id"]


def test_label_track_stands_at_the_speakers_it_transcribed(client, two_stream_file, monkeypatch):
    p = _canceled_in_call(client, monkeypatch, "/api/diarize", {
        "file_id": _file(client, two_stream_file),
        "speakers": {"Host": [[0.0, 0.6]], "Guest": [[0.6, 1.2]], "Caller": [[1.2, 1.6]]}}, at=2)
    assert p["message"] == "canceled · 2 of 3 speakers transcribed, kept for a retry"
    assert p["progress"] == pytest.approx(0.75) and p["step_end"] >= p["progress"]      # was 0.375


def test_transcribe_and_merge_stands_at_the_tracks_it_transcribed(client, two_stream_file, monkeypatch):
    """Canceled during a track's word timing, which ends before the cancel takes effect."""
    p = _canceled_in_call(client, monkeypatch, "/api/transcribe", {"sources": [{
        "file_id": _file(client, two_stream_file), "sequence": 0,
        "tracks": [{"track_index": 0, "speaker": "Host"}, {"track_index": 1, "speaker": "Guest"}]}]},
        at=1, before=lambda: _chunk.fn(1.0, aligning=True))
    assert p["message"] == "canceled · 1 of 2 tracks transcribed, kept for a retry"
    assert p["progress"] == pytest.approx(0.5)                                          # was 0.45


@pytest.mark.parametrize("sequence, at, reached", [((0, 1), 1, 0.9), ((1, 0), 1, 0.1), ((0, 1), 2, 1.0)])
def test_a_joined_batch_project_counts_its_tracks_by_length(two_stream_file, tmp_path, sequence, at, reached):
    """90 minutes and 10: canceled after the first one, the bar said 50%."""
    prepared = [PreparedSource(str(two_stream_file), InputSource(
        filename=f"{n}.mkv", duration=d, sequence=s, tracks=[Track(track_index=0, speaker="Host")]))
        for n, d, s in (("long", 5400.0, sequence[0]), ("short", 600.0, sequence[1]))]
    if at == 1:                                        # a file with no track ticked has no part of the bar
        prepared.append(PreparedSource(str(two_stream_file), InputSource(filename="unticked.mkv", duration=600.0, sequence=2,
                                                                         tracks=[Track(track_index=0, speaker="Guest", selected=False)])))
    reg, calls, project = BatchRegistry(), [], ProjectInput("P", prepared, formats=["txt"])
    batch = reg.create([project])

    def stub(_wav):
        calls.append(1)
        if len(calls) == at:
            reg.cancel(batch.id)
        return {"segments": []}

    run_batch(batch, [project], stub, output_mode="folder", output_folder=str(tmp_path))
    ps = batch.projects[0]
    assert ps.message == f"canceled · {at} of 2 tracks transcribed, kept for a retry"
    assert (ps.progress, batch.progress) == (pytest.approx(reached), pytest.approx(reached))
    BatchRegistry._reset_ps(ps)                        # run again: it starts from nothing
    assert (ps.progress, ps.transcribed_share) == (0.0, 0.0)
