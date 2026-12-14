"""A model kept loaded from an earlier run checks its batch against the card at the start of each run
(transcribe.card_moved): squeezed before and room now, it loads again at the full batch and the
busy-card warning clears; room before and another program holding the card now, it loads again at the
smaller batch and warns; nothing changed, it stays. Whisper and the models beside Whisper alike, and
for jobs (Transcribe & Merge, Label Track, the CLI and MCP) and batches. No card: Whisper is a stand-in
object, the worker runs the stand-in engine, and the card's readings are set by each test."""

import pytest

from app import engine_worker, engines, transcribe as t
from app.batch import BatchRegistry, Status
from app.jobs import JobRegistry, JobStatus
from tests.test_actions import _until
from tests.test_busy_card import WARNING, _card
from tests.test_engine_pipeline import _track, rig  # noqa: F401  (rig is a fixture)
from tests.test_word_timing_room import whisper  # noqa: F401  (whisper is a fixture)

BUSY, FREE = 1.0, 7.32          # large-v3 loaded, LM Studio holding 7.7 GB: batch 1; a free card: batch 14


def _run(fn, *a, **kw):
    """`fn` as one run (a job's or a batch's card_warnings), with what it reported to the run."""
    seen = []
    with t.card_warnings(seen.append):
        out = fn(*a, **kw)
    return out, seen


def _whisper_run():
    return _run(t._load_whisper, "tiny", "float16", "cuda", word_timing=True)


# --- Whisper ----------------------------------------------------------------------------------------

def test_whisper_squeezed_then_room_loads_again_at_the_full_batch(whisper, monkeypatch):
    _card(monkeypatch, 4000)
    whisper.card["free"] = BUSY
    pipe, seen = _whisper_run()
    assert pipe.fit_batch == 1 and seen[-1].startswith(WARNING)
    whisper.card["free"] = FREE                                  # the other program let go of the card
    again, seen = _whisper_run()
    assert again is not pipe and again.fit_batch == 14 and seen == [None]
    assert whisper.loads == ["tiny", "tiny"]


def test_whisper_room_then_squeezed_loads_again_at_the_smaller_batch(whisper, monkeypatch):
    _card(monkeypatch, 4000)
    pipe, seen = _whisper_run()
    assert pipe.fit_batch == 14 and seen == [None]
    whisper.card["free"] = BUSY                                  # another program took the card meanwhile
    again, seen = _whisper_run()
    assert again is not pipe and again.fit_batch == 1 and seen[-1].startswith(WARNING)
    assert whisper.loads == ["tiny", "tiny"]


def test_whisper_unchanged_card_keeps_the_model(whisper, monkeypatch):
    _card(monkeypatch, 4000)
    for free in (FREE, BUSY):
        whisper.card["free"] = free
        t._load_model.cache_clear()
        whisper.loads.clear()
        pipe, first = _whisper_run()
        again, seen = _whisper_run()
        assert again is pipe and seen == first and whisper.loads == ["tiny"], free


def test_whisper_own_memory_growing_is_not_another_program(whisper, monkeypatch):
    """CTranslate2 keeps the working memory of the batches it ran: the server's own, not a squeeze."""
    _card(monkeypatch, 4000)
    pipe, _ = _whisper_run()
    _card(monkeypatch, 6000)
    whisper.card["free"] = FREE - 2000 * 2**20 / 1e9
    again, seen = _whisper_run()
    assert again is pipe and seen == [None] and whisper.loads == ["tiny"]


def test_whisper_smaller_fit_loads_again_and_a_bigger_one_alone_does_not(whisper, monkeypatch):
    _card(monkeypatch, 4000)
    pipe, _ = _whisper_run()                                     # 14
    whisper.card["free"] = FREE + 0.4                            # would fit 15: not worth a load
    assert _whisper_run()[0] is pipe
    whisper.card["free"] = FREE - 0.4                            # fits 13 only: would spill at 14
    again, seen = _whisper_run()
    assert again is not pipe and again.fit_batch == 13 and seen == [None]


