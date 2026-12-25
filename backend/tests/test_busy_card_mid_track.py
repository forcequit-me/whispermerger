"""Another program filling the graphics card while a track runs (transcribe._RunCard): the run's busy-card
warning appears then, stays to the end of the track, and the next track takes the card as it is. The
real transcribe_track runs, with a stand-in Whisper model or the stand-in engine, and the card's readings
are set by each test: no card."""

import re
import threading
import time
from functools import lru_cache

import numpy as np
import pytest
import whisperx

import actions
from app import engine_worker, engines, modelstore as ms, routes, serverlog, transcribe as t
from app.batch import BatchRegistry, Status
from app.jobs import JobCancelled, JobRegistry, JobStatus
from tests.test_actions import _until, api  # noqa: F401  (api is a fixture)
from tests.test_api import _add, client  # noqa: F401  (client is a fixture)
from tests.test_busy_card import WARNING, _card
from tests.test_card_recheck import BUSY, FREE, card  # noqa: F401  (card is a fixture)
from tests.test_engine_pipeline import _track, rig  # noqa: F401  (rig is a fixture)
from tests.test_word_timing_room import whisper  # noqa: F401  (whisper is a fixture)

LOOK_S = 0.03
WARNED_7_7 = f"{WARNING} (other programs hold 7.7 of 12.9 GB)"


def _watchers() -> int:
    return sum(th.name == "card-watch" for th in threading.enumerate())


@pytest.fixture(autouse=True)
def _quick_looks(monkeypatch):
    monkeypatch.setattr(t, "CARD_LOOK_S", LOOK_S, raising=False)
    yield
    _until(lambda: not _watchers())              # no test leaves a watching thread behind


@pytest.fixture
def log(monkeypatch):
    """The server log's entries: (message, level, run)."""
    said, real = [], serverlog.log

    def keep(source, message, level="info", *, job=None, **kw):
        said.append((message, level, job or serverlog.current_run()))
        real(source, message, level, job=job, **kw)

    monkeypatch.setattr(serverlog, "log", keep)
    return said


@pytest.fixture
def track(whisper, monkeypatch):
    """transcribe_track on Whisper with its text and word timing stood in: `writing` and `timing` run in
    their place, one per track (the last one again for any further track)."""
    _card(monkeypatch, 4000)
    steps = type("Steps", (), {"writing": [lambda: None], "timing": [lambda: None], "whisper": whisper,
                               "card": whisper.card})

    def step(todo):
        (todo.pop(0) if len(todo) > 1 else todo[0])()

    def text(pipe, audio, *a, **kw):
        steps.batch = pipe.fit_batch
        step(steps.writing)
        return {"language": "en", "segments": [{"start": 0.0, "end": 1.0, "text": "hello"}]}

    def align(segments, *a, **kw):
        step(steps.timing)
        return {"segments": [{**s, "words": []} for s in segments]}

    monkeypatch.setattr(whisperx, "load_audio", lambda p: np.zeros(16000, dtype=np.float32))
    monkeypatch.setattr(whisperx, "align", align)
    monkeypatch.setattr(t, "_transcribe_counted", text)
    monkeypatch.setattr(t, "_listen", lambda *a: {})
    monkeypatch.setattr(t, "_load_align", lru_cache(maxsize=1)(lambda language, device: (None, None)))
    monkeypatch.setattr(ms, "ensure", lambda entry: None)
    steps.run = staticmethod(lambda *a, **kw: t.transcribe_track("x.wav", model_name="tiny", language="en"))
    return steps


def _fills(steps, until=lambda: True, free=BUSY):
    """A step in which another program fills the card, and which lasts until `until()`."""
    def go():
        steps.card["free"] = free
        _until(until)
    return go


# --- during a track -----------------------------------------------------------------------------------

