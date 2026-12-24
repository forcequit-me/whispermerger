"""The wrong-language warning: a track whose Language was chosen, but that sounds like another one.

Told that English speech is Portuguese, Whisper writes a rough Portuguese translation of it and says
nothing. So where a multilingual Whisper model writes a track in a chosen language, it first listens
which language it hears (transcribe._listen), and `disagreement` says when that is clearly another one.
It never changes the run or its text. Standard library only: the CLI and MCP compose the sentence too.
"""

from __future__ import annotations

from typing import Iterable, Optional

from . import modelstore

# Languages Whisper takes for each other also on clear speech: never a warning between two of a group.
RELATED = [{"pt", "gl", "es", "ca", "oc"}, {"no", "nn", "da", "sv"}, {"hr", "sr", "bs", "sl"}, {"bg", "mk"},
           {"cs", "sk"}, {"ru", "uk", "be"}, {"id", "ms", "jw", "su"}, {"hi", "ur", "pa"}, {"zh", "yue"},
           {"nl", "af"}, {"de", "lb", "yi"}, {"tr", "az"}, {"lo", "th"}, {"fi", "et"}, {"is", "fo"}]
# "Clearly": the other language's average share over the spots listened to, and the speech they hold.
# Measured on spoken sentences with small, large-v3-turbo and large-v3 (2026-12-24): every unrelated
# wrong guess came from a piece under 10 s, at most 0.83 sure there and 0.60 from 5 s up. On pieces
# over 10 s large-v3 gave the right language at 0.8 or more in 208 of 210, turbo in 92 of 96 and small
# in 53 of 96: a small model misses some wrong choices, but none warned about a right one.
SURE = 0.8
SPEECH_S = 10
FITS = 0.5                 # one spot this sure of the chosen language (or a related one) ends the check


def _base(code: str) -> str:
    return modelstore.LANGUAGE_VARIANTS.get(code, code)


def related(a: str, b: str) -> bool:
    """Whether two codes are one language, or two that are easily taken for each other."""
    a, b = _base(a), _base(b)
    return a == b or any(a in group and b in group for group in RELATED)


def disagreement(chosen: str, spots: Iterable[tuple[dict[str, float], float]]) -> Optional[tuple[str, float]]:
    """(language, how sure) when the track clearly sounds like another language than `chosen`, else
    None. `spots`: for each spot of speech, each language's probability and the seconds of speech in it,
    made one by one: the first that fits `chosen` ends it, so a right choice costs one spot."""
    heard = []
    for probs, seconds in spots:
        if sum(p for code, p in probs.items() if related(code, chosen)) >= FITS:
            return None
        heard.append((probs, seconds))
    if sum(seconds for _, seconds in heard) < SPEECH_S:
        return None
    average = {code: sum(p.get(code, 0.0) for p, _ in heard) / len(heard) for probs, _ in heard for code in probs}
    top = max(average, key=average.get)
    return (top, average[top]) if average[top] >= SURE and not related(top, chosen) else None


def _list(names: list[str]) -> str:
    if len(names) > 3:
        names = [*names[:2], f"{len(names) - 2} others"]
    return " and ".join([", ".join(names[:-1]), names[-1]] if names[1:] else names)


def sentence(tracks: Iterable[dict]) -> Optional[str]:
    """The warning for a run's tracks, None when there is none. A track: {"speaker" (None where the run
    has only one), "language" (the one chosen), "heard" (the other one, None: no disagreement)}."""
    speakers: dict[str, list[str]] = {}             # heard language -> who
    chosen = None
    for t in tracks:
        if t.get("heard"):
            chosen = chosen or t.get("language")
            who = speakers.setdefault(modelstore.language_name(t["heard"]), [])
            if t.get("speaker") not in who:
                who.append(t.get("speaker"))
    if not chosen:
        return None
    if any(None in who for who in speakers.values()):
        sounds = f"This sounds like {_list(list(speakers))}"
    else:
        sounds = ", ".join(f"{_list(who)}{'' if k else ' sounds' if len(who) == 1 else ' sound'} like {name}"
                           for k, (name, who) in enumerate(speakers.items()))
    return f"{sounds}, but Language is set to {modelstore.language_name(chosen)}."


def of_transcript(merged: dict) -> Optional[str]:
    """The warning of a transcript (its JSON form), by its speakers' names as they are now. A speaker
    with no lines left isn't named."""
    tracks = [t for t in merged.get("languages") or [] if isinstance(t, dict)]
    if not any(t.get("heard") for t in tracks):
        return None
    speaking = {s.get("speaker") for s in merged.get("segments") or []}
    tracks = [t for t in tracks if t.get("speaker") in speaking]
    alone = len(speaking) == 1
    return sentence({**t, "speaker": None if alone else t.get("speaker")} for t in tracks)
