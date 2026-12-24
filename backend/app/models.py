"""Data model — the locked contract (PRD §9.1 / §9.2).

Everything downstream (merge engine, FastAPI, export, frontend editor) is built against
these types. The segment is the editing unit (NG5 / FR-WD-1); word-level data rides
underneath in `Segment.words` and is preserved through edit -> export, never edited directly.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field, model_serializer


class Word(BaseModel):
    """A single word with acoustic-aligned timestamps (wav2vec2 forced alignment)."""

    word: str
    start: float
    end: float


class Segment(BaseModel):
    """One transcript line. The display + editing unit; words ride underneath untouched."""

    speaker: str
    start: float
    end: float
    text: str
    words: list[Word] = Field(default_factory=list)
    # Conflict markers read by the editor for highlighting/filtering, e.g.
    # ["overlap"], ["backchannel"], ["bleed_suspected", "preferred"]. Also "unsafe_cut_start" /
    # "unsafe_cut_end" (#40): that end's safe cut time still sits inside sound, so a cut there chops it.
    flags: list[str] = Field(default_factory=list)
    # "Safe cut" times (#40): start moved back and end moved forward to the nearest silence in the
    # speaker's own track (up to 0.2 s), for cutting video without chopping a sound. `start`/`end`
    # stay the tight word-timing times. None (and then left out of the JSON): not known, e.g. a line
    # whose times were changed by hand, an added line, or a transcript made before these existed.
    safe_start: Optional[float] = None
    safe_end: Optional[float] = None

    @model_serializer(mode="wrap")
    def _leave_out_unknown_safe_cut(self, handler):
        data = handler(self)
        for k in ("safe_start", "safe_end"):
            if data.get(k, 0) is None:
                del data[k]
        return data


class Track(BaseModel):
    """One audio stream within an input source. Audio files have exactly one track;
    video files expose one track per audio stream (§9.1)."""

    track_index: int
    speaker: str
    selected: bool = True
    # The other tracks of the same file (their track_index) whose voices this track's microphone picks
    # up as bleed, as the user said. On a suspected bleed between them the merge prefers the source
    # track's line instead of the louder one. Left out of the JSON when empty, the default.
    bleed_from: list[int] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _leave_out_no_bleed_from(self, handler):
        data = handler(self)
        if not data.get("bleed_from"):
            data.pop("bleed_from", None)
        return data


class InputSource(BaseModel):
    """One input file. The same structure drives audio files and multi-track video (§9.1)."""

    filename: str
    duration: float
    tracks: list[Track] = Field(default_factory=list)
    sequence: int = 0  # position when several files are merged in order (UC2)


class TrackLanguage(BaseModel):
    """The language one track (speaker) was transcribed in."""

    speaker: str
    language: str
    confidence: Optional[float] = None  # how sure Auto-detect was (0-1); None when the language was chosen
    word_timing: bool = True            # False: this track ran without word timing (line timings only)
    # The speech model that wrote this track's text ("whisper:large-v3", "speech:parakeet-ultra"): the
    # model in use, or the one used in its place (CAMÕES for European Portuguese, Whisper large-v3 for
    # a language the model in use doesn't cover). None, and left out of the JSON, for older transcripts.
    model: Optional[str] = None
    # Set only when `language` was chosen and the track clearly sounds like another one (see
    # language_check): that language's code, and how sure (0-1). Left out of the JSON otherwise.
    heard: Optional[str] = None
    heard_confidence: Optional[float] = None

    @model_serializer(mode="wrap")
    def _leave_out_what_is_unset(self, handler):
        data = handler(self)
        for key in ("model", "heard", "heard_confidence"):
            if data.get(key, "") is None:
                del data[key]
        return data


class MergedOutput(BaseModel):
    """The merge engine's output and the export module's input (§9.2)."""

    version: str = "1.0"
    sources: list[InputSource] = Field(default_factory=list)
    segments: list[Segment] = Field(default_factory=list)
    languages: list[TrackLanguage] = Field(default_factory=list)

    def language_note(self) -> str:
        """What Auto-detect chose, for a status line: "English 97%" (each distinct one), and
        whether a track ran without word timing: "English 97% (no word timing)", or "English (no
        word timing)" for a chosen language. "" if there is neither to say."""
        from .modelstore import LANG_NAMES
        notes = [LANG_NAMES.get(t.language, t.language)
                 + (f" {t.confidence:.0%}" if t.confidence is not None else "")
                 + ("" if t.word_timing else " (no word timing)")
                 for t in self.languages if t.confidence is not None or not t.word_timing]
        return ", ".join(dict.fromkeys(notes))

    def language_warning(self) -> Optional[str]:
        """The wrong-language warning (language_check.of_transcript), None when there is none."""
        if not any(t.heard for t in self.languages):
            return None
        from .language_check import of_transcript
        return of_transcript(self.model_dump(include={"languages": True, "segments": {"__all__": {"speaker"}}}))

    def left_out_note(self) -> str:
        """For a status line: how many of the joined files were left out because none of their tracks
        was ticked (pipeline.run_merge_pipeline). "" if none was."""
        n = sum(1 for s in self.sources if s.tracks and not any(t.selected for t in s.tracks))
        return f"{n} file{'' if n == 1 else 's'} left out (no track chosen)" if n else ""