def test_a_program_that_starts_during_the_track_warns_and_changes_nothing_else(track, log):
    seen = []
    track.writing = [_fills(track, lambda: seen[-1:] == [WARNED_7_7])]
    with serverlog.run("run-1"), t.card_warnings(seen.append):
        track.run()
    assert seen == [None, WARNED_7_7]
    assert track.batch == 14 and track.whisper.loads == ["tiny"]       # same model, same batch
    (message, level, run), = [x for x in log if WARNING in x[0]]     # one line
    assert re.fullmatch(rf"tiny: \d+s into the run, {re.escape(WARNED_7_7)}", message)
    assert (level, run) == ("warning", "run-1")


def test_the_warning_stays_when_the_program_closes_before_the_track_ends(track):
    seen = []

    def came_and_went():
        _fills(track, lambda: seen[-1:] == [WARNED_7_7])()
        track.card["free"] = FREE
        time.sleep(LOOK_S * 5)

    track.writing = [came_and_went]
    with t.card_warnings(seen.append):
        track.run()
    assert seen == [None, WARNED_7_7]


def test_word_timing_is_watched_too(track):
    seen = []
    track.timing = [_fills(track, lambda: seen[-1:] == [WARNED_7_7])]
    with t.card_warnings(seen.append):
        track.run()
    assert seen == [None, WARNED_7_7]


def test_one_look_that_finds_the_card_busy_is_not_enough(track, monkeypatch):
    looks = []

    def free():
        looks.append(1)
        return BUSY if track.on and len(looks) % 2 else FREE            # every other look

    track.on = False
    monkeypatch.setattr(t, "_card_free_gb", free)

    def peaks():
        looks.clear()
        track.on = True
        _until(lambda: len(looks) >= 8)

    track.writing = [peaks]
    seen = []
    with t.card_warnings(seen.append):
        track.run()
    assert seen == [None]


def test_this_servers_own_memory_and_the_same_threshold(track, monkeypatch):
    """2 GB more of its own (the batches it ran, a word-timing model) is no other program's. 2 GB of another
    program's leaves a batch above half: no warning when a model is fitted, and none here."""
    looks, seen = [], []

    def looked(own_mib, free):
        def go():
            _card(monkeypatch, own_mib)
            monkeypatch.setattr(t, "_card_free_gb", lambda: looks.append(1) or free)
            looks.clear()
            _until(lambda: len(looks) >= 4)
        return go

    track.writing = [looked(6000, FREE - 2000 * 2**20 / 1e9), looked(4000, 5.4)]
    with t.card_warnings(seen.append):
        track.run()
        track.run()
    assert seen == [None, None]


@pytest.mark.parametrize("how", ["unreadable", "fails"])
def test_a_card_that_cant_be_read_gives_no_warning_and_fails_nothing(track, monkeypatch, how):
    looks, seen = [], []

    def look():
        looks.append(1)
        if how == "fails":
            raise OSError("no nvidia-smi")

    def writing():
        monkeypatch.setattr(t, "_card_free_gb", look)
        _until(lambda: len(looks) >= 4)

    track.writing = [writing]
    with t.card_warnings(seen.append):
        assert track.run()["segments"]
    assert seen == [None]


# --- the next track -----------------------------------------------------------------------------------

def test_the_next_track_keeps_the_warning_while_the_program_is_there_and_clears_it_once_gone(track):
    seen = []
    warned = lambda: seen[-1:] == [WARNED_7_7]
    track.writing = [_fills(track, warned), lambda: None, lambda: None]
    with t.card_warnings(seen.append):
        track.run()
        track.run()                                            # still there
        assert set(seen[1:]) == {WARNED_7_7}                   # never off in between
        track.card["free"] = FREE
        track.run()                                            # gone
        assert seen[-1] is None
        track.run()
    assert seen[-1] is None and track.whisper.loads == ["tiny"]


def test_a_warning_from_the_fit_clears_too_and_doesnt_come_back(track):
    track.card["free"] = BUSY
    seen = []
    with t.card_warnings(seen.append):
        track.run()
        assert seen == [WARNED_7_7]
        track.card["free"] = FREE
        track.run()
        track.run()
    assert seen == [WARNED_7_7, None, None]


