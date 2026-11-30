"""--json is accepted before the command name (cli.py --json status) and after it
(cli.py status --json), and means the same in both places. No server and no GPU."""

import argparse
import json

import pytest

from tests.test_actions import actions, cli

PLACES = {"before": (["--json"], []), "after": ([], ["--json"]), "both": (["--json"], ["--json"])}


def _commands() -> dict[str, argparse.ArgumentParser]:
    """Every command name the CLI takes, aliases included, with its own parser."""
    return cli.build_parser()._subparsers._group_actions[0].choices


@pytest.mark.parametrize("name", sorted(_commands()))
def test_every_command_takes_json_in_either_place(name):
    argv = [name, *("x" for a in _commands()[name]._actions if not a.option_strings)]   # its file paths and ids
    parser = cli.build_parser()
    plain = vars(parser.parse_args(argv))
    assert plain["json"] is False
    for before, after in PLACES.values():
        assert vars(parser.parse_args([*before, *argv, *after])) == {**plain, "json": True}


def test_json_can_come_before_a_commands_own_arguments():
    parser = cli.build_parser()
    a = parser.parse_args(["transcribe", "--json", "a.mov", "--tracks", "1", "--wait"])
    assert (a.json, a.paths, a.tracks, a.wait) == (True, ["a.mov"], [1], True)
    a = parser.parse_args(["answer", "id", "language", "--json", "--language", "nl"])
    assert (a.json, a.run_id, a.choice, a.language) == (True, "id", "language", "nl")


def test_help_lists_json_once_per_place():
    for parser in [cli.build_parser(), *_commands().values()]:
        listed = [ln.split() for ln in parser.format_help().splitlines() if ln.startswith("  --json")]
        assert len(listed) == 1, parser.prog
        assert " ".join(listed[0][1:]).startswith("print results as JSON"), parser.prog


def _run(argv, capsys):
    code = cli.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture
def transcript(tmp_path):
    f = tmp_path / "a.srt"
    f.write_text("1\n00:00:01,000 --> 00:00:02,000\nHost: Olá\n", "utf-8")
    return str(f)


@pytest.mark.parametrize("name", ["status", "get-transcript", "transcript"])     # the last one is an alias
def test_json_prints_the_same_from_either_place(name, transcript, monkeypatch, capsys):
    monkeypatch.setattr(actions, "_up", lambda: False)
    argv = [name] if name == "status" else [name, transcript]
    want = actions.status() if name == "status" else actions.get_transcript(transcript)
    printed = {place: _run([*before, *argv, *after], capsys) for place, (before, after) in PLACES.items()}
    assert printed["before"] == printed["after"] == printed["both"]
    code, out, err = printed["before"]
    assert (code, json.loads(out), err) == (0, want, "")
    code, out, _ = _run(argv, capsys)                          # neither: lines for a person
    assert code == 0 and not out.startswith("{")


@pytest.mark.parametrize("before, after", [([], []), *PLACES.values()], ids=["neither", *PLACES])
def test_a_refusal_reads_the_same_wherever_json_is(before, after, transcript, capsys):
    argv = ["get-transcript", transcript, "--frame-rate", "0"]
    assert _run([*before, *argv, *after], capsys) == (
        1, "", "error: frame_rate must be a number above 0, such as 24, 25 or 29.97\n")
