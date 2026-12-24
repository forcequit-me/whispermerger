"""Another program holding much of the graphics card: the warning a run gives when that memory cuts its
batch to half or less, how it reaches the page, the CLI and MCP, and the card freed when such a run
ends (as release-gpu). Also the first fit of a model beside Whisper counting voice detection, and the
refusal's numbers. No card: Whisper is a stand-in object, the worker runs the stand-in engine, and the
card's readings are set by each test."""

import re
import threading
import time

import pytest
import torch

import actions
from app import batch as batch_mod, engines, jobs, routes, transcribe as t
from app.batch import BatchRegistry, BatchStatus, Status
from app.engines import EngineMemoryError, EngineModel
from app.jobs import JobRegistry, JobStatus
from tests.test_actions import _until, api  # noqa: F401  (api is a fixture)
from tests.test_api import _add, client  # noqa: F401  (client is a fixture)
from tests.test_engine_pipeline import _track, rig  # noqa: F401  (rig is a fixture)
from tests.test_engines import STANDIN
from tests.test_word_timing_room import whisper  # noqa: F401  (whisper is a fixture)

TOTAL_GB = 12288 * 2**20 / 1e9          # a 12 GB card as nvidia-smi gives it: 12.88 GB
WARNING = t.BUSY_CARD_WARNING


def _card(monkeypatch, own_mib):
    """The card's size and this server's own graphics memory, for the other programs' share."""
    monkeypatch.setattr(t, "_card_total_gb", lambda: TOTAL_GB)
    monkeypatch.setattr(t, "_own_gpu_mb", lambda: own_mib)


# --- the trigger ----------------------------------------------------------------------------------

def test_no_warning_without_the_cards_size_or_this_servers_memory(monkeypatch):
    fit = lambda free: 16
    monkeypatch.setattr(t, "_own_gpu_mb", lambda: 4000)
    monkeypatch.setattr(t, "_card_total_gb", lambda: None)
    assert t.busy_card_warning(1.0, 1, fit) is None
    monkeypatch.setattr(t, "_card_total_gb", lambda: TOTAL_GB)
    monkeypatch.setattr(t, "_own_gpu_mb", lambda: None)
    assert t.busy_card_warning(1.0, 1, fit) is None
    _card(monkeypatch, 4000)
    assert t.busy_card_warning(None, 1, fit) is None            # free memory unknown


def test_desktop_programs_alone_never_warn(monkeypatch):
    """Up to 1 GB held by other programs is the desktop's (0.3 to 1.07 GB measured on a quiet PC)."""
    _card(monkeypatch, 4000)                                       # large-v3 and its working memory: 4.19 GB
    free = TOTAL_GB - 4000 * 2**20 / 1e9 - 0.99                    # others hold 0.99 GB
    assert t.busy_card_warning(free, 1, lambda f: 16) is None


def test_warns_when_other_programs_halve_the_batch(monkeypatch):
    _card(monkeypatch, 4000)
    fit = lambda f: max(1, min(16, int((f - 0.6 - 1.3) / 0.37)))   # large-v3's fit with word-timing room
    # LM Studio holding 7.7 GB: batch 1, against 15 without it
    w = t.busy_card_warning(1.0, fit(1.0), fit)
    assert w == f"{WARNING} (other programs hold 7.7 of 12.9 GB)"
    # 3 GB more than the desktop: batch 5 against 15, a third
    assert t.busy_card_warning(4.1, fit(4.1), fit).startswith(WARNING)
    # 2 GB more: batch 8 against 15, just over half: no warning
    assert fit(5.0) == 8 and t.busy_card_warning(5.0, fit(5.0), fit) is None


def test_whisper_load_warns_with_lm_studio_holding_the_card(whisper, monkeypatch):
    _card(monkeypatch, 4000)
    whisper.card["free"] = 1.0
    pipe = t._load_whisper("tiny", "float16", "cuda", word_timing=True)
    assert pipe.fit_batch == 1 and pipe.card_warning.startswith(WARNING)


def test_whisper_load_on_a_free_card_gives_no_warning(whisper, monkeypatch):
    _card(monkeypatch, 4000)
    whisper.card["free"] = 7.32                                    # others: 1.37 GB
    pipe = t._load_whisper("tiny", "float16", "cuda", word_timing=True)
    assert pipe.fit_batch == 14 and pipe.card_warning is None