def test_after_a_cleared_warning_one_busy_look_is_not_enough_again(track, monkeypatch):
    seen, looks = [], []

    def one_peak():
        def look():
            looks.append(1)
            return BUSY if len(looks) == 1 else FREE
        monkeypatch.setattr(t, "_card_free_gb", look)
        _until(lambda: len(looks) >= 4)

    track.writing = [_fills(track, lambda: seen[-1:] == [WARNED_7_7]), one_peak]
    with t.card_warnings(seen.append):
        track.run()
        track.card["free"] = FREE
        track.run()
    assert seen[-1] is None


def test_an_unreadable_card_at_the_next_track_leaves_the_answer(track, monkeypatch):
    track.card["free"] = BUSY
    seen = []
    with t.card_warnings(seen.append):
        track.run()
        monkeypatch.setattr(t, "_card_free_gb", lambda: None)
        track.run()
    assert seen == [WARNED_7_7, WARNED_7_7]


def test_tracks_shorter_than_two_looks_share_them(track, monkeypatch):
    monkeypatch.setattr(t, "CARD_LOOK_S", 0.2, raising=False)
    track.writing = [lambda: time.sleep(0.05)]
    seen = []
    with t.card_warnings(seen.append):
        track.run()
        track.card["free"] = BUSY
        for _ in range(60):
            track.run()
            if seen[-1]:
                break
    assert seen[-1] == WARNED_7_7


# --- its end -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("error", [None, JobCancelled, RuntimeError])
def test_the_watch_ends_with_the_track_however_it_ends(track, error):
    during = []

    def writing():
        during.append(_watchers())
        if error:
            raise error("x")

    track.writing = [writing]
    with t.card_warnings(lambda w: None):
        try:
            track.run()
        except (JobCancelled, RuntimeError):
            pass
        _until(lambda: not _watchers())                        # before the run ends: a pause parks here
    assert during == [1]


def test_a_look_that_hangs_holds_nobody_up_and_says_nothing_late(track, monkeypatch):
    looking, go_on, seen = threading.Event(), threading.Event(), []

    def writing():
        track.card["free"] = BUSY
        real = t._card_free_gb
        monkeypatch.setattr(t, "_card_free_gb", lambda: looking.set() or go_on.wait(10) and real())
        assert looking.wait(5)

    track.writing = [writing]
    try:
        with t.card_warnings(seen.append):
            began = time.monotonic()
            track.run()
            assert time.monotonic() - began < 2 and not t.GPU_TURN.locked()
    finally:
        go_on.set()
    _until(lambda: not _watchers())
    assert seen == [None]


def test_the_benchmark_and_code_outside_a_run_are_not_watched(whisper, monkeypatch):
    """The Benchmark loads its models itself, inside a job's GPU turn."""
    _card(monkeypatch, 4000)
    seen = []
    with t.card_warnings(seen.append), t._gpu_turn():
        t._load_model("tiny", "float16", "cuda")
        assert not _watchers()
    with t._gpu_turn():
        t._load_whisper("tiny", "float16", "cuda", word_timing=True)
        assert not _watchers()
    assert seen == []


# --- a model beside Whisper ---------------------------------------------------------------------------

def _during_the_text(monkeypatch, step):
    real = engines.EngineModel.transcribe
    monkeypatch.setattr(engines.EngineModel, "transcribe", lambda self, *a, **kw: step() or real(self, *a, **kw))


@pytest.mark.parametrize("free", [3.0, 0.5])                    # room for batch 1 of 8; no longer room for any
def test_a_program_that_starts_beside_an_engine_model_warns(rig, card, tmp_path, monkeypatch, free):
    seen = []

    def step():
        card["gb"] = free
        _until(lambda: bool(seen[-1]))

    _during_the_text(monkeypatch, step)
    with t.card_warnings(seen.append):
        _track(tmp_path, language="en")
        assert engines.loaded().batch == 8
        _track(tmp_path, language="en")
    assert seen[0] is None and seen[1].startswith(WARNING) and set(seen[1:]) == {seen[1]}
    assert rig.events.count("start worker parakeet-ultra") == 1


