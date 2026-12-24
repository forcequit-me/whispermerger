"""Shutdown: from its answer on, the server takes no more requests. A job sent in the moment before
the process exits is refused instead of accepted and then lost, and status reads the server as
stopped at once. The exit itself is held back here, so the test process stays up."""

import os
import threading
import types

import pytest

from app import routes
from tests.test_actions import actions, api  # noqa: F401  (api: fixture)


def test_after_shutdown_every_request_is_refused_and_status_says_stopped(api, monkeypatch, two_stream_file):
    exits = []
    monkeypatch.setattr(routes.api, "threading", types.SimpleNamespace(
        Thread=lambda target, daemon: types.SimpleNamespace(start=lambda: exits.append(target))))
    assert actions.status()["running"] is True

    assert actions.shutdown() == {"stopped": True}
    assert len(exits) == 1                                  # the exit is on its way
    assert actions.status() == {"running": False, "url": actions.BASE}
    with pytest.raises(actions.ActionError, match="503: the server is shutting down"):
        actions.transcribe([str(two_stream_file)])
    for method, path, body in [("POST", "/api/add-path", {"paths": [str(two_stream_file)]}),
                               ("GET", "/api/cache/stats", None), ("GET", "/api/gpu", None),
                               ("POST", "/api/shutdown", None)]:
        r = api.request(method, path, json=body)
        assert (r.status_code, r.json()["detail"]) == (503, "the server is shutting down")
    assert actions.shutdown() == {"running": False}         # a second one finds it stopped
    assert len(exits) == 1


@pytest.mark.parametrize("fault", ["a part another program holds", "an ffmpeg that doesn't end", "the log"])
def test_the_server_exits_whatever_goes_wrong_on_the_way(api, monkeypatch, fault):
    """Seen in review: a part of the audio another program held open couldn't be deleted, the exit stopped
    on that error, and the server stayed up refusing everything."""
    if fault == "an ffmpeg that doesn't end":
        real = threading.Thread.join
        monkeypatch.setattr(threading.Thread, "join", lambda self, timeout=None: real(self, 0.05 if timeout else None))

    def stop():
        if fault == "a part another program holds":
            raise PermissionError(13, "in use by another process", "track_0.wav")
        if fault == "an ffmpeg that doesn't end":
            never.wait(20)

    def ended():
        if fault == "the log":
            raise OSError("no log")

    never, exits, exited = threading.Event(), [], threading.Event()
    monkeypatch.setattr(threading, "excepthook", lambda args: None)      # the log's own, in the app
    monkeypatch.setattr(routes.api, "stop_extractions", stop)
    monkeypatch.setattr(routes.api.serverlog, "ended", ended)
    monkeypatch.setattr(os, "_exit", lambda code: (exits.append(code), exited.set()))
    try:
        assert actions.shutdown() == {"stopped": True}
        assert exited.wait(5) and exits == [0]
    finally:
        never.set()
