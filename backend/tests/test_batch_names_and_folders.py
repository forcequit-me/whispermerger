"""Batch's files: CSV rows with nothing between them, project names no folder can have, and an output
folder that can't be made, found out before anything is transcribed."""

import csv
import re

import pytest

from app import batch as batch_mod
from app.batch import BatchRegistry, ProjectInput, Status, run_batch, transcript_basename
from app.models import InputSource, Track
from app.pipeline import PreparedSource
from tests.test_batch_same_name import no_ffmpeg  # noqa: F401  (a fixture: no audio is extracted)

WHEN = 1_766_500_000
STAMP = r" Transcript \(\d+-\d+-\d{4} \d+-\d\d [AP]M\)"


@pytest.fixture
def run(tmp_path):
    """Runs one project; run.transcribed lists what reached the speech model."""
    def go(name, *files, per_file=False, folder=None, formats=("csv", "srt")):
        prepared = [PreparedSource(str(tmp_path / "src" / f), InputSource(
            filename=f, duration=1.0, sequence=k, tracks=[Track(track_index=0, speaker="A")])) for k, f in enumerate(files or ("a.wav",))]
        project = ProjectInput(name, prepared, per_file=per_file, formats=list(formats))
        batch = BatchRegistry().create([project])

        def stub(wav):
            go.transcribed.append(wav)
            return {"segments": [{"start": k, "end": k + 1.0, "text": f"line {k}", "words": []} for k in range(3)]}
        run_batch(batch, [project], stub, output_mode="folder", output_folder=str(folder or tmp_path / "out"))
        return batch.projects[0]
    go.transcribed = []
    return go


def test_a_batch_csv_has_no_empty_rows_and_the_other_files_keep_their_line_ends(run, tmp_path):
    import os
    assert run("P", formats=("srt", "txt", "csv", "json")).status is Status.DONE
    files = {f.suffix: f.read_bytes() for f in (tmp_path / "out" / "P").iterdir()}
    assert b"\r\r\n" not in files[".csv"] and files[".csv"].count(b"\r\n") == 4
    rows = list(csv.reader(files[".csv"].decode("utf-8").splitlines()))
    assert len(rows) == 4 and all(rows)
    for ext in (".srt", ".txt", ".json"):
        assert files[ext].count(os.linesep.encode()) == files[ext].count(b"\n") > 0


@pytest.mark.parametrize("name, folder", [
    ("Interview ...", "Interview"), ("Interview. . ", "Interview"), ("AUX", "AUX_"), ("nul.part 1", "nul_.part 1"),
    ("Com1 .x", "Com1_ .x"), ("...", "project"), (". .", "project"), ("AUXILIARY", "AUXILIARY"), ("COM10", "COM10"),
    ("v1.2 cut", "v1.2 cut")])
@pytest.mark.parametrize("per_file", [False, True])
def test_a_project_name_no_folder_can_have_is_cleaned(run, tmp_path, name, folder, per_file):
    ps = run(name, per_file=per_file)
    assert ps.status is Status.DONE, ps.error
    assert [p.name for p in (tmp_path / "out").iterdir()] == [folder]
    written = sorted(p.name for p in (tmp_path / "out" / folder).iterdir())
    base = "a" if per_file else re.escape(folder)
    assert [bool(re.fullmatch(base + STAMP + ext, w)) for w, ext in zip(written, (r"\.csv", r"\.srt"))] == [True, True], written


def test_a_very_long_project_name_is_cut_to_what_fits(run, tmp_path):
    for name in ("x" * 240, "\U0001F600" * 200):
        ps = run(name)
        # Where Windows allows no path over 260 characters, the project is refused before it is transcribed
        assert ps.status is Status.DONE or not run.transcribed and "can't be made or written in" in ps.error, ps.error
        run.transcribed.clear()


def test_file_names_that_work_stay_as_they_are():
    end = transcript_basename("", WHEN).removeprefix("project")
    for stem in ("AUX", "Interview ", "v1. final", "a" * 200, " x", "Olá – 日本"):
        want = stem.strip().strip(".") + end
        assert transcript_basename(stem, WHEN) == want
        assert transcript_basename(stem, WHEN, 2) == want.replace(" Transcript (", "_2 Transcript (") or stem == "Interview "
    assert transcript_basename("Interview ", WHEN, 2) == "Interview _2" + end      # as before, spaces and all
    # and the ones that fail: too long for a file, or a device's name before a dot (what is written there is lost)
    for n in (1, 2, 10):
        name = transcript_basename("a" * 240, WHEN, n) + ".json"
        assert len(name) == 255 and name.endswith((f"_{n}" if n > 1 else "") + end + ".json")
    assert transcript_basename("aux.part 1", WHEN) == "aux_.part 1" + end


def test_two_long_names_cut_to_the_same_one_get_files_of_their_own(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_mod.time, "localtime", lambda when=None, real=batch_mod.time.localtime: real(WHEN))
    monkeypatch.setattr(batch_mod, "export_all", lambda m, folder, name, *a, **k: names.append(name) or taken.add(name))
    names, taken = [], set()
    monkeypatch.setattr(batch_mod.Path, "exists", lambda self: self.stem in taken)
    for tail in ("one", "two", "three"):
        batch_mod._write_new(None, tmp_path, "a" * 230 + tail, None, None)
    assert len(set(names)) == 3


@pytest.mark.parametrize("per_file", [False, True])
def test_an_output_folder_that_cannot_be_made_is_found_before_transcribing(run, tmp_path, per_file):
    (tmp_path / "taken").write_text("a file, not a folder")
    ps = run("P", "a.wav", "b.wav", per_file=per_file, folder=tmp_path / "taken")
    assert run.transcribed == []
    assert ps.status is Status.ERROR
    for row in ps.files or [ps]:
        assert row.status is Status.ERROR and "can't be made or written in" in row.error


def test_the_check_leaves_no_folder_behind(run, tmp_path):
    seen = []
    real = batch_mod.run_merge_pipeline
    batch_mod.run_merge_pipeline = lambda *a, **k: seen.append((tmp_path / "out").exists()) or real(*a, **k)
    try:
        assert run("P").status is Status.DONE
    finally:
        batch_mod.run_merge_pipeline = real
    assert seen == [False] and (tmp_path / "out" / "P").is_dir()