def test_whisper_warning_follows_the_batch_the_run_uses(whisper, monkeypatch):
    """Word timing off fits without the word-timing room: the same card can then give no warning."""
    _card(monkeypatch, 4000)
    whisper.card["free"] = 4.1
    plain = t._load_whisper("tiny", "float16", "cuda", word_timing=False)
    assert plain.fit_batch == 9 and plain.card_warning is None      # 9 against 16
    words = t._load_whisper("tiny", "float16", "cuda", word_timing=True)   # loaded again with the room
    assert words.fit_batch == 5 and words.card_warning.startswith(WARNING)


def test_engine_load_warns_when_only_a_small_batch_fits(tmp_path, monkeypatch):
    f = tmp_path / "standin-a.gguf"
    f.write_bytes(b"x")
    _card(monkeypatch, 700)
    for free, batch, warned in ((3.0, 1, True), (3.5, 4, True), (4.0, 8, False), (12.0, 8, False)):
        monkeypatch.setattr(engines, "_card_free_gb", lambda free=free: free)
        m = EngineModel("parakeet-ultra", str(f), engine=STANDIN).load()
        try:
            assert m.batch == batch and (m.card_warning is not None) == warned, free
        finally:
            m.close()


# --- reaching the run -----------------------------------------------------------------------------

def test_engine_track_reports_its_warning_to_the_run(rig, tmp_path, monkeypatch):
    _card(monkeypatch, 700)
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 3.0)
    seen = []
    with t.card_warnings(seen.append):
        _track(tmp_path, language="en")
    assert seen and seen[-1].startswith(WARNING)


def test_engine_track_on_a_free_card_reports_none(rig, tmp_path, monkeypatch):
    _card(monkeypatch, 700)
    seen = []
    with t.card_warnings(seen.append):
        _track(tmp_path, language="en")
    assert seen == [None]


def test_voice_detection_runs_before_the_worker_is_fitted(rig, tmp_path, monkeypatch):
    """Its memory (about 0.39 GB with its working memory) is then out of the free memory the first fit reads."""
    cut = t._cut_pieces
    monkeypatch.setattr(t, "_cut_pieces", lambda audio, device: rig.events.append("cut") or cut(audio, device))
    _track(tmp_path, language="en")
    assert rig.events.index("cut") < rig.events.index("start worker parakeet-ultra")


def test_job_keeps_the_latest_warning_and_frees_the_card_before_it_reads_done():
    reg, ended = JobRegistry(), []
    job = reg.create()

    def work(progress):
        for warning in ("first", None, "busy"):
            t._run_card().next_track()
            t._run_card().tell(warning)
        return None

    reg.run(job, work, on_end=lambda j: ended.append((j.status, j.gpu_warning)))
    _until(lambda: job.status is JobStatus.DONE)
    assert ended == [(JobStatus.RUNNING, "busy")] and job.gpu_warning == "busy"


@pytest.mark.parametrize("how", ["cancel", "error"])
def test_a_canceled_or_failed_job_ends_through_the_same_hook(how):
    reg, ended = JobRegistry(), []
    job = reg.create()

    def work(progress):
        t._run_card().tell("busy")
        if how == "cancel":
            raise jobs.JobCancelled()
        raise RuntimeError("boom")

    reg.run(job, work, on_end=lambda j: ended.append(j.status))
    _until(lambda: job.status in (JobStatus.CANCELED, JobStatus.ERROR))
    assert ended == [JobStatus.RUNNING]


def test_a_hook_that_fails_never_fails_the_job():
    reg = JobRegistry()
    job = reg.create()
    reg.run(job, lambda progress: None, on_end=lambda j: 1 / 0)
    _until(lambda: job.status is not JobStatus.PENDING and job.status is not JobStatus.RUNNING)
    assert job.status is JobStatus.DONE


def test_batch_ends_through_the_hook_once_at_its_end_and_a_retry_starts_clean():
    reg = BatchRegistry()
    b = reg.create([])
    ended = []
    b.on_end = lambda x: ended.append((x.status, x.gpu_warning))
    calls = []

    def work():
        calls.append(1)
        t._run_card().tell("busy")
        t._run_card().next_track()
        t._run_card().tell("busy")                             # a second file: no end in between

    reg.run(b, work)
    _until(lambda: b.status is Status.DONE)
    assert ended == [(Status.RUNNING, "busy")]
    b.gpu_released_at_end = True
    reg.run(b, lambda: None)                                     # a retry is a new run
    _until(lambda: b.status is Status.DONE and len(ended) == 2)
    assert ended[1] == (Status.RUNNING, None) and not b.gpu_released_at_end