def test_whisper_checks_once_per_run_and_never_outside_one(whisper, monkeypatch):
    _card(monkeypatch, 4000)
    seen = []
    with t.card_warnings(seen.append):
        pipe = t._load_whisper("tiny", "float16", "cuda", word_timing=True)
        whisper.card["free"] = BUSY                              # mid-run: the next run's start sees it
        assert t._load_whisper("tiny", "float16", "cuda", word_timing=True) is pipe
    assert t._load_whisper("tiny", "float16", "cuda", word_timing=True) is pipe   # no run: no check
    assert _whisper_run()[0] is not pipe


def test_whisper_unknown_card_keeps_the_model(whisper, monkeypatch):
    _card(monkeypatch, 4000)
    pipe, _ = _whisper_run()
    monkeypatch.setattr(t, "_own_gpu_mb", lambda: None)
    whisper.card["free"] = BUSY
    assert _whisper_run()[0] is pipe


# --- through a job and a batch ------------------------------------------------------------------------

def test_each_job_checks_at_its_start(whisper, monkeypatch):
    """Transcribe & Merge, Label Track and the CLI's and MCP's runs are jobs."""
    _card(monkeypatch, 4000)
    reg = JobRegistry()
    whisper.card["free"] = BUSY

    def job():
        j = reg.create()
        reg.run(j, lambda progress: t._load_whisper("tiny", "float16", "cuda", word_timing=True) and None)
        _until(lambda: j.status is JobStatus.DONE)
        return j

    assert job().gpu_warning.startswith(WARNING)
    whisper.card["free"] = FREE
    assert job().gpu_warning is None and whisper.loads == ["tiny", "tiny"]
    assert job().gpu_warning is None and whisper.loads == ["tiny", "tiny"]


def test_each_batch_run_checks_at_its_start(whisper, monkeypatch):
    _card(monkeypatch, 4000)
    reg = BatchRegistry()
    b = reg.create([])

    def work():
        for _ in range(2):                                       # two files: one check, at the start
            t._load_whisper("tiny", "float16", "cuda", word_timing=True)

    reg.run(b, work)
    _until(lambda: b.status is Status.DONE)
    assert b.gpu_warning is None
    whisper.card["free"] = BUSY
    reg.run(b, work)                                             # a retry is a new run
    _until(lambda: b.status is Status.DONE and len(whisper.loads) == 2)
    assert b.gpu_warning.startswith(WARNING) and whisper.loads == ["tiny", "tiny"]


# --- a model beside Whisper ---------------------------------------------------------------------------

@pytest.fixture
def card(rig, monkeypatch):
    """The card as the engine's fit and the check read it; the worker holds no graphics memory."""
    _card(monkeypatch, 700)
    free = {"gb": 12.0}
    monkeypatch.setattr(engines, "_card_free_gb", lambda: free["gb"])
    monkeypatch.setattr(t, "_card_free_gb", lambda: free["gb"])
    monkeypatch.setattr(engine_worker, "process_gpu_mib", lambda pid: {"dedicated_mib": 0, "shared_mib": 0})
    return free


def _engine_run(tmp_path):
    return _run(_track, tmp_path, language="en")[1]


def test_engine_squeezed_then_room_starts_again_at_batch_8(rig, card, tmp_path):
    card["gb"] = 3.0
    assert _engine_run(tmp_path)[-1].startswith(WARNING) and engines.loaded().batch == 1
    card["gb"] = 12.0
    assert _engine_run(tmp_path) == [None] and engines.loaded().batch == 8
    assert rig.events.count("start worker parakeet-ultra") == 2


def test_engine_room_then_squeezed_starts_again_at_the_smaller_batch(rig, card, tmp_path):
    assert _engine_run(tmp_path) == [None] and engines.loaded().batch == 8
    card["gb"] = 3.0
    assert _engine_run(tmp_path)[-1].startswith(WARNING) and engines.loaded().batch == 1
    assert rig.events.count("start worker parakeet-ultra") == 2


def test_engine_unchanged_card_keeps_the_worker(rig, card, tmp_path):
    for free in (12.0, 3.0):
        card["gb"] = free
        first = _engine_run(tmp_path)
        model = engines.loaded()
        assert _engine_run(tmp_path) == first and engines.loaded() is model, free


def test_engine_that_no_longer_fits_is_refused_as_a_fresh_load_would_be(rig, card, tmp_path):
    _engine_run(tmp_path)
    card["gb"] = 1.0
    with pytest.raises(engines.EngineMemoryError, match="needs about"):
        _engine_run(tmp_path)
