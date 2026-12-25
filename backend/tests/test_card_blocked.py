"""Another program whose computing nearly stops a run (transcribe.CARD_BLOCKED_PCT): the rule on made-up
counter readings like those measured on 2026-12-25 (Docs/STATUS.md), and what a run says of it, when. The
real transcribe_track runs with stand-in models, and the counters are set by each test: no card."""

import os
import random
import re
import sys
import time
import types

import pytest
import faster_whisper  # noqa: F401  (these two are slow the first time: not inside a test that waits for a run)
import whisperx.alignment  # noqa: F401

import actions
from app import card_load, engines, modelstore as ms, routes, transcribe as t
from app.batch import BatchRegistry, Status
from app.jobs import JobCancelled, JobRegistry, JobStatus
from tests.test_actions import _until, api  # noqa: F401  (api is a fixture)
from tests.test_busy_card import _card
from tests.test_busy_card_mid_track import (LOOK_S, WARNED_7_7, _fills, _quick_looks, _watchers,  # noqa: F401
                                            log, track)
from tests.test_card_recheck import FREE, card  # noqa: F401  (card is a fixture)
from tests.test_engine_pipeline import _track, rig  # noqa: F401  (rig is a fixture)
from tests.test_word_timing_room import whisper  # noqa: F401  (whisper is a fixture)

OWN, WORKER, DESKTOP, OTHER = os.getpid(), 70001, 70002, 70003


def _name(pid, kind="3D", eng=0, card="0x000151C5"):
    return f"pid_{pid}_luid_0x00000000_{card}_phys_0_eng_{eng}_engtype_{kind}"


def _readings(other, own=95.0, desktop=1.0, **kw):
    return [(_name(OWN), own), (_name(DESKTOP), desktop), (_name(OTHER, **kw), other)]


# --- the figure ---------------------------------------------------------------------------------------

def test_our_own_load_and_the_workers_never_count():
    readings = [(_name(OWN), 40.0), (_name(WORKER), 58.0), (_name(DESKTOP), 1.0)]
    assert card_load.share_of_others(readings, OWN, WORKER) == 1.0
    assert card_load.share_of_others(readings, OWN) == 59.0            # an ended worker's id left out: another's


def test_programs_add_up_on_an_engine_and_the_busiest_engine_counts():
    readings = [(_name(OWN), 5.0), (_name(DESKTOP), 40.0), (_name(OTHER), 52.0), (_name(OTHER, "Compute_0", 8), 60.0)]
    assert card_load.share_of_others(readings, OWN) == 92.0
    assert card_load.share_of_others(readings + [(_name(70004), 30.0)], OWN) == 100.0


@pytest.mark.parametrize("kind", ["VideoDecode", "VideoEncode", "VideoProcessing", "Copy"])
def test_playing_recording_and_copying_dont_count(kind):
    assert card_load.share_of_others(_readings(99.0, kind=kind, eng=2), OWN) == 1.0


def test_only_the_card_the_server_works_on_counts():
    assert card_load.share_of_others(_readings(99.0, card="0x000241A0"), OWN) == 1.0
    assert card_load.share_of_others([(_name(OTHER), 99.0)], OWN) is None        # it uses none yet: unknown
    assert card_load.share_of_others([], OWN) is None                            # nothing could be read
    assert card_load.share_of_others([("_Total", 99.0)], OWN) is None


def test_a_second_graphics_chip_the_server_is_listed_on_doesnt_count(monkeypatch):
    chip = "0x000241A0"
    readings = [*_readings(5.0, desktop=0.0), (_name(OWN, card=chip), 0.0), (_name(OTHER, card=chip), 99.0)]
    assert card_load.share_of_others(readings, OWN, card="0x00000000_0x000151c5") == 5.0
    assert card_load.share_of_others(readings, OWN) == 99.0                      # not told which: NVIDIA's figure decides
    assert card_load.share_of_others(readings, OWN, card="0x00000000_0x00000001") == 99.0       # an unknown answer: the same

    class Cuda:                                                                  # nvcuda.dll
        started = True
        def cuDeviceGet(self, device, n): return 0 if self.started else 3
        def cuDeviceGetLuid(self, luid, mask, device):
            luid[0], luid[1] = 0x000151C5, 0
            return 0

    monkeypatch.setattr(card_load.ctypes, "WinDLL", lambda name: Cuda(), raising=False)
    assert card_load._cuda_card() == "0x00000000_0x000151c5"
    monkeypatch.setattr(Cuda, "started", False)
    assert card_load._cuda_card() is None


