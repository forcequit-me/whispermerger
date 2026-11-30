"""A model download on its own counts as busy in status (shutdown would cut it off), without
changing what gpu_busy and busy_with mean: a download uses no GPU, so release-gpu goes ahead
during one and the download carries on. Downloads are set on the download manager's own records,
as its threads set them; nothing is fetched."""

import json

import pytest

from app import modelstore
from tests.test_actions import _mcp, actions, api, cli  # noqa: F401  (api: fixture)
from tests.test_pause_gpu_turn import rig  # noqa: F401  (rig: fixture)
from tests.test_release_gpu import _job, _load, memory  # noqa: F401  (memory: fixture)


@pytest.fixture
def downloads(monkeypatch):
    mgr = modelstore.DownloadManager()
    monkeypatch.setattr(modelstore, "downloads", mgr)

    def add(model_id, status, done=0, total=0):
        d = mgr.downloads[model_id] = modelstore.Download(model_id, status=status, done=done, total=total)
        return d
    return add


def test_a_lone_download_is_busy_but_not_gpu_busy(api, downloads, capsys):
    downloads("whisper:tiny", "downloading", done=31_200_000, total=78_000_000)
    downloads("align:nl", "queued")
    downloads("whisper:base", "done")                       # finished, canceled or failed: not listed
    downloads("whisper:small", "canceled")
    downloads("align:pt", "error")
    s = actions.status()
    assert (s["running"], s["busy"], s["gpu_busy"], s["busy_with"]) == (True, True, False, [])
    assert s["downloading"] == [{"model": "whisper:tiny", "state": "downloading", "progress": "40% of 78 MB"},
                                {"model": "align:nl", "state": "queued", "progress": "queued"}]

    # the CLI and the MCP server say the same
    assert cli.main(["--json", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["downloading"] == s["downloading"]
    assert json.loads(_mcp("status", {}).content[0].text)["busy"] is True


def test_nothing_in_progress_is_not_busy(api, downloads):
    downloads("whisper:tiny", "done")
    s = actions.status()
    assert (s["busy"], s["gpu_busy"], s["busy_with"], s["downloading"]) == (False, False, [], [])


def test_a_run_and_a_download_are_both_listed(api, downloads):
    job = _job(api)
    downloads("whisper:tiny", "connecting")
    s = actions.status()
    assert (s["busy"], s["gpu_busy"]) == (True, True)
    assert s["busy_with"] == [{"kind": "transcription", "id": job.id, "state": "running"}]
    assert [d["model"] for d in s["downloading"]] == ["whisper:tiny"]


def test_release_gpu_goes_ahead_during_a_download_and_the_download_carries_on(api, rig, memory, downloads):
    d = downloads("whisper:tiny", "downloading", done=1_000_000, total=78_000_000)
    _load(rig)
    r = actions.release_gpu()
    assert (r["released"], r["unloaded"], r["gpu_memory_mb_before"], r["gpu_memory_mb_after"]) == (
        True, ["speech"], 5000, 400)
    assert d.active and not d._cancel.is_set()
    assert actions.status()["downloading"][0]["model"] == "whisper:tiny"