def test_a_model_on_the_processor_is_not_watched_and_leaves_the_runs_answer(rig, card, tmp_path, monkeypatch):
    ms.set_active_speech("speech:phonon-2.5")
    during, seen = [], []
    _during_the_text(monkeypatch, lambda: during.append((t._run_card().using, t._run_card().off_card)))
    with t.card_warnings(seen.append):
        t._run_card().tell(WARNED_7_7)              # an earlier track's: this one doesn't look at the card
        _track(tmp_path, language="en")
        assert t._run_card().shown == WARNED_7_7
    assert during == [(None, True)] and seen == [WARNED_7_7]


def test_the_language_checker_says_nothing_for_the_model_that_writes(rig, card, tmp_path, monkeypatch):
    """large-v3 only checks the language here: a card that squeezes it can have room for the engine model."""
    said = []
    monkeypatch.setattr(t, "_load_whisper", lambda *a: said.append(a[4]) or t._load_model(*a[:3]))
    seen = []
    with t.card_warnings(seen.append):
        _track(tmp_path)                                       # Auto-detect
    assert said == [False] and seen == [None]


def test_the_checkers_own_load_on_a_busy_card_says_nothing_and_its_memory_is_not_watched(whisper, monkeypatch):
    _card(monkeypatch, 4000)
    whisper.card["free"] = BUSY
    monkeypatch.setattr(ms, "ensure", lambda entry: None)
    during, seen = [], []
    monkeypatch.setattr(t, "language_probs", lambda pipe, audio: during.append((pipe.card_warning, t._run_card().using)) or {"en": 1})
    with t.card_warnings(seen.append):
        t._run_card().next_track()
        t._detect("tiny", None, "float16", "cuda", None, report=False)
        assert during == [(WARNED_7_7, None)] and seen == []
        t._detect("tiny", None, "float16", "cuda", None)       # the same model writing the track after all
    assert during[1][0] == WARNED_7_7 and seen == [WARNED_7_7]


def test_a_model_that_checked_earlier_tracks_reports_the_card_as_it_is_when_it_writes(whisper, monkeypatch):
    """The first pass checks the language of track after track silently, then writes the first Portuguese one."""
    _card(monkeypatch, 4000)
    load = lambda **kw: t._load_whisper("tiny", "float16", "cuda", word_timing=True, **kw)
    for at_load, later, said in ((BUSY, FREE, None), (FREE, BUSY, WARNED_7_7)):
        t._load_model.cache_clear()
        whisper.card["free"] = at_load
        seen = []
        with t.card_warnings(seen.append):
            for _ in range(2):
                t._run_card().next_track()
                load(report=False)
            whisper.card["free"] = later
            t._run_card().next_track()
            with t._gpu_turn():
                load(report=False)
                load()
        assert seen == [said], at_load


@pytest.mark.parametrize("language", [None, "en"])             # Auto-detect; a chosen language
@pytest.mark.parametrize("own_mib, warns", [(700, True), (11000, False)])   # who holds the rest of the card
def test_a_model_refused_for_other_programs_memory_warns_before_the_run_fails(rig, card, tmp_path, monkeypatch,
                                                                              language, own_mib, warns):
    _card(monkeypatch, own_mib)
    card["gb"] = 1.0
    reg, ended = JobRegistry(), []
    job = reg.create()
    reg.run(job, lambda progress: _track(tmp_path, language=language), on_end=lambda j: ended.append(j.gpu_warning))
    _until(lambda: job.status is JobStatus.ERROR)
    assert "needs about" in job.error and ended == [job.gpu_warning]
    assert (job.gpu_warning or "").startswith(WARNING) == warns


# --- jobs, batches, the page's routes, the CLI and MCP --------------------------------------------------

@pytest.fixture
def busy_midway(track, monkeypatch):
    """The routes run the real transcribe_track; another program fills the card during the first track, once
    the test has seen the run without a warning."""
    freed, go = [], threading.Event()
    monkeypatch.setattr(routes.api, "transcribe_track", lambda wav, **kw: track.run())
    monkeypatch.setattr(routes.api, "release_models", lambda: freed.append(1) or {"speech": True, "word_timing": True})
    shown = lambda: any(r and r.shown for r in [t._run_card()])

    def writing():
        go.wait(5)
        _fills(track, shown)()

    track.writing = [writing, lambda: None]
    track.freed, track.go = freed, go
    return track


