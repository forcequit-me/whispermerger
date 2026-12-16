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


def test_list_models_says_why_a_download_failed_until_a_new_one_starts_or_it_is_installed(api, downloads, monkeypatch, capsys):
    installed = set()
    monkeypatch.setattr(modelstore, "is_installed", lambda e: e.id in installed)
    d = downloads("whisper:tiny", "error")
    d.error = "couldn't reach the download server: 401 Client Error.\n\nRepository Not Found"
    downloads("whisper:base", "canceled")
    downloads("whisper:small", "downloading", done=31_200_000, total=78_000_000)

    def listed():
        return {m["id"]: (m["download"], m["download_error"]) for m in actions.list_models()["models"]}

    why = "couldn't reach the download server: 401 Client Error. Repository Not Found"    # on one line
    before = listed()
    assert before["whisper:tiny"] == (None, why)                # "download" is still only one in progress
    assert before["whisper:base"] == before["whisper:medium"] == (None, None)
    assert before["whisper:small"] == ("40% of 78 MB", None)

    # the CLI, as text and as JSON, and the MCP server say the same
    assert cli.main(["list-models"]) == 0
    line = next(x for x in capsys.readouterr().out.splitlines() if "id=whisper:tiny," in x)
    assert f"download=None, download_error={why}, " in line
    assert cli.main(["--json", "list-models"]) == 0
    for m in (json.loads(capsys.readouterr().out), json.loads(_mcp("list_models", {}).content[0].text)):
        assert next(x for x in m["models"] if x["id"] == "whisper:tiny")["download_error"] == why

    installed.add("whisper:tiny")
    assert listed()["whisper:tiny"] == (None, None)
    installed.clear()
    monkeypatch.setattr(modelstore.DownloadManager, "_queued", lambda self, e, d: None)     # stays queued
    assert actions.download_model("whisper:tiny")["error"] == ""
    assert listed()["whisper:tiny"] == ("queued", None)