# --- freeing the card at the end --------------------------------------------------------------------

class _State:
    def __init__(self):
        self.jobs, self.batches, self.benchmarks = JobRegistry(), BatchRegistry(), {}


def _running_job(state, warning=None):
    j = state.jobs.create()
    j.status, j.gpu_warning = JobStatus.RUNNING, warning
    return j


def test_release_after_run_frees_the_card_for_a_squeezed_run(monkeypatch):
    freed = []
    monkeypatch.setattr(routes.api, "release_models", lambda: freed.append(1) or {"speech": True, "word_timing": True})
    state = _State()
    j = _running_job(state, "busy")
    routes.api.release_after_run(state, j)
    assert freed == [1] and j.gpu_released_at_end


def test_release_after_run_leaves_a_free_card_alone(monkeypatch):
    monkeypatch.setattr(routes.api, "release_models", lambda: pytest.fail("freed a card nobody else wants"))
    state = _State()
    j = _running_job(state)
    routes.api.release_after_run(state, j)
    assert not j.gpu_released_at_end


def test_release_after_run_waits_for_another_run_in_progress(monkeypatch):
    monkeypatch.setattr(routes.api, "release_models", lambda: pytest.fail("freed under another run"))
    state = _State()
    j = _running_job(state, "busy")
    _running_job(state)                                          # e.g. a job waiting for its turn
    routes.api.release_after_run(state, j)
    assert not j.gpu_released_at_end


@pytest.mark.parametrize("loaded", [None, {"speech": False, "word_timing": False}])
def test_release_after_run_says_nothing_when_nothing_was_freed(monkeypatch, loaded):
    """None: a run took the GPU turn meanwhile. Nothing loaded: a pause or answer had freed it already."""
    monkeypatch.setattr(routes.api, "release_models", lambda: loaded)
    state = _State()
    j = _running_job(state, "busy")
    routes.api.release_after_run(state, j)
    assert not j.gpu_released_at_end


# --- the routes, the CLI and MCP --------------------------------------------------------------------

def _busy_track(_wav, **_kw):
    t._run_card().tell(f"{WARNING} (other programs hold 7.7 of 12.9 GB)")
    return {"segments": [{"start": 0.0, "end": 1.0, "text": "hello",
                          "words": [{"word": "hello", "start": 0.0, "end": 1.0}]}]}


@pytest.fixture
def busy(monkeypatch):
    freed = []
    monkeypatch.setattr(routes.api, "transcribe_track", _busy_track)
    monkeypatch.setattr(routes.api, "release_models", lambda: freed.append(1) or {"speech": True, "word_timing": False})
    return freed


def test_transcribe_wait_and_get_progress_give_the_warning_and_the_release(api, busy, two_stream_file,
                                                                          monkeypatch):
    said = []
    monkeypatch.setattr(actions, "progress_out", said.append)     # the CLI prints these on stderr
    out = actions.transcribe([str(two_stream_file)], wait=True)
    assert out["gpu_warning"].startswith(WARNING) and out["gpu_released_at_end"] is True and busy == [1]
    p = actions.get_progress(out["job_id"])
    assert p["status"] == "done" and p["gpu_warning"] == out["gpu_warning"] and p["gpu_released_at_end"]
    assert [m for m in said if WARNING in m] == [f"warning: {out['gpu_warning']}"]   # said once while it waited


def test_a_free_card_adds_nothing_to_what_the_cli_returns(api, two_stream_file, monkeypatch):
    monkeypatch.setattr(routes.api, "release_models", lambda: pytest.fail("freed a free card"))
    out = actions.transcribe([str(two_stream_file)], wait=True)
    assert "gpu_warning" not in out and "gpu_released_at_end" not in out
    p = actions.get_progress(out["job_id"])
    assert "gpu_warning" not in p and "gpu_released_at_end" not in p


def test_run_batch_and_get_batch_give_the_warning_and_the_release(api, busy, two_stream_file, tmp_path):
    f = str(two_stream_file)
    b = actions.run_batch([f, f], out=str(tmp_path), formats=["txt"], wait=True)
    assert b["status"] == "done" and b["gpu_warning"].startswith(WARNING) and b["gpu_released_at_end"]
    assert busy == [1]                                           # once, at the end, not after each file


