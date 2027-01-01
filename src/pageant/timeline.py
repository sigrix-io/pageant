"""The times a recording keeps, written out: its captions, its chapters, and the MP4's chapter markers.

Pure functions, so the rules they hold are tested without a browser (``tests/test_timeline.py``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

#: YouTube shows a video's chapters only when the first starts at 0:00 and none is shorter than this.
SHORTEST_CHAPTER = 10.0

#: The longest a line of a caption is, in characters, and the most lines a cue has: what a viewer reads
#: in one look, and what a player's caption box holds without covering the picture.
LINE_LENGTH = 42
LINES = 2
#: The breath a cue stays up after its last word is said, when nothing follows it at once.
BREATH = 0.3
#: A cut that leaves a piece shorter than this is made only when no other will do.
SHORTEST_PIECE = 10
#: What a cut after a word that cannot end a cue costs, in characters of imbalance between the pieces.
WEAK_END = 12
#: Words a cue does not end on where another cut is as good.
_WEAK_ENDS = frozenset(
    "a an the to of in on at for from with by and or but as is are was were be that this its your their".split()
)
_ABBREVIATIONS = frozenset({"e.g.", "i.e.", "etc.", "vs.", "mr.", "mrs.", "ms.", "dr.", "st.", "no."})
_SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*$")
_CLAUSE_END = re.compile(r"[,;:–—][\"'”’)\]]*$")


@dataclass(frozen=True)
class Cue:
    """A stretch of the video with its text: a caption, or a chapter."""

    start: float
    end: float
    text: str
    #: What a spoken line's words are and when each is said, as ``(word, start, end)`` in the video's
    #: seconds; one for each word of ``text`` (split on spaces), or none where the times are not known.
    words: tuple[tuple[str, float, float], ...] = ()


@dataclass(frozen=True)
class Mark:
    """Where a lesson said a chapter begins."""

    start: float
    title: str


def reading_seconds(text: str) -> float:
    """How long a line nothing speaks is held, for a viewer to read it: 60 ms a character, and never under 2.4 s."""

    return max(2.4, len(text) * 0.06)


def vtt_time(seconds: float) -> str:
    """``01:02:05.500``, as WebVTT writes a time; a time before the video's start is its start."""

    ms = max(0, round(seconds * 1000))
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def clock_time(seconds: float) -> str:
    """``1:19``, or ``1:02:05`` past the hour: a time as a video's description gives it."""

    whole = max(0, int(seconds))
    hours, minutes, rest = whole // 3600, whole // 60 % 60, whole % 60
    return f"{hours}:{minutes:02d}:{rest:02d}" if hours else f"{minutes}:{rest:02d}"


def webvtt(cues: Iterable[Cue]) -> str:
    """A WebVTT file of the cues, numbered in the order they start."""

    lines = ["WEBVTT", ""]
    for number, cue in enumerate(sorted(cues, key=lambda cue: cue.start), start=1):
        lines += [str(number), f"{vtt_time(cue.start)} --> {vtt_time(cue.end)}", cue.text, ""]
    return "\n".join(lines)


def _fits(words: Sequence[str]) -> bool:
    """Whether the words are one line of ``LINE_LENGTH`` characters, or two."""

    return len(" ".join(words)) <= LINE_LENGTH or _wrapped(words) is not None


def _wrapped(words: Sequence[str]) -> str | None:
    """The words as at most ``LINES`` lines of ``LINE_LENGTH`` characters, the longest as short as it
    can be; ``None`` where they do not fit."""

    text = " ".join(words)
    if len(text) <= LINE_LENGTH:
        return text
    best: tuple[int, int] | None = None
    for at in range(1, len(words)):
        top, bottom = len(" ".join(words[:at])), len(" ".join(words[at:]))
        if max(top, bottom) <= LINE_LENGTH and (best is None or max(top, bottom) < best[0]):
            best = (max(top, bottom), at)
    return None if best is None else " ".join(words[: best[1]]) + "\n" + " ".join(words[best[1] :])


