"""status says whether the GPU is free, and release-gpu hands it back, for another program that wants it.

The server side runs in-process through FastAPI's TestClient (the `api` fixture of test_actions).
Anything with models uses the fake speech model of test_pause_gpu_turn behind the real model cache,
GPU_TURN and unload code, so nothing touches CUDA. Runs in each state are set on the registries'
own records, as the worker threads set them."""

import json
import socket
import threading
import time

import pytest

from app import routes, transcribe
from app.batch import Status
from app.jobs import JobStatus
from tests.test_actions import _held, actions, api, cli  # noqa: F401  (api: fixture)
from tests.test_pause_gpu_turn import DONE_STATES, _settle, _transcribe_job, rig  # noqa: F401  (rig: fixture)



def _until(check, timeout=60.0) -> bool:
    """Wait for `check()` (a first run in a fresh process imports for a while). Not with time.sleep:
    the api fixture turns it off for the actions."""
    pause = threading.Event()
    deadline = time.monotonic() + timeout
    while not check() and time.monotonic() < deadline:
        pause.wait(0.01)
    return check()


BUSY_SENTENCE = "; nothing was released: cancel it or let it finish first"


@pytest.fixture
def memory(monkeypatch):
    """GPU memory the server holds: 5000 MB until the models are freed, then 400 MB."""
    held = {"mb": 5000}
    monkeypatch.setattr(routes.api, "gpu_memory_mb", lambda: held["mb"])
    free = transcribe._free_models

    def freed():
        free()
        held["mb"] = 400
    monkeypatch.setattr(transcribe, "_free_models", freed)
    return held


def _load(rig):
    """A speech model in the cache, as a finished run leaves it."""
    transcribe._load_model("large-v3", "float16", "cuda")
    return rig.pipes[-1]


def _job(api, status=JobStatus.RUNNING, **kw):
    job = api.app.state.jobs.create()
    job.status = status
    for k, v in kw.items():
        setattr(job, k, v)
    return job


def _batch(api, status=Status.RUNNING, **kw):
    batch = api.app.state.batches.create([])
    batch.status = status
    for k, v in kw.items():
        setattr(batch, k, v)
    return batch


QUESTION = {"text": "big download?", "language": "nn"}
# (make the run, its kind and state in status, the refusal)
BUSY = [
    (lambda api: _job(api, JobStatus.PENDING), "transcription", "queued"),
    (lambda api: _job(api), "transcription", "running"),
    (lambda api: _job(api, paused=True), "transcription", "pausing"),
    (lambda api: _job(api, paused=True, gpu_freed=True), "transcription", "paused"),
    (lambda api: _job(api, question=QUESTION, gpu_freed=True), "transcription", "waiting for your answer"),
    (lambda api: _batch(api, Status.QUEUED), "batch", "queued"),
    (lambda api: _batch(api), "batch", "running"),
    (lambda api: _batch(api, paused=True), "batch", "pausing"),
    (lambda api: _batch(api, paused=True, gpu_freed=True), "batch", "paused"),
    (lambda api: _batch(api, question=QUESTION, gpu_freed=True), "batch", "waiting for your answer"),
]


def _benchmark(api, **kw):
    job = _job(api, **kw)
    api.app.state.benchmarks[job.id] = []
    return job


BUSY += [(lambda api: _benchmark(api), "benchmark", "running"),
         (lambda api: _benchmark(api, paused=True, gpu_freed=True), "benchmark", "paused"),
         (lambda api: _job(api, label_track=True), "label_track", "running"),
         (lambda api: _job(api, label_track=True, paused=True, gpu_freed=True), "label_track", "paused")]


# --- status ------------------------------------------------------------------------------------

def test_status_with_the_server_down_is_as_before(monkeypatch):
    asked = []
    monkeypatch.setattr(actions, "_up", lambda: False)
    monkeypatch.setattr(actions, "_request", lambda *a, **k: asked.append(a))
    assert actions.status() == {"running": False, "url": actions.BASE}
    assert not asked                                        # nothing else is asked, nothing started


def test_status_idle_without_models(api, rig):
    s = actions.status()
    assert s["running"] is True and s["url"] == actions.BASE
    assert s["gpu_busy"] is False and s["busy_with"] == []
    assert s["models_on_gpu"] == {"speech": False, "word_timing": False}
    assert s["gpu_memory_mb"] is None or isinstance(s["gpu_memory_mb"], int)   # the test process's own


def test_status_idle_with_models(api, rig, memory):
    _load(rig)
    s = actions.status()
    assert (s["gpu_busy"], s["models_on_gpu"], s["gpu_memory_mb"]) == (
        False, {"speech": True, "word_timing": False}, 5000)


@pytest.mark.parametrize("make, kind, state", BUSY, ids=[f"{k}-{s}" for _, k, s in BUSY])
def test_status_busy_in_each_state(api, make, kind, state):
    run = make(api)
    s = actions.status()
    assert s["gpu_busy"] is True and s["busy_with"] == [{"kind": kind, "id": run.id, "state": state}]