def test_the_lower_of_the_two_figures_and_nvidias_only_when_windows_is_over(monkeypatch):
    asked, whole = [], [26.0]
    monkeypatch.setattr(t, "_nvidia_smi", lambda fields: asked.append(fields) or (whole and list(whole)))
    monkeypatch.setattr(card_load, "_read", lambda: _readings(50.0, desktop=0.0))
    assert t.others_busy() == 50.0 and asked == []
    monkeypatch.setattr(card_load, "_read", lambda: _readings(99.0))
    assert t.others_busy() == 26.0 and asked == ["utilization.gpu"]              # Windows reads high when it is alone
    whole.clear()
    assert t.others_busy() is None


# --- the rule, replayed ---------------------------------------------------------------------------------

# (the other program's share by Windows: its average and how far a look strays; NVIDIA's whole card), over a
# run of 60 s, in the figures of the table in STATUS. An uncontested card reads far too high in Windows' figure.
QUIET = {
    "nothing else": (0, 1, 100), "a muted video": (9, 6, 100), "computing 25%": (49, 12, 100),
    "computing 50%, large-v3": (51, 15, 100), "computing 50%, Parakeet Ultra": (78, 9, 100),
    "computing 100%, large-v3": (65, 22, 100), "computing 100%, Parakeet Ultra": (79, 10, 100),
    "a light 3D scene": (50, 15, 100), "50% while the run is between steps": (92, 7, 48),
}
STOPPED = {"a heavy 3D scene, large-v3": (92, 1.5, 98), "a heavy 3D scene, Parakeet Ultra": (97, 2, 98)}


def test_the_watching_thread_never_imports_pytorch(monkeypatch):
    """At a new server's first run the look can come while the run still imports it."""
    asked = []
    monkeypatch.setattr(t, "_nvidia_smi", lambda fields: asked.append(fields) or [99.0])
    monkeypatch.setattr(card_load, "_read", lambda: _readings(99.0))
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    assert t.others_busy() is None and asked == []
    half = types.ModuleType("torch")
    half.__spec__ = types.SimpleNamespace(_initializing=True)
    monkeypatch.setitem(sys.modules, "torch", half)
    assert t.others_busy() is None and asked == []
    half.__spec__._initializing = False
    assert t.others_busy() == 99.0


def _replay(monkeypatch, average, strays, whole, start):
    """Whether a run warns, over 60 s of made-up readings from starting moment `start`; our own load beside it."""
    rng, told = random.Random(start), []
    run = t._RunCard(None, told.append)
    monkeypatch.setattr(t, "_nvidia_smi", lambda fields: [whole])
    stop = t.threading.Event()
    for _ in range(12):
        share = min(100.0, max(0.0, average + rng.uniform(-strays, strays)))
        monkeypatch.setattr(card_load, "_read", lambda: _readings(share, own=100.0 - share, desktop=0.0))
        run.read = 0.0
        run._look_at_load(stop)
    return told


@pytest.mark.parametrize("case", QUIET)
def test_a_video_the_desktop_our_own_load_and_lighter_programs_stay_quiet(monkeypatch, case):
    assert all(_replay(monkeypatch, *QUIET[case], start) == [] for start in range(10))


@pytest.mark.parametrize("case", STOPPED)
def test_a_program_that_nearly_stops_the_run_warns_from_every_starting_moment(monkeypatch, case):
    assert all(_replay(monkeypatch, *STOPPED[case], start) == [True] for start in range(10))


def test_one_look_is_not_enough_either_way(monkeypatch):
    told, shares = [], iter([99, 10, 99, 99, 10, 99, 10, 10, None, 99, None, 99, 99])
    run = t._RunCard(None, told.append)
    monkeypatch.setattr(t, "others_busy", lambda: next(shares))
    seen = []
    for _ in range(13):
        run.read = 0.0
        run._look_at_load(t.threading.Event())
        seen.append(run.blocked)
    assert told == [True, False, True]
    assert seen == [False] * 3 + [True] * 3 + [True, False] + [False] * 4 + [True]


# --- during a run ---------------------------------------------------------------------------------------

@pytest.fixture
def load(monkeypatch):
    """Other programs' share, set by the test; how often it was asked."""
    t._allow_full_torch_load()                    # imports for seconds the first time, as whisperx.alignment above
    now = {"share": 1.0, "asked": 0}

    def busy():
        now["asked"] += 1
        if isinstance(now["share"], Exception):
            raise now["share"]
        return now["share"]

    monkeypatch.setattr(t, "others_busy", busy, raising=False)
    return now


def _blocks(load, until):
    def go():
        load["share"] = 97.0
        _until(until)
    return go


def _job(fn):
    """`fn` as a job, up to its end."""
    reg = JobRegistry()
    job = reg.create()
    reg.run(job, lambda progress: fn())
    _until(lambda: job.finished_at and job.status not in (JobStatus.PENDING, JobStatus.RUNNING))
    return job


