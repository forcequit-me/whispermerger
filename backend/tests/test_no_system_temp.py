"""A test run writes nothing in the system temp folder: all its scratch goes in .test-tmp in the checkout
(see wm_test_scratch.py), which the run removes when it ends, passed or failed, and which the next run removes
when a run that was stopped hard left it.

Checked on a test session of its own: the probe below, collected only when WM_SCRATCH_PROBE is set,
started with a stand-in system temp folder that must stay empty while the session runs and after it ends.
No GPU."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]

if os.environ.get("WM_SCRATCH_PROBE"):
    def test_scratch_probe(tmp_path, tmp_path_factory):
        from app.leftovers import make_dir          # a run's folder in the app's working folder
        scratch = Path(os.environ["WM_TEST_TMP"]).resolve()
        assert not (scratch / "left").exists(), "the folder an earlier run left is still there"
        # while the session runs: pytest's capture files are open now and gone once it ends
        assert list(Path(os.environ["WM_SYSTEM_TEMP"]).iterdir()) == []
        made = [tmp_path / "a.txt", tmp_path_factory.mktemp("more") / "b.txt",
                Path(tempfile.mkdtemp(prefix="wm_probe_")) / "c.txt", make_dir("wm_pipe_") / "d.txt"]
        for path in made:
            path.write_text("x")
        handle, name = tempfile.mkstemp()
        os.close(handle)
        made.append(Path(name))
        child = subprocess.run(
            [sys.executable, "-c", "import os, tempfile; print(tempfile.mkstemp()[1]); print(os.environ['TEMP'])"],
            capture_output=True, text=True, check=True)
        made += map(Path, child.stdout.splitlines())
        for path in made:
            assert scratch in path.resolve().parents, path
        if os.environ["WM_SCRATCH_PROBE"] == "fail":
            pytest.fail("this test fails on purpose")
        # a program that outlives its test, with a file in the scratch folder still open
        held = subprocess.Popen(
            [sys.executable, "-c", "import sys, time; f = open(sys.argv[1], 'w'); print('open', flush=True); time.sleep(30)",
             str(tmp_path / "held.txt")], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        assert held.stdout.readline().strip() == "open"


@pytest.mark.parametrize("probe", ["pass", "fail"])
def test_a_test_run_writes_nothing_in_the_system_temp_folder(tmp_path, probe):
    system_temp, scratch = tmp_path / "system-temp", tmp_path / ".test-tmp"
    system_temp.mkdir()
    (scratch / "left").mkdir(parents=True)                # as a run that was stopped hard leaves it
    (scratch / "left" / "old.txt").write_text("x")
    env = {**os.environ, "TEMP": str(system_temp), "TMP": str(system_temp), "TMPDIR": str(system_temp),
           "WM_TEST_TMP": str(scratch), "WM_SCRATCH_PROBE": probe, "WM_SYSTEM_TEMP": str(system_temp)}
    env.pop("WM_UPLOAD_DIR")
    env.pop("WM_WORK_DIR")
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                          "tests/test_no_system_temp.py::test_scratch_probe"],
                         cwd=str(BACKEND), env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         timeout=120)
    out = run.stdout + run.stderr
    assert run.returncode == (0 if probe == "pass" else 1), out
    assert ("1 passed" if probe == "pass" else "1 failed") in run.stdout, out
    assert list(system_temp.iterdir()) == [], out
    assert not scratch.exists(), out
    assert "warning" not in run.stderr, out