def test_ended_runs_leave_the_gpu_free(api):
    for st in DONE_STATES:
        _job(api, st, paused=True, gpu_freed=True)          # a pause asked for before it ended
        _benchmark(api, status=st)
    for st in (Status.DONE, Status.ERROR, Status.CANCELED):
        _batch(api, st, paused=True)
    assert (actions.status()["gpu_busy"], actions.status()["busy_with"]) == (False, [])
    _job(api)
    _batch(api, Status.QUEUED)
    assert [(r["kind"], r["state"]) for r in actions.status()["busy_with"]] == [
        ("transcription", "running"), ("batch", "queued")]


def test_a_real_run_is_busy_until_it_ends(api, two_stream_file, monkeypatch):
    gate = _held(monkeypatch)
    try:
        job_id = actions.transcribe([str(two_stream_file)])["job_id"]
        assert _until(lambda: actions.status()["busy_with"] == [{"kind": "transcription", "id": job_id,
                                                                 "state": "running"}])
    finally:
        gate.set()
    assert _until(lambda: actions.get_progress(job_id)["status"] == "done")
    assert actions.status()["gpu_busy"] is False


def test_a_real_label_track_run_has_its_own_kind_and_holds_the_gpu(api, two_stream_file, monkeypatch):
    gate = _held(monkeypatch)
    try:
        file_id = api.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()[0]["file_id"]
        job_id = api.post("/api/diarize", json={"file_id": file_id, "speakers": {"A": [[0.0, 1.0]]}}).json()["job_id"]
        assert _until(lambda: actions.status()["busy_with"] == [{"kind": "label_track", "id": job_id,
                                                                 "state": "running"}])
        s = actions.status()
        assert s["busy"] is True and s["gpu_busy"] is True
        with pytest.raises(actions.ActionError) as e:
            actions.release_gpu()
        assert str(e.value) == f"409: a transcription is running{BUSY_SENTENCE}"    # worded as before
    finally:
        gate.set()
    assert _until(lambda: actions.get_progress(job_id)["status"] == "done")
    assert actions.status()["gpu_busy"] is False


@pytest.mark.parametrize("failure", [socket.timeout("timed out"), ConnectionResetError("reset"),
                                     actions.ActionError("500: Internal Server Error"),
                                     actions.ActionError("404: Not Found"), ValueError("not JSON")],
                         ids=["slow", "dropped", "failing", "older server", "garbled"])
def test_a_slow_or_failing_gpu_answer_gives_the_two_fields(monkeypatch, failure):
    asked = []

    def request(method, path, body=None, timeout=120, raw=False):
        asked.append((path, timeout))
        raise failure
    monkeypatch.setattr(actions, "_up", lambda: True)
    monkeypatch.setattr(actions, "_request", request)
    assert actions.status() == {"running": True, "url": actions.BASE}
    assert asked == [("/api/gpu", 2)]                       # asked once, with a short timeout


# --- release-gpu ---------------------------------------------------------------------------------

def test_release_when_idle_unloads_the_models_and_they_load_again(api, rig, memory, two_stream_file):
    rig.gate.go.set()                                       # the fake model runs straight through
    pipe = _load(rig)
    out = actions.release_gpu()
    assert out == {"released": True, "unloaded": ["speech"], "gpu_memory_mb_before": 5000,
                   "gpu_memory_mb_after": 400,
                   "message": "unloaded the speech model; it loads again at the next run"}
    assert not pipe.model.model.loaded and transcribe._loaded == []      # off the GPU for real
    assert actions.status()["models_on_gpu"] == {"speech": False, "word_timing": False}
    assert not transcribe.GPU_TURN.locked()
    job = _transcribe_job(two_stream_file)                  # the next run loads it again by itself
    assert _until(lambda: job.status in DONE_STATES) and job.status is JobStatus.DONE, (job.status, job.message, job.error)
    assert len(rig.pipes) == 2 and rig.pipes[1].model.model.loaded


def test_release_names_both_models(api, rig, memory, monkeypatch):
    _load(rig)
    from functools import lru_cache                         # a word-timing model in the real cache's place
    monkeypatch.setattr(transcribe, "_load_align", lru_cache(maxsize=1)(lambda language, device: (object(), {})))
    transcribe._load_align("en", "cuda")
    assert actions.release_gpu()["message"] == \
        "unloaded the speech and word-timing models; they load again at the next run"


def test_release_with_no_model_loaded_succeeds(api, rig, memory):
    out = actions.release_gpu()
    assert out["released"] is False and out["unloaded"] == []
    assert out["message"] == "no model was loaded; nothing to release"


def test_release_with_the_server_down_starts_nothing(monkeypatch):
    asked = []
    monkeypatch.setattr(actions, "_up", lambda: False)
    monkeypatch.setattr(actions, "_request", lambda *a, **k: asked.append(a))
    monkeypatch.setattr(actions, "ensure_server", lambda: asked.append("start"))
    assert actions.release_gpu() == {"running": False, "released": False,
                                     "message": "the server isn't running; there is nothing to release"}
    assert not asked