def test_label_track_frees_the_card_at_its_end(client, busy, two_stream_file):
    file_id = _add(client, two_stream_file)[0]["file_id"]
    job_id = client.post("/api/diarize", json={"file_id": file_id, "speakers": {"A": [[0.0, 1.0]]}}).json()["job_id"]
    _until(lambda: client.get(f"/api/progress/{job_id}").json()["status"] in ("done", "error"))
    p = client.get(f"/api/progress/{job_id}").json()
    assert p["status"] == "done" and p["gpu_warning"].startswith(WARNING) and p["gpu_released_at_end"]
    assert busy == [1]


def test_status_names_the_warning_of_a_run_in_progress(client):
    state = client.app.state
    assert client.get("/api/gpu").json()["gpu_warning"] is None
    j = _running_job(state, "busy")
    g = client.get("/api/gpu").json()
    assert g["gpu_warning"] == "busy" and g["gpu_busy"] is True
    j.status = JobStatus.DONE                                    # an ended run no longer counts
    assert client.get("/api/gpu").json()["gpu_warning"] is None


def test_benchmark_never_frees_through_the_hook(client, monkeypatch):
    """The Benchmark unloads every model itself, before and after: it is run without the hook."""
    monkeypatch.setattr(routes.api.benchmark, "downloaded", lambda: True)
    monkeypatch.setattr(routes.api.benchmark, "run", lambda *a, **k: t._run_card().tell("busy") or {})
    monkeypatch.setattr(routes.api.benchmark, "keep", lambda answer: None)
    monkeypatch.setattr(routes.api.modelstore, "bench_recording", lambda: None)
    monkeypatch.setattr(routes.api, "release_models", lambda: pytest.fail("the Benchmark freed through the hook"))
    job_id = client.post("/api/benchmark", json={}).json()["job_id"]
    _until(lambda: client.get(f"/api/progress/{job_id}").json()["status"] in ("done", "error"))
    assert client.get(f"/api/progress/{job_id}").json()["gpu_released_at_end"] is False


# --- the refusal's numbers ---------------------------------------------------------------------------

def test_refusal_never_reads_the_same_number_twice():
    # 2.8248 needed (Parakeet Ultra at one piece, with the word-timing room), a little under that free
    msg = engines.memory_message("parakeet-ultra", 2.8199)
    assert msg == ("Parakeet Ultra needs about 2.83 GB free on the graphics card, 2.81 GB is free; "
                   "close other programs using it")
    with pytest.raises(EngineMemoryError) as exc:
        engines.fit_batch("parakeet-ultra", 2.8247)
    need, free = map(float, re.findall(r"(\d+\.\d\d) GB", str(exc.value)))
    assert need > free


def test_spill_message_names_what_the_worker_reached(tmp_path, monkeypatch):
    """The spill watch ended a worker that went past its measured figure: the need is what it reached
    (on the card and in system memory) with the same margin and room, and the free memory is read
    without the worker, the same basis as the need, so the free never reads more than the need."""
    f = tmp_path / "standin-a.gguf"
    f.write_bytes(b"x")
    monkeypatch.setattr(engines, "process_gpu_mib",
                        lambda pid: {"dedicated_mib": 2742, "shared_mib": 1445 if on["spill"] else 30})
    monkeypatch.setattr(engines, "WATCH_EVERY_S", 0.05)
    monkeypatch.setattr(engines, "SETTLE_S", 0.0)
    frees = iter([3.03, 3.3])                                     # at the fit, then after the worker ended
    monkeypatch.setattr(engines, "_card_free_gb", lambda: next(frees))
    on = {"spill": False}
    m = EngineModel("parakeet-ultra", str(f), engine=STANDIN).load(reserve_gb=1.286)
    try:
        on["spill"] = True
        from tests.test_engines import _piece
        with pytest.raises(EngineMemoryError) as exc:
            m.transcribe([_piece(0, 1, code=0.5)], language="en")
    finally:
        m.cancel()
    # (2742 + 1445) MiB = 4.39 GB, + 0.6 margin + 1.286 room = 6.28 GB
    assert str(exc.value) == ("Parakeet Ultra needs about 6.28 GB free on the graphics card, 3.30 GB is free; "
                              "close other programs using it")
