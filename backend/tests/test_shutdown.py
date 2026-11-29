"""Shutdown: from its answer on, the server takes no more requests. A job sent in the moment before
the process exits is refused instead of accepted and then lost, and status reads the server as
stopped at once. The exit itself is held back here, so the test process stays up."""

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
