"""No transcript a batch writes lands on another one of the same name, however they come to share it:
every finished row has files of its own, and all formats of one transcript share one name."""

import os
import threading
from collections import defaultdict

import pytest

from app import batch as batch_mod
from app.batch import BatchRegistry, ProjectInput, Status, run_batch
from app.models import InputSource, Track
from app.pipeline import PreparedSource

FORMATS = ("srt", "txt", "csv", "json")


@pytest.fixture(autouse=True)
def one_minute(monkeypatch):
    """Everything finishes in the same minute, whenever the test runs."""
    monkeypatch.setattr(batch_mod.time, "localtime", lambda when=None, real=batch_mod.time.localtime: real(1_766_500_000))


@pytest.fixture(autouse=True)
def no_ffmpeg(monkeypatch):
    from app import pipeline
    import numpy as np
    import soundfile as sf

    def made(src, indices, dest, stop=None):
        out = {}
        for ti in indices:
            out[ti] = dest / f"track_{ti}.wav"
            sf.write(str(out[ti]), np.zeros(1600, "float32"), 16000)
        (dest / "src.txt").write_text(str(src), "utf-8")
        return out
    monkeypatch.setattr(pipeline, "extract_tracks", made)


def _says_its_path(wav):
    """A transcript whose text is the source file's path, so each written file tells whose it is."""
    from pathlib import Path
    text = (Path(wav).parent / "src.txt").read_text("utf-8")
    return {"segments": [{"start": 0.0, "end": 1.0, "text": text, "words": []}]}


def _project(name, *paths, per_file=True, formats=None):
    return ProjectInput(name, [PreparedSource(str(p), InputSource(
        filename=p.name, duration=1.0, sequence=k, tracks=[Track(track_index=0, speaker="A")])) for k, p in enumerate(paths)],
        per_file=per_file, formats=formats)


def _run(projects, folder):
    batch = BatchRegistry().create(projects)
    run_batch(batch, projects, _says_its_path, output_mode="folder" if folder else "source",
              output_folder=str(folder) if folder else None)
    assert [p.status for p in batch.projects] == [Status.DONE] * len(projects)
    return batch


def _names(root):
    """{name without its ending: its formats} of every transcript under `root`."""
    found = defaultdict(set)
    for p in root.rglob("* Transcript (*"):
        found[str(p.relative_to(root).with_suffix(""))].add(p.suffix[1:])
    return dict(found)


def _whose(root):
    return sorted(p.read_text("utf-8").split("A: ", 1)[1].strip() for p in root.rglob("*.txt"))


def test_files_whose_numbered_name_is_another_files_own(tmp_path):
    paths = [tmp_path / "a_2.wav", tmp_path / "x" / "a.wav", tmp_path / "y" / "a.wav"]
    _run([_project("P", *paths)], tmp_path / "out")
    assert _whose(tmp_path / "out") == sorted(map(str, paths))
    names = _names(tmp_path / "out")
    assert sorted(n.split(" Transcript")[0] for n in names) == [os.path.join("P", n) for n in ("a", "a_2", "a_3")]
    assert all(f == set(FORMATS) for f in names.values())


def test_two_projects_of_the_same_name(tmp_path):
    paths = [tmp_path / "x" / "a.wav", tmp_path / "y" / "a.wav"]
    _run([_project("Show", p) for p in paths], tmp_path / "out")
    assert _whose(tmp_path / "out") == sorted(map(str, paths))


def test_two_projects_with_other_formats_dont_share_a_name(tmp_path):
    _run([_project("Show", tmp_path / "x" / "a.wav", formats=["srt"]),
          _project("Show", tmp_path / "y" / "a.wav", formats=["txt", "json"])], tmp_path / "out")
    assert sorted(map(sorted, _names(tmp_path / "out").values())) == [["json", "txt"], ["srt"]]


def test_next_to_each_source(tmp_path):
    paths = [tmp_path / "a.wav", tmp_path / "a.mkv", tmp_path / "a.mp3"]
    _run([_project("One", *paths[:2]), _project("Two", paths[2])], None)
    assert _whose(tmp_path) == sorted(map(str, paths))


def test_names_that_differ_only_in_case(tmp_path):
    paths = [tmp_path / "x" / "Talk.wav", tmp_path / "y" / "talk.wav"]
    _run([_project("P", *paths)], tmp_path / "out")
    assert _whose(tmp_path / "out") == sorted(map(str, paths))
    _run([_project("SHOW", paths[0]), _project("show", paths[1])], tmp_path / "out2")
    assert _whose(tmp_path / "out2") == sorted(map(str, paths))


def test_joined_projects_of_the_same_name(tmp_path):
    paths = [tmp_path / "x" / "a.wav", tmp_path / "y" / "b.wav"]
    _run([_project("Show", p, per_file=False) for p in paths], tmp_path / "out")
    assert _whose(tmp_path / "out") == sorted(map(str, paths))
    assert sorted(n.split(" Transcript")[0] for n in _names(tmp_path / "out")) == [os.path.join("Show", n) for n in ("Show", "Show_2")]


@pytest.mark.parametrize("per_file", [True, False])
def test_two_batches_at_once(tmp_path, monkeypatch, per_file):
    """Both have chosen a name before either has written: the write waits for the other batch's."""
    both = threading.Barrier(2)
    real = batch_mod.export_all

    def slow(*a, **k):
        try:
            both.wait(0.5)               # held apart, only one ever gets here at a time
        except threading.BrokenBarrierError:
            pass
        return real(*a, **k)
    monkeypatch.setattr(batch_mod, "export_all", slow)
    paths = [tmp_path / "x" / "a.wav", tmp_path / "y" / "a.wav"]
    runs = [threading.Thread(target=_run, args=([_project("Show", p, per_file=per_file)], tmp_path / "out")) for p in paths]
    for t in runs:
        t.start()
    for t in runs:
        t.join(30)
    assert _whose(tmp_path / "out") == sorted(map(str, paths))
    assert all(f == set(FORMATS) for f in _names(tmp_path / "out").values())
