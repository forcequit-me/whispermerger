"""Ctrl+C while a CLI command waits for its run: the run carries on on the server, and the CLI
says so on stderr with the run's id and the commands to follow, cancel or finish it; stdout stays
empty and the exit code is 130. No server and no GPU: the in-process app of test_actions."""

import json

import pytest

from tests.test_actions import _held, _until, actions, api, cli  # noqa: F401  (api is a fixture)

JSON = {"plain": ([], []), "json before": (["--json"], []), "json after": ([], ["--json"])}


def _interrupt_the_wait(monkeypatch):
    """The waiting loops sleep between looks at the run: Ctrl+C lands there."""
    def sleep(_s):
        raise KeyboardInterrupt
    monkeypatch.setattr(actions.time, "sleep", sleep)


def _run(argv, place, capsys):
    before, after = JSON[place]
    code = cli.main([*before, *argv, *after])
    out, err = capsys.readouterr()
    return code, out, err


@pytest.mark.parametrize("place", JSON)
def test_transcribe_wait_says_the_job_keeps_running(api, two_stream_file, audio_extracted_up_front, monkeypatch,
                                                    capsys, place):
    gate = _held(monkeypatch)
    _interrupt_the_wait(monkeypatch)
    code, out, err = _run(["transcribe", str(two_stream_file), "--wait"], place, capsys)
    job = actions.started
    assert (code, out) == (130, "")
    assert err.splitlines()[-3:] == [
        f"Stopped waiting, but job {job} is still running on the server.",
        f"Follow it with: whispermerger get-progress {job}    Cancel it with: whispermerger cancel {job}",
        f"Once it is done, read it with: whispermerger get-transcript {job}"]
    assert api.get(f"/api/progress/{job}").json()["status"] in ("queued", "running")   # not canceled
    gate.set()
    _until(lambda: api.get(f"/api/progress/{job}").json()["status"] == "done")
    monkeypatch.setattr(actions.time, "sleep", lambda s: None)
    assert cli.main(["--json", "get-transcript", job]) == 0                            # as printed
    assert json.loads(capsys.readouterr().out)["lines"][0]["text"] == "hello"


def test_transcribe_out_says_the_files_were_not_written(api, two_stream_file, audio_extracted_up_front, tmp_path,
                                                       monkeypatch, capsys):
    gate = _held(monkeypatch)
    _interrupt_the_wait(monkeypatch)
    subs = tmp_path / "my subs"
    code, out, err = _run(["transcribe", str(two_stream_file), "--out", str(subs), "--formats", "srt,txt"],
                          "plain", capsys)
    job = actions.started
    assert (code, out) == (130, "")
    assert err.splitlines()[-3:] == [
        f"Stopped waiting, but job {job} is still running on the server; its transcript files were not written.",
        f"Follow it with: whispermerger get-progress {job}    Cancel it with: whispermerger cancel {job}",
        f'Once it is done, write them with: whispermerger export {job} --out "{subs}" --formats srt,txt']
    assert not subs.exists()
    gate.set()
    _until(lambda: api.get(f"/api/progress/{job}").json()["status"] == "done")
    assert cli.main(["export", job, "--out", str(subs), "--formats", "srt,txt"]) == 0  # as printed
    assert sorted(p.suffix for p in subs.iterdir()) == [".srt", ".txt"]


@pytest.mark.parametrize("place", JSON)
def test_run_batch_wait_says_the_batch_keeps_running(api, two_stream_file, audio_extracted_up_front, monkeypatch,
                                                    capsys, place):
    gate = _held(monkeypatch)
    _interrupt_the_wait(monkeypatch)
    code, out, err = _run(["run-batch", str(two_stream_file), "--wait"], place, capsys)
    batch = actions.started
    assert (code, out) == (130, "")
    assert err.splitlines()[-2:] == [
        f"Stopped waiting, but batch {batch} is still running on the server; it writes each transcript as its file finishes.",
        f"Follow it with: whispermerger get-batch {batch}    Cancel it with: whispermerger cancel {batch}"]
    assert api.get(f"/api/batch/{batch}").json()["status"] not in ("done", "canceled")
    assert cli.main(["cancel", batch]) == 0                                            # as printed
    gate.set()
    _until(lambda: api.get(f"/api/batch/{batch}").json()["status"] == "canceled")


@pytest.mark.parametrize("place", JSON)
def test_run_benchmark_wait_says_the_benchmark_keeps_running(monkeypatch, capsys, place):
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    monkeypatch.setattr(actions, "_request", lambda method, path, body=None, **kw:
                        {"job_id": "b123"} if path == "/api/benchmark" else
                        {"status": "running", "progress": 0.1, "message": "timing tiny"})
    _interrupt_the_wait(monkeypatch)
    code, out, err = _run(["run-benchmark", "--wait"], place, capsys)
    assert (code, out) == (130, "")
    assert err.splitlines()[-3:] == [
        "Stopped waiting, but benchmark b123 is still running on the server.",
        "Follow it with: whispermerger get-progress b123    Cancel it with: whispermerger cancel b123",
        "Once it is done, read the results with: whispermerger get-benchmark b123"]


@pytest.mark.parametrize("place", JSON)
def test_ctrl_c_before_the_run_was_sent_says_nothing_started(api, two_stream_file, monkeypatch, capsys, place):
    """While the files are being registered (or the server is starting): nothing was sent yet."""
    def register(_paths):
        raise KeyboardInterrupt
    monkeypatch.setattr(actions, "_register", register)
    for argv in (["transcribe", str(two_stream_file), "--wait"], ["run-batch", str(two_stream_file), "--wait"]):
        code, out, err = _run(argv, place, capsys)
        assert (code, out, err) == (130, "", "Stopped before anything was started on the server.\n")
    assert api.get("/api/status").status_code in (200, 404)                            # nothing to look at


@pytest.mark.parametrize("place", JSON)
def test_ctrl_c_while_the_run_is_being_sent_says_it_may_be_running(monkeypatch, capsys, place):
    def request(method, path, body=None, **kw):
        raise KeyboardInterrupt                      # the start request is out, no answer yet
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    monkeypatch.setattr(actions, "_request", request)
    code, out, err = _run(["run-benchmark", "--wait"], place, capsys)
    assert (code, out) == (130, "")
    assert err == ("Stopped while the server was being asked to start the run, so it may be running: "
                   "whispermerger status lists what is.\n")


@pytest.mark.parametrize("argv", [["transcribe", "a.mov"], ["run-batch", "a.mov"], ["run-benchmark"],
                                  ["cache-stats"], ["get-progress", "x"]])
def test_ctrl_c_on_a_command_that_does_not_wait_prints_nothing(argv, monkeypatch, capsys):
    """As before: exit code 130 and not a word, on stdout or stderr."""
    def request(method, path, body=None, **kw):
        raise KeyboardInterrupt
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "_register", lambda paths: request(None, None))
    for place in JSON:
        assert _run(argv, place, capsys) == (130, "", "")