@pytest.mark.parametrize("make, kind, state", BUSY, ids=[f"{k}-{s}" for _, k, s in BUSY])
def test_release_is_refused_while_a_run_holds_the_gpu(api, rig, make, kind, state):
    pipe = _load(rig)
    make(api)
    with pytest.raises(actions.ActionError) as e:
        actions.release_gpu()
    what = "transcription" if kind == "label_track" else kind    # the refusal calls it a transcription
    assert str(e.value) == f"409: a {what} is {state}{BUSY_SENTENCE}"
    assert pipe.model.model.loaded and actions.status()["models_on_gpu"]["speech"]   # left alone


def test_the_refusal_names_every_run_in_the_way(api):
    _batch(api, paused=True, gpu_freed=True)
    _job(api)
    _benchmark(api, status=JobStatus.PENDING)
    with pytest.raises(actions.ActionError) as e:
        actions.release_gpu()
    assert str(e.value) == ("409: a transcription is running, a benchmark is queued and a batch is paused; "
                            "nothing was released: cancel them or let them finish first")


def test_release_through_the_cli_and_mcp(api, rig, memory, capsys):
    _load(rig)
    assert cli.main(["--json", "status"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["models_on_gpu"]["speech"] and s["gpu_busy"] is False
    assert cli.main(["--json", "release-gpu"]) == 0
    assert json.loads(capsys.readouterr().out)["unloaded"] == ["speech"]
    _job(api)
    assert cli.main(["release-gpu"]) == 1                   # refused: exit code 1, the reason on stderr
    assert "a transcription is running" in capsys.readouterr().err

    import asyncio
    import mcp_server
    tools = {t.name: t.annotations for t in asyncio.run(mcp_server.server.list_tools())}
    assert not tools["release_gpu"].read_only_hint and not tools["release_gpu"].destructive_hint


# --- the two races ---------------------------------------------------------------------------------

def test_a_run_arriving_during_an_unload_waits_then_loads_the_models_again(api, rig, two_stream_file,
                                                                           monkeypatch):
    """The unload holds the GPU turn while it frees the models; a run that starts meanwhile waits
    for its turn ("waiting for another run to finish"), then builds a fresh model and finishes."""
    rig.gate.go.set()
    old = _load(rig)
    freeing, go = threading.Event(), threading.Event()
    free = transcribe._free_models

    def slow_free():
        freeing.set()
        go.wait(10)
        free()
    monkeypatch.setattr(transcribe, "_free_models", slow_free)
    out = {}
    releasing = threading.Thread(target=lambda: out.update(actions.release_gpu()))
    releasing.start()
    job = None
    try:
        assert freeing.wait(10)
        job = _transcribe_job(two_stream_file)
        assert _until(lambda: "waiting for another run" in job.message), job.message
        assert len(rig.pipes) == 1                          # it took nothing from the model being freed
        go.set()
        releasing.join(10)
        assert out["released"] and not old.model.model.loaded
        assert _until(lambda: job.status in DONE_STATES) and job.status is JobStatus.DONE, (job.status, job.message, job.error)
        assert len(job.result.segments) == rig.chunks
        assert len(rig.pipes) == 2 and transcribe._loaded == [rig.pipes[1]] and rig.pipes[1].model.model.loaded
    finally:
        go.set()
        releasing.join(10)
        _settle(job)


def test_a_release_asked_for_as_a_run_takes_the_gpu_leaves_its_models_alone(api, rig, two_stream_file,
                                                                             monkeypatch):
    """The run started after the busy check: it has its GPU turn and is mid-track. Nothing is freed,
    not now and not when its turn ends; the release says why, and the run finishes on its models."""
    monkeypatch.setattr(routes.api, "_gpu_runs", lambda state: [])     # the check ran just before it started
    job = _transcribe_job(two_stream_file)
    try:
        assert rig.gate.reached.wait(20)                    # mid-track, inside its turn
        with pytest.raises(actions.ActionError) as e:
            actions.release_gpu()
        assert str(e.value) == "409: a run has just started on the GPU; nothing was released"
        assert transcribe.release_models() is None
        rig.gate.go.set()
        assert _until(lambda: job.status in DONE_STATES) and job.status is JobStatus.DONE, (job.status, job.message, job.error)
        assert len(job.result.segments) == rig.chunks
        assert rig.pipes[0].model.model.loaded and actions.status()["models_on_gpu"]["speech"]
        assert not transcribe._unload_after_turn            # no unload left waiting for its turn's end
    finally:
        rig.gate.go.set()
        _settle(job)


def test_two_releases_at_once_both_answer(api, rig, memory):
    _load(rig)
    outs = []
    threads = [threading.Thread(target=lambda: outs.append(actions.release_gpu())) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(o["released"] for o in outs) == [False, True]