def _cut_at(words: Sequence[str]) -> int:
    """Where to cut words that do not fit a cue: after the word at this index, as the first of
    ``cut``'s three tiers that has a place: a sentence's end, a comma, colon or semicolon, then
    the gap nearest the middle. In a tier the cut nearest the middle wins."""

    total = len(" ".join(words))
    places = range(len(words) - 1)

    def lean(at: int) -> int:
        return abs(len(" ".join(words[: at + 1])) - len(" ".join(words[at + 1 :])))

    def whole(at: int) -> bool:
        return min(len(" ".join(words[: at + 1])), len(" ".join(words[at + 1 :]))) >= min(SHORTEST_PIECE, total // 4)

    ends = [at for at in places if _SENTENCE_END.search(words[at]) and words[at].lower() not in _ABBREVIATIONS]
    clauses = [at for at in places if _CLAUSE_END.search(words[at])]
    for tier in (ends, clauses):
        fitting = [at for at in tier if whole(at)]
        if fitting:
            return min(fitting, key=lean)
    return min(places, key=lambda at: lean(at) + (WEAK_END if words[at].lower().strip(",;:") in _WEAK_ENDS else 0))


def cut(text: str) -> list[str]:
    """A spoken line as the cues that show it: each at most ``LINES`` lines of ``LINE_LENGTH`` characters.

    A line that fits is one cue. Otherwise it is cut at a sentence's end first, then at a comma, a colon
    or a semicolon, then between the two words nearest the middle, and each piece is cut again while it
    does not fit; a cue does not end on "a", "the", "to" or "of" where another cut is as good. A cue of
    two lines has a new line between them. The cues, their new lines read as spaces, are the line's words
    once each, in order.
    """

    words = text.split()
    if not words:
        return []
    if len(words) == 1:
        return words
    if _fits(words):
        return [_wrapped(words) or ""]
    at = _cut_at(words)
    return cut(" ".join(words[: at + 1])) + cut(" ".join(words[at + 1 :]))


def phrases(cue: Cue, breath: float = BREATH) -> list[Cue]:
    """``cue``, cut to the phrase (``cut``), each part timed to its words.

    A part starts as its first word is said, and ends as the next starts, or a ``breath`` after its last
    word, and no later than the cue ends; the first starts with the cue. A cue with no word times shares
    its time over the parts by their characters.
    """

    texts = cut(cue.text)
    if len(texts) <= 1 and not cue.words:
        return [Cue(cue.start, cue.end, texts[0] if texts else cue.text)]
    sizes = [len(text.split()) for text in texts]
    timed = len(cue.words) == sum(sizes)
    if not timed and len(texts) <= 1:
        return [Cue(cue.start, cue.end, texts[0] if texts else cue.text)]
    starts: list[float] = []
    ends: list[float] = []
    if timed:
        first = 0
        for index, count in enumerate(sizes):
            last = first + count - 1
            starts.append(cue.start if index == 0 else cue.words[first][1])
            ends.append(min(cue.end, cue.words[last][2] + breath))
            first += count
    else:
        weights = [len(text.replace("\n", " ")) for text in texts]
        at = cue.start
        for weight in weights:
            starts.append(at)
            at += (cue.end - cue.start) * weight / sum(weights)
            ends.append(at)
    parts = []
    for index, text in enumerate(texts):
        stop = starts[index + 1] if index + 1 < len(texts) else ends[index]
        parts.append(Cue(starts[index], max(stop, starts[index]), text))
    return parts


def chapters(marks: Sequence[Mark], seconds: float, shortest: float = SHORTEST_CHAPTER) -> list[Cue]:
    """The chapters of a video ``seconds`` long, as YouTube reads them.

    The first starts at 0:00, whenever the lesson marked it. A chapter shorter than
    ``shortest`` is not one: the chapter before it runs on over it. When that would leave
    the first one short, the next takes its place from 0:00, since what comes first is
    the title card.
    """

    kept: list[Mark] = []
    for index, mark in enumerate(marks):
        end = marks[index + 1].start if index + 1 < len(marks) else seconds
        if not kept:
            kept.append(Mark(0.0, mark.title))
        elif end - mark.start < shortest:
            continue
        elif len(kept) == 1 and mark.start < shortest:
            kept[0] = Mark(0.0, mark.title)
        else:
            kept.append(mark)
    return [
        Cue(mark.start, kept[index + 1].start if index + 1 < len(kept) else seconds, mark.title)
        for index, mark in enumerate(kept)
    ]


def youtube_chapters(parts: Iterable[Cue]) -> str:
    """The chapters as lines to paste into a YouTube description: ``0:19 Choose your AI``."""

    return "".join(f"{clock_time(part.start)} {part.text}\n" for part in parts)


def _escaped(text: str) -> str:
    """FFmpeg's metadata format reads ``=``, ``;``, ``#``, a backslash and a new line as syntax unless escaped."""

    return "".join("\\" + character if character in "=;#\\\n" else character for character in text)


def ffmetadata(title: str, parts: Iterable[Cue]) -> str:
    """The MP4's title and chapter markers, in the format ``ffmpeg -map_chapters`` reads."""

    lines = [";FFMETADATA1", f"title={_escaped(title)}", ""]
    for part in parts:
        lines += [
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={round(part.start * 1000)}",
            f"END={round(part.end * 1000)}",
            f"title={_escaped(part.text)}",
            "",
        ]
    return "\n".join(lines)