def test_a_run_says_it_while_it_lasts_and_once_ended_that_it_was_so(track, load, log):
    reg, said = JobRegistry(), []
    job = reg.create()

    def writing():
        _blocks(load, lambda: bool(job.gpu_blocked))()
        said.append(t.run_warning(job))
        load["share"] = 3.0                                   # the program lets go
        _until(lambda: not job.gpu_blocked)
        said.append(t.run_warning(job))

    track.writing = [writing]
    reg.run(job, lambda progress: track.run())
    _until(lambda: job.status is JobStatus.DONE)
    assert said == [t.CARD_BLOCKED, None] and t.run_warning(job) == t.CARD_WAS_BLOCKED
    lines = [(m, level, run) for m, level, run in log if "so busy" in m or "that busy" in m]
    assert [x[1:] for x in lines] == [("warning", job.id), ("info", job.id)]
    assert re.fullmatch(rf"\d+s into the run, {re.escape(t.CARD_BLOCKED)} \(its share of the card: 97%\)", lines[0][0])
    assert track.whisper.loads == ["tiny"] and track.batch == 14           # nothing else changes


@pytest.mark.parametrize("error, status", [(None, JobStatus.DONE), (JobCancelled, JobStatus.CANCELED),
                                           (RuntimeError("x"), JobStatus.ERROR)])
def test_a_run_that_ends_under_it_doesnt_speak_of_now(track, load, error, status):
    def writing():
        _blocks(load, lambda: t.run_warning(job[0]) == t.CARD_BLOCKED)()
        if error:
            raise error

    track.writing, job = [writing], []
    reg = JobRegistry()
    job.append(reg.create())
    reg.run(job[0], lambda progress: track.run())
    _until(lambda: job[0].status is status)
    assert t.run_warning(job[0]) == t.CARD_WAS_BLOCKED


@pytest.mark.parametrize("share", [89.9, None, OSError("no counters")])
def test_below_the_limit_or_unreadable_gives_no_warning_and_fails_nothing(track, load, share):
    def writing():
        load["share"], load["asked"] = share, 0
        _until(lambda: load["asked"] >= 4)

    track.writing = [writing]
    job = _job(track.run)
    assert job.status is JobStatus.DONE and job.gpu_blocked is None and t.run_warning(job) is None


def test_word_timing_is_watched_and_its_download_is_not(track, load, monkeypatch):
    seen, told = [], []

    def ensure(entry):
        if entry.id == "align:en":
            load["share"], load["asked"] = 97.0, 0
            _until(lambda: load["asked"] >= 4)
            seen.append(list(told))

    monkeypatch.setattr(ms, "ensure", ensure)
    track.timing = [_blocks(load, lambda: told == [True])]
    with t.card_warnings(None, told.append):
        track.run()
    assert seen == [[]] and told == [True, False]                          # the turn's end clears it


def test_the_log_doesnt_say_the_card_is_free_when_only_the_run_left_it(track, load, monkeypatch, log):
    told = []

    def timing():
        _blocks(load, lambda: told == [True])()
        with t._off_card():
            _until(lambda: told == [True, False])                          # nothing holds the run up now
        _until(lambda: told == [True, False, True])
        load["share"] = None                                               # unreadable: not known to be free either
        _until(lambda: told == [True, False, True, False])

    track.timing = [timing]
    with t.card_warnings(None, told.append):
        track.run()
    assert not [m for m, *_ in log if "any more" in m]


def test_the_first_look_at_the_memory_comes_a_full_wait_after_the_fit(track, monkeypatch):
    """The watching starts before the model loads, so its wait is under way when the batch is fitted."""
    monkeypatch.setattr(t, "CARD_LOOK_S", 0.5)
    fitted, looks, build, use = [], [], t._build_model, t._RunCard.use
    monkeypatch.setattr(t, "_build_model", lambda *a: time.sleep(0.3) or build(*a))

    def using(self, model, name, warning, now):
        fitted.append(time.monotonic())
        use(self, model, name, warning, lambda: looks.append(time.monotonic()))

    monkeypatch.setattr(t._RunCard, "use", using)
    track.writing = [lambda: _until(lambda: len(looks) >= 2)]
    with t.card_warnings(lambda w: None):
        track.run()
    assert looks[0] - fitted[0] >= 0.48


def test_a_model_on_the_processor_isnt_held_up_by_the_card(rig, card, load, tmp_path, monkeypatch):
    ms.set_active_speech("speech:phonon-2.5")
    told, real = [], engines.EngineModel.transcribe

    def text(self, *a, **kw):
        load["share"], load["asked"] = 97.0, 0
        _until(lambda: load["asked"] >= 4)
        return real(self, *a, **kw)

    monkeypatch.setattr(engines.EngineModel, "transcribe", text)
    with t.card_warnings(None, told.append):
        _track(tmp_path, language="en")
    assert told == []


