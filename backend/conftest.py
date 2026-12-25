"""Shared test fixtures. Lives at backend/ so `app` imports resolve when running pytest
from the backend directory."""

import functools
import subprocess
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))  # ensure `app` is importable

# Every file a test run writes goes in .test-tmp in the checkout, never in the system temp folder: see
# wm_test_scratch, which pytest.ini loads before this file (pytest's capture files open before it).
import wm_test_scratch  # noqa: E402,F401

# The server answers only under this machine's own names (main.OwnPageOnly), not TestClient's "testserver".
TestClient.__init__ = functools.partialmethod(TestClient.__init__, base_url="http://localhost")


@pytest.fixture(autouse=True)
def _own_settings(tmp_path_factory, monkeypatch):
    """Each test remembers settings, the Benchmark's own recording and its history in a folder of its
    own, so a test never reads or changes those of the app on this machine."""
    from app import modelstore
    monkeypatch.setattr(modelstore, "SETTINGS_FILE", tmp_path_factory.mktemp("settings") / "settings.json")


@pytest.fixture(autouse=True)
def _own_uploads(tmp_path_factory, monkeypatch):
    """Each test's app keeps the page's files (Label Track's audio, previews) in a folder of its own: an app
    that starts leaves those of a process that still runs, and all tests of a run share one process."""
    monkeypatch.setenv("WM_UPLOAD_DIR", str(tmp_path_factory.mktemp("uploads")))


@pytest.fixture(autouse=True)
def _no_card_size(monkeypatch):
    """No test reads the real card's size, so no test gets a busy-card warning by the machine it runs
    on (transcribe.busy_card_warning gives none when the size is unknown); a test that wants one sets it."""
    from app import transcribe
    monkeypatch.setattr(transcribe, "_card_total_gb", lambda: None)


@pytest.fixture(autouse=True)
def _no_card_load(monkeypatch):
    """No test reads what other programs really do on this machine's card (app.card_load)."""
    from app import card_load
    monkeypatch.setattr(card_load, "_read", lambda: [])


@pytest.fixture(autouse=True)
def _no_real_speech_model(monkeypatch):
    """No test loads a real speech model: not Whisper's or a word-timing model (whisperx.load_model,
    load_align_model; a test that needs one puts its own stand-in over this) and not one beside Whisper in a real engine (transcribe.cpp
    or Phonon; the tests use tests/standin_engine.py). Which models are downloaded differs between
    machines: a test that reached a real one would load it onto the graphics card (or download it)
    where it is downloaded, and pass by luck where it isn't. The load is refused before the card is
    asked for its free memory or a worker starts, and the test fails, naming the model."""
    import whisperx
    from app import engine_worker, engines
    tried = []
    load = engines.EngineModel.load

    def guarded(self, *a, **k):
        if self.engine in engine_worker.ENGINES:
            tried.append(self.key)
            raise engines.EngineError(f"a test tried to load the real speech model {self.key}")
        return load(self, *a, **k)

    def whisper(name=None, *a, **k):
        name = name or f"word timing ({k.get('language_code')})"
        tried.append(name)
        raise RuntimeError(f"a test tried to load the real speech model {name}")

    monkeypatch.setattr(engines.EngineModel, "load", guarded)
    monkeypatch.setattr(whisperx, "load_model", whisper)
    monkeypatch.setattr(whisperx, "load_align_model", whisper)
    yield
    assert not tried, f"a test tried to load the real speech model: {', '.join(tried)}"


@pytest.fixture(scope="session")
def two_stream_file(tmp_path_factory) -> Path:
    """A 2-second .mkv with two audio streams (no video) — an OBS-like multi-track input."""
    out = tmp_path_factory.mktemp("media") / "two_stream.mkv"
    subprocess.run(
        ["ffmpeg", "-y",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
         "-map", "0:a", "-map", "1:a",
         "-c:a", "pcm_s16le", str(out)],
        check=True, capture_output=True,
    )
    return out


@pytest.fixture
def audio_extracted_up_front(two_stream_file, tmp_path, monkeypatch):
    """Runs started in the test extract two_stream_file's tracks by copying wavs the real
    extract_tracks made once, before the test starts. An ffmpeg process mid-run can take seconds
    on a busy machine; a test that waits a fixed time for the run to get somewhere would be timing
    that, not what it checks."""
    import shutil
    from app import pipeline
    from app.extract import extract_tracks
    made = extract_tracks(two_stream_file, [0, 1], tmp_path / "extracted_up_front")

    def copy(src, indices, dest, stop=None):
        assert Path(src) == two_stream_file
        return {ti: Path(shutil.copy(made[ti], Path(dest) / f"track_{ti}.wav")) for ti in indices}

    monkeypatch.setattr(pipeline, "extract_tracks", copy)
