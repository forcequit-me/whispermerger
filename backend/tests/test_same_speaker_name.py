"""Two ticked tracks of one file with the same speaker name are refused before a run (#43): the rule,
the server's Transcribe & Merge and Batch starts, the CLI and MCP, and the page's copy of the rule (run
in Node). The same name in different files joined into one transcript stays allowed, and so does an
unticked track with a ticked one's name."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import actions
import cli
from app import routes
from app.batch import Status
from app.jobs import JobStatus
from app.speaker_names import same_name_refusal
from tests.test_actions import _mcp, _until, api  # noqa: F401  (api is a fixture)
from tests.test_api import _add, _stub_transcribe, client  # noqa: F401  (client is a fixture)

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"
HOST = 'Two ticked tracks in "a.mov" are both named "Host": give each track its own speaker name.'


@pytest.fixture(autouse=True)
def _stubbed(monkeypatch):
    """The runs that are allowed start: they transcribe with a stand-in, never the speech library."""
    monkeypatch.setattr(routes.api, "transcribe_track", _stub_transcribe)


# --- the rule -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("second", ["Host", "host", "HOST", " Host ", "  hOsT"])
def test_same_name_refused_whatever_the_case_and_spaces(second):
    assert same_name_refusal("a.mov", [("Host", True), (second, True)]) == HOST


def test_the_message_names_the_first_tracks_name_as_typed_without_spaces():
    assert same_name_refusal("a.mov", [(" Host  ", True), ("Guest", True), ("host", True)]) == HOST


@pytest.mark.parametrize("tracks", [
    [("Host", True), ("Host", False)],                     # an unticked track doesn't count
    [("Host", False), ("Host", False)],
    [("Host", True), ("Guest", True), ("Host 2", True)],
    [("Host", True)],
])
def test_allowed(tracks):
    assert same_name_refusal("a.mov", tracks) is None


def test_a_batch_refusal_names_the_project():
    assert same_name_refusal("a.mov", [("Host", True), ("host", True)], project="Interviews") == (
        'In project "Interviews", two ticked tracks in "a.mov" are both named "Host": '
        "give each track its own speaker name.")


# --- the server ---------------------------------------------------------------------------------------

def _sel(item, names, ticked=(True, True), sequence=0):
    return {"file_id": item["file_id"], "sequence": sequence,
            "tracks": [{"track_index": t["track_index"], "speaker": n, "selected": s}
                       for t, n, s in zip(item["source"]["tracks"], names, ticked)]}


def test_transcribe_refused_before_anything_starts(client, two_stream_file):
    item = _add(client, two_stream_file)[0]
    before = len(client.app.state.jobs.all())
    r = client.post("/api/transcribe", json={"sources": [_sel(item, ["Host", " host"])]})
    assert r.status_code == 400
    assert r.json()["detail"] == HOST.replace("a.mov", "two_stream.mkv")
    assert len(client.app.state.jobs.all()) == before


def test_transcribe_allows_an_unticked_duplicate_and_the_same_name_across_joined_files(client, two_stream_file):
    item = _add(client, two_stream_file)[0]
    r = client.post("/api/transcribe", json={"sources": [_sel(item, ["Host", "Host"], ticked=(True, False))]})
    assert r.status_code == 200
    joined = [_sel(item, ["Host", "Guest"]), _sel(item, ["Guest", "Host"], sequence=1)]   # names on other tracks
    r2 = client.post("/api/transcribe", json={"sources": joined})
    assert r2.status_code == 200
    jobs = [client.app.state.jobs.get(x.json()["job_id"]) for x in (r, r2)]
    _until(lambda: all(j.status is JobStatus.DONE for j in jobs))


def test_batch_checks_every_project_before_it_starts(client, two_stream_file, tmp_path):
    item = _add(client, two_stream_file)[0]
    body = {"output_mode": "folder", "output_folder": str(tmp_path), "projects": [
        {"name": "Fine", "sources": [_sel(item, ["Host", "Guest"])]},
        {"name": "Joined", "per_file": False, "sources": [_sel(item, ["Host", "Guest"]),
                                                          _sel(item, ["Guest", "Guest "], sequence=1)]}]}
    r = client.post("/api/batch", json=body)
    assert r.status_code == 400 and r.json()["detail"] == (
        'In project "Joined", two ticked tracks in "two_stream.mkv" are both named "Guest": '
        "give each track its own speaker name.")
    assert not client.app.state.batches.all()                     # nothing started, not even project 1
    body["projects"][1]["sources"][1] = _sel(item, ["Guest", "Host"], sequence=1)
    r = client.post("/api/batch", json=body)
    assert r.status_code == 200
    b = client.app.state.batches.get(r.json()["batch_id"])
    _until(lambda: b.status is Status.DONE)


# --- the CLI and MCP ----------------------------------------------------------------------------------

def test_cli_and_mcp_refuse_with_the_same_message(api, two_stream_file, capsys):
    from mcp.server.mcpserver.exceptions import ToolError
    f = str(two_stream_file)
    msg = HOST.replace("a.mov", "two_stream.mkv")
    with pytest.raises(actions.ActionError) as e:
        actions.transcribe([f], names=["Host", "HOST"])
    assert str(e.value) == msg                                    # the page's words, without a status code
    assert cli.main(["transcribe", f, "--names", "Host,host"]) == 1 and msg in capsys.readouterr().err
    with pytest.raises(ToolError, match="are both named"):
        _mcp("transcribe", {"paths": [f], "names": ["Host", " Host"]})
    # unticked: allowed
    assert actions.transcribe([f], names=["Host", "Host"], tracks=[1], wait=True)["status"] == "done"


def test_run_batch_names_the_project_and_starts_nothing(api, two_stream_file, capsys):
    from mcp.server.mcpserver.exceptions import ToolError
    f = str(two_stream_file)
    msg = ('In project "Second", two ticked tracks in "two_stream.mkv" are both named "Host": '
           "give each track its own speaker name.")
    projects = [{"paths": [f], "name": "Second", "names": ["Host", "host"]}]
    with pytest.raises(actions.ActionError) as e:
        actions.run_batch([f], name="First", names=["Host", "Guest"], projects=projects)
    assert str(e.value) == msg and not api.app.state.batches.all()
    assert cli.main(["run-batch", f, "--names", "Host,HOST", "--name", "Talks"]) == 1
    assert 'In project "Talks", two ticked tracks' in capsys.readouterr().err
    with pytest.raises(ToolError, match='In project "Second"'):
        _mcp("run_batch", {"paths": [f], "name": "First", "projects": projects})
    # the same names across the files of one joined project: allowed
    b = actions.run_batch([f, f], per_file=False, names=["Host", "Guest"], wait=True)
    assert b["status"] == "done"


# --- the page -----------------------------------------------------------------------------------------

CASES = [
    ({"filename": "a.mov", "tracks": [{"speaker": "Host"}, {"speaker": " host "}]}, None),
    ({"filename": "a.mov", "tracks": [{"speaker": "Host"}, {"speaker": "Host", "selected": False}]}, None),
    ({"filename": "a.mov", "tracks": [{"speaker": " Host  "}, {"speaker": "Guest"}, {"speaker": "HOST"}]}, None),
    ({"filename": "a.mov", "tracks": [{"speaker": "Host"}, {"speaker": "Guest"}]}, None),
    ({"filename": "a.mov", "tracks": [{"speaker": "Host"}, {"speaker": "host"}]}, "Interviews"),
]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_the_page_gives_the_same_answer_and_marks_both_tracks():
    src = APP_JS.read_text("utf-8")
    start = src.index("function nameClash(")
    code = src[start:src.index("// Keeps a file's clashing name boxes", start)]
    run = subprocess.run(["node", "-e", code + f"""
const out = {json.dumps(CASES)}.map(([source, project]) => {{
  const c = nameClash(source, project);
  return c && [c.msg, source.tracks.map((t) => c.tracks.has(t))];
}});
process.stdout.write(JSON.stringify(out));"""], capture_output=True, text=True, encoding="utf-8", check=True)
    got = json.loads(run.stdout)
    for (source, project), page in zip(CASES, got):
        server = same_name_refusal(source["filename"],
                                   [(t["speaker"], t.get("selected", True)) for t in source["tracks"]], project)
        assert (page and page[0]) == server
    assert [g and g[1] for g in got] == [[True, True], None, [True, False, True], None, [True, True]]
