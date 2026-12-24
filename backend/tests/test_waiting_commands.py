"""A command that waits for its run never starts the server: when the server is stopped meanwhile, the command
says so in one sentence and fails. And what `run-batch --wait` exits with. The server here answers from a script."""

import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402

RUNNING = {"status": "running", "progress": 0.5, "step_end": 1.0, "message": "transcribing", "elapsed": 3.0, "error": None}
SAID = "error: the WhisperMerger server was stopped before this command had its result"
COMMANDS = {"transcribe": ["transcribe", "a.mkv", "--wait"], "run-batch": ["run-batch", "a.mkv", "--wait"],
            "run-benchmark": ["run-benchmark", "--wait"]}


class Server:
    """Its runs are lost when it stops, and ensure_server starts it again without them."""

    def __init__(self):
        self.up, self.runs, self.starts, self.stopped = True, {}, 0, None
        self.job, self.batch = [RUNNING], [_batch("running")]           # what each look at the run gives; the last one stays

    def stop(self, how):
        self.up, self.runs, self.stopped = how == "started again", {}, how

    def ensure(self):
        if not self.up:
            self.starts, self.up = self.starts + 1, True

    def request(self, method, path, body=None, **_kw):
        if not self.up:
            raise {"refused": urllib.error.URLError(ConnectionRefusedError(10061, "refused")),
                   "cut off": ConnectionResetError(10054, "reset"),
                   "closing": actions.ActionError("503: the server is shutting down")}[self.stopped]
        if path == "/api/add-path":
            return [{"file_id": "f", "source": {"filename": "a.mkv", "tracks": [{"track_index": 0, "speaker": "Ana"}]}}]
        if method == "POST":
            kind = "batch_id" if path == "/api/batch" else "job_id"
            self.runs = {"r": self.batch if kind == "batch_id" else self.job}
            return {kind: "r"}
        looks = self.runs.get(path.rsplit("/", 1)[-1])
        if looks is None:
            raise actions.ActionError("404: unknown batch" if "/batch/" in path else "404: unknown job")
        return looks.pop(0) if len(looks) > 1 else looks[0]


def _batch(status, *files):
    rows = [{"name": f"{k}.mkv", "status": s, "progress": 1.0, "message": s} for k, s in enumerate(files)]
    return {"status": status, "progress": 0.5, "step_end": 1.0, "paused": False,
            "projects": [{"name": "Batch", "sources": 1, "status": status, "progress": 0.5, "step_end": 1.0, "message": "", "files": rows}]}


@pytest.fixture
def server(monkeypatch, tmp_path):
    s = Server()
    (tmp_path / "a.mkv").touch()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(actions, "ensure_server", s.ensure)
    monkeypatch.setattr(actions, "_request", s.request)
    monkeypatch.setattr(actions, "_listening", lambda *_: False)
    monkeypatch.setattr(actions.time, "sleep", lambda _s: None)
    return s


@pytest.mark.parametrize("how", ["refused", "cut off", "closing", "started again"])
@pytest.mark.parametrize("command", COMMANDS)
def test_a_server_stopped_while_a_command_waits_is_not_started_again(server, monkeypatch, capsys, command, how):
    monkeypatch.setattr(actions.time, "sleep", lambda _s: server.stop(how))          # it stops between two looks
    code = cli.main([*COMMANDS[command], "--json"])
    out, err = capsys.readouterr()
    assert (code, out, err.splitlines()[-1], server.starts) == (1, "", SAID, 0)
    assert not server.up or how == "started again"


@pytest.mark.parametrize("argv", [["transcribe", "a.mkv", "--out", "subs"], ["run-benchmark", "--wait"]])
def test_nor_when_it_stops_between_the_end_and_the_result(server, monkeypatch, capsys, argv):
    server.job = [{**RUNNING, "status": "done", "progress": 1.0}]
    wait = actions._wait_job
    monkeypatch.setattr(actions, "_wait_job", lambda job: (wait(job), server.stop("refused"))[0])
    assert cli.main(argv) == 1
    assert (capsys.readouterr().err.splitlines()[-1], server.starts) == (SAID, 0)


def test_the_next_command_starts_it_as_before(server, monkeypatch, capsys):
    monkeypatch.setattr(actions.time, "sleep", lambda _s: server.stop("refused"))
    assert cli.main(COMMANDS["run-batch"]) == 1
    assert cli.main(["transcribe", "a.mkv"]) == 0 and server.starts == 1


def test_a_server_slow_to_answer_is_not_called_stopped(server, monkeypatch):
    slow = urllib.error.URLError(TimeoutError("timed out"))

    def request(method, path, body=None, **kw):
        if method == "GET":
            raise slow
        return server.request(method, path, body, **kw)
    monkeypatch.setattr(actions, "_request", request)
    with pytest.raises(urllib.error.URLError) as e:
        actions.transcribe(["a.mkv"], wait=True)
    assert e.value is slow


@pytest.mark.parametrize("status, files, code", [
    ("done", ["error", "error"], 1), ("canceled", ["error", "canceled"], 1),
    ("done", ["error", "done"], 0), ("done", ["done"], 0), ("canceled", ["canceled"], 0)])
def test_run_batch_wait_fails_when_nothing_was_done_and_a_file_failed(server, capsys, status, files, code):
    server.batch = [_batch("running"), _batch(status, *files)]
    assert cli.main([*COMMANDS["run-batch"], "--json"]) == code
    out = json.loads(capsys.readouterr().out)
    server.runs = {"r": [_batch(status, *files)]}
    assert cli.main(["get-batch", "r", "--json"]) == 0                    # reading a batch didn't fail
    assert json.loads(capsys.readouterr().out) == out                     # and what is printed is the same


def test_a_batch_that_has_not_ended_exits_with_0(server, capsys):
    asks = {"kind": "align_model", "file": "1.mkv"}
    server.batch = [{**_batch("running", "error", "running"), "question": asks}]
    assert cli.main([*COMMANDS["run-batch"], "--json"]) == 0 and json.loads(capsys.readouterr().out)["question"] == asks
    assert cli.main(["run-batch", "a.mkv", "--json"]) == 0                # started, not waited for


@pytest.mark.parametrize("status, said", [("error", "job error: no speech"), ("canceled", "job canceled: canceled")])
def test_transcribe_wait_exits_with_1_for_a_failed_and_a_canceled_run(server, capsys, status, said):
    server.job = [RUNNING, {**RUNNING, "status": status, "message": status, "error": "no speech" if status == "error" else None}]
    assert cli.main(COMMANDS["transcribe"]) == 1 and capsys.readouterr().err.splitlines()[-1] == f"error: {said}"
