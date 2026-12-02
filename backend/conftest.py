"""Shared test fixtures. Lives at backend/ so `app` imports resolve when running pytest
from the backend directory."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))  # ensure `app` is importable
# app.main wipes its upload dir on import; give tests their own so a running app keeps its files
os.environ.setdefault("WM_UPLOAD_DIR", tempfile.mkdtemp(prefix="wm_test_uploads_"))
# ...and clears the app's left-over folders in the temp folder: tests (and servers they start) get a
# temp folder of their own, so a test run never touches the folders of the servers on this machine
_TEMP = Path(tempfile.gettempdir()) / "wm_test_temp"
_TEMP.mkdir(exist_ok=True)
tempfile.tempdir = os.environ["TEMP"] = os.environ["TMP"] = str(_TEMP)


@pytest.fixture(autouse=True)
def _own_settings(tmp_path_factory, monkeypatch):
    """Each test remembers settings, the Benchmark's own recording and its history in a folder of its
    own, so a test never reads or changes those of the app on this machine."""
    from app import modelstore
    monkeypatch.setattr(modelstore, "SETTINGS_FILE", tmp_path_factory.mktemp("settings") / "settings.json")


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