@pytest.mark.parametrize("model", ["speech:parakeet-ultra", "speech:phonon-2.5"])
def test_a_model_beside_whisper_is_watched_from_the_speech_detection_on(rig, card, load, tmp_path, monkeypatch, model):
    ms.set_active_speech(model)
    told, cut = [], t._cut_pieces

    def cutting(audio, device):
        _blocks(load, lambda: told == [True])()
        assert engines.loaded() is None                                    # its worker hasn't started
        return cut(audio, device)

    monkeypatch.setattr(t, "_cut_pieces", cutting)
    with t.card_warnings(None, told.append):
        _track(tmp_path, language="en")
    assert told == [True, False]
    _until(lambda: not _watchers())


def test_a_whisper_model_is_watched_from_its_load_on(track, load, monkeypatch):
    told, build = [], t._build_model

    def building(*a):
        _blocks(load, lambda: told == [True])()
        return build(*a)

    monkeypatch.setattr(t, "_build_model", building)
    with t.card_warnings(None, told.append):
        track.run()
    assert told == [True, False]


def test_the_benchmark_says_nothing_of_it(whisper, load):
    load["share"], told = 97.0, []
    with t.card_warnings(None, told.append), t._gpu_turn():
        t._load_model("tiny", "float16", "cuda")
        time.sleep(LOOK_S * 5)
    assert told == [] and load["asked"] == 0


def test_the_counters_open_on_the_watching_thread_not_in_the_way_of_the_run(track, monkeypatch):
    where, go = [], t.threading.Event()

    def slow():
        where.append(t.threading.current_thread().name)
        go.wait(5)

    monkeypatch.setattr(t, "others_busy", slow)
    with t.card_warnings(None, lambda on: None):
        began = time.monotonic()
        track.run()
        assert time.monotonic() - began < 2
    go.set()
    assert set(where) == {"card-watch"}


# --- both warnings ---------------------------------------------------------------------------------------

def test_both_at_once_memory_first_and_each_goes_by_its_own_rule(track, load):
    said = []

    def writing():
        _fills(track, lambda: bool(job.gpu_warning))()
        said.append(t.run_warning(job))
        _blocks(load, lambda: bool(job.gpu_blocked))()
        said.append(t.run_warning(job))
        track.card["free"], load["share"] = FREE, 1.0                      # the program ends
        _until(lambda: not job.gpu_blocked)
        said.append(t.run_warning(job))

    track.writing = [writing]
    reg = JobRegistry()
    job = reg.create()
    reg.run(job, lambda progress: track.run())
    _until(lambda: job.status is JobStatus.DONE)
    assert said == [WARNED_7_7, f"{WARNED_7_7}; also, {t.CARD_BLOCKED}", WARNED_7_7]
    assert t.run_warning(job) == f"{WARNED_7_7}; also, {t.CARD_WAS_BLOCKED}"


def test_a_batchs_next_run_starts_without_it(track, load):
    reg = BatchRegistry()
    b = reg.create([])
    track.writing = [_blocks(load, lambda: t.run_warning(b) == t.CARD_BLOCKED), lambda: None]
    reg.run(b, track.run)
    _until(lambda: b.status is Status.DONE)
    assert t.run_warning(b) == t.CARD_WAS_BLOCKED
    load["share"] = 1.0
    reg.run(b, track.run)
    _until(lambda: b.status is Status.DONE and b.gpu_blocked is None)
    assert t.run_warning(b) is None


# --- the page's routes, the CLI and MCP -------------------------------------------------------------------

def test_the_same_fields_and_the_models_stay_loaded(api, track, load, two_stream_file, tmp_path, monkeypatch):
    freed, status = [], []
    monkeypatch.setattr(routes.api, "transcribe_track", lambda wav, **kw: track.run())
    monkeypatch.setattr(routes.api, "release_models", lambda: freed.append(1) or {"speech": True})
    shown = lambda: api.get("/api/gpu").json()["gpu_warning"] == t.CARD_BLOCKED

    def writing():
        _blocks(load, shown)()
        status.append(shown())
        load["share"] = 1.0

    track.writing = [writing, lambda: None]
    out = actions.transcribe([str(two_stream_file)], wait=True)
    assert out["gpu_warning"] == t.CARD_WAS_BLOCKED and "gpu_released_at_end" not in out
    p = actions.get_progress(out["job_id"])
    assert p["gpu_warning"] == t.CARD_WAS_BLOCKED and "gpu_released_at_end" not in p
    track.writing = [writing, lambda: None]
    b = actions.run_batch([str(two_stream_file)], out=str(tmp_path), formats=["txt"], wait=True)
    assert b["gpu_warning"] == t.CARD_WAS_BLOCKED and "gpu_released_at_end" not in b
    assert freed == [] and status == [True, True] and api.get("/api/gpu").json()["gpu_warning"] is None