def test_transcribe_wait_status_and_get_progress(api, busy_midway, two_stream_file, monkeypatch):
    said = []
    monkeypatch.setattr(actions, "progress_out", said.append)
    job = actions.transcribe([str(two_stream_file)])["job_id"]
    _until(lambda: busy_midway.whisper.loads and actions.get_progress(job)["status"] == "running")
    assert "gpu_warning" not in actions.get_progress(job)
    assert api.get("/api/gpu").json()["gpu_warning"] is None
    busy_midway.go.set()
    _until(lambda: actions.get_progress(job)["status"] == "done")
    p = actions.get_progress(job)
    assert p["gpu_warning"] == WARNED_7_7 and p["gpu_released_at_end"] is True and busy_midway.freed == [1]

    busy_midway.card["free"] = FREE                            # another run, with --wait
    busy_midway.writing = [_fills(busy_midway, lambda: bool(t._run_card().shown)), lambda: None]
    out = actions.transcribe([str(two_stream_file)], wait=True)
    assert out["gpu_warning"] == WARNED_7_7 and out["gpu_released_at_end"] is True


def test_status_and_the_page_have_it_while_the_run_goes_on(client, busy_midway, two_stream_file):
    ends = threading.Event()
    busy_midway.writing = [lambda: (_fills(busy_midway)(), ends.wait(5)), lambda: None]
    f = _add(client, two_stream_file)[0]
    job = client.post("/api/transcribe", json={"sources": [
        {"file_id": f["file_id"], "tracks": f["source"]["tracks"]}]}).json()["job_id"]
    try:
        _until(lambda: client.get("/api/gpu").json()["gpu_warning"] == WARNED_7_7)
        p = client.get(f"/api/progress/{job}").json()          # what the page polls
        assert p["status"] == "running" and p["gpu_warning"] == WARNED_7_7
    finally:
        ends.set()
    _until(lambda: client.get(f"/api/progress/{job}").json()["status"] == "done")


def test_run_batch_and_get_batch(api, busy_midway, two_stream_file, tmp_path):
    busy_midway.go.set()
    b = actions.run_batch([str(two_stream_file)], out=str(tmp_path), formats=["txt"], wait=True)
    assert b["status"] == "done" and b["gpu_warning"] == WARNED_7_7 and b["gpu_released_at_end"]
    assert busy_midway.freed == [1]


def test_label_track(client, busy_midway, two_stream_file):
    busy_midway.go.set()
    file_id = _add(client, two_stream_file)[0]["file_id"]
    job = client.post("/api/diarize", json={"file_id": file_id, "speakers": {"A": [[0.0, 1.0]]}}).json()["job_id"]
    _until(lambda: client.get(f"/api/progress/{job}").json()["status"] in ("done", "error"))
    p = client.get(f"/api/progress/{job}").json()
    assert p["status"] == "done" and p["gpu_warning"] == WARNED_7_7 and p["gpu_released_at_end"]


def test_a_batch_whose_program_has_gone_by_its_last_track_ends_without_the_warning(track):
    reg = BatchRegistry()
    b = reg.create([])
    ended = []
    b.on_end = lambda x: ended.append(x.gpu_warning)
    track.writing = [_fills(track, lambda: bool(b.gpu_warning)), lambda: None]

    def work():
        track.run()
        track.card["free"] = FREE
        track.run()

    reg.run(b, work)
    _until(lambda: b.status is Status.DONE)
    assert ended == [None]


def test_a_canceled_job_keeps_it_and_hands_the_card_back(track):
    reg, ended = JobRegistry(), []
    job = reg.create()

    def writing():
        _fills(track, lambda: bool(job.gpu_warning))()
        raise JobCancelled()

    track.writing = [writing]
    reg.run(job, lambda progress: track.run(), on_end=lambda j: ended.append(j.gpu_warning))
    _until(lambda: job.status is JobStatus.CANCELED)
    assert ended == [WARNED_7_7] and job.gpu_warning == WARNED_7_7
