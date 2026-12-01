"""The batch status says how long each project's recordings are, each counted once, beside its
weight (length × ticked tracks): the Batch tab's summary line shows both. No GPU, no media."""

from app.batch import BatchRegistry, ProjectInput
from app.models import InputSource, Track
from app.pipeline import PreparedSource
from app.routes.api import _batch_out


def _prepared(duration, ticked):
    tracks = [Track(track_index=i, speaker=f"S{i}", selected=on) for i, on in enumerate(ticked)]
    return PreparedSource(path="a.mkv", input=InputSource(filename="a.mkv", duration=duration, tracks=tracks))


def test_duration_counts_each_recording_once():
    files = [_prepared(100.0, [True, True, True]), _prepared(50.0, [True, False])]
    reg = BatchRegistry()
    batch = reg.create([ProjectInput("joined", files), ProjectInput("per file", files, per_file=True),
                        ProjectInput("one", [_prepared(10.0, [True])])])
    out = _batch_out(batch).projects
    assert [p.duration for p in out] == [150.0, 150.0, 10.0]
    assert [p.weight for p in out] == [350.0, 350.0, 10.0]      # the per-track figure is as before
