"""A lesson's voice: Kokoro, an open text-to-speech model (Apache-2.0) that runs on this computer.

    python -m pageant.narrate "Install one from a zip file."   # hear one line, and see when each word is said

The model's two files, about 190 MB, are fetched the first time a line has to be spoken,
from the kokoro-onnx project's release on GitHub, checked against the SHA-256 below, and
kept in the cache folder. Each line's clip is kept there too, by the model file, its words, voice
and speed, so a lesson recorded again speaks nothing it has spoken before, and nothing an earlier
model file spoke is played once the pin has moved.

**Word timings.** The model file reports how long it spoke each phoneme (its ``duration`` output),
which ``Kokoro.create_timed`` answers as each phoneme's start and end. A clip carries the words of its
line as written (:class:`Word`), each with the time the voice said it: the phonemes fall into the
spoken words on the spaces between them, and each written word takes the time of the spoken words
that stand for it, where a line's ``spoken`` form or a respelling (``pronounce.py``) says it in other
words (``align``). The times are the voice's own: no aligner and no second model. A voice that
reports none shares the line's time over its words by their phonemes, and the clip says so
(``Clip.timed``). A line whose written and spoken forms cannot be matched word for word stops when it
is spoken, before anything is filmed.

A voice is one of Kokoro's by name, or a blend of several: a mapping of names to weights, such as
``{"am_onyx": 0.6, "am_michael": 0.4}``, which speaks in the weighted mean of their style vectors.
The clip's key holds the blend, so changing a weight speaks the lines again and nothing else does.

**Another voice.** Kokoro is the voice that ships, and any object that keeps the :class:`Speaker`
protocol speaks a lesson in its place: words in, a clip and each word's time out. A product brings
one as it brings its app, by passing it as ``Lesson.voice``; a hosted voice reads its key from the
environment itself, and nothing in this package holds one. A line may also name a ``file`` a person
recorded, played in place of the voice's and levelled as a clip is; its words share its time.

    python -m pageant.narrate "A line." --voice af_heart --voice am_onyx   # two readings, side by side
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import math
import os
import re
import shutil
import sys
import urllib.request
import wave
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import numpy as np

from pageant.pronounce import spoken

#: The half-precision model file of ``model-files-v1.1``, which reports each phoneme's duration (its outputs
#: are ``waveform`` and ``duration``) and speaks as fast as the int8 file of v1.0 did; that release's
#: ``voices-v1.0.bin`` is v1.0's, byte for byte.
RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
MODEL = "kokoro-v1.0.fp16.onnx"
VOICES = "voices-v1.0.bin"
DIGESTS = {
    MODEL: "f3a290d384fbb27966d462905c71a46cef9e5fd00516b40df32a0b4afe77ac96",
    VOICES: "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}
#: Where each clip's spoken words and their times are kept, beside its ``.wav``.
WORDS_SUFFIX = ".words.json"
#: The speeds Kokoro speaks at: half as fast as it would, to twice as fast.
SPEEDS = (0.5, 2.0)
#: The ISO 639-2 code an audio track is tagged with, by a language tag's first part, Kokoro's among them.
TRACK_LANGUAGES = {
    "en": "eng", "es": "spa", "fr": "fra", "de": "deu", "it": "ita", "pt": "por", "ja": "jpn",
    "hi": "hin", "zh": "zho", "cmn": "zho", "nl": "nld", "pl": "pol", "uk": "ukr", "ko": "kor",
}  # fmt: skip


def track_language(language: str) -> str:
    """The audio track's language tag for a lesson's ``language`` (``en-us`` is ``eng``); ``und`` if unknown."""

    return TRACK_LANGUAGES.get(language.lower().replace("_", "-").split("-")[0], "und")


def check_speed(speed: float, where: str = "A lesson's speed") -> float:
    """``speed``, or ``ValueError`` if Kokoro cannot speak at it."""

    if isinstance(speed, bool) or not isinstance(speed, int | float) or not SPEEDS[0] <= speed <= SPEEDS[1]:
        raise ValueError(f"{where} is from {SPEEDS[0]:g} to {SPEEDS[1]:g}, as Kokoro speaks, not {speed!r}.")
    return float(speed)


@dataclass(frozen=True)
class Said:
    """What a voice said: each word it was given, with its start and end in the clip, and whether those
    times are the voice's own (``False``: the clip's time shared over the words)."""

    words: tuple[tuple[str, float, float], ...]
    timed: bool


@runtime_checkable
class Speaker(Protocol):
    """A voice a lesson is spoken in. Kokoro's (:class:`Voice`) ships; a product brings another as an object.

    ``identity`` names everything that changes how a line sounds at ``speed``: the engine, its model,
    the voice and its language, so the cache keeps a clip by it and never plays one another voice
    spoke. ``say`` writes ``words`` as a WAV file of 16-bit samples at ``path``, at ``speed``, and
    answers each of the words (split on spaces, as given) with its time in the clip.
    """

    def identity(self, speed: float) -> str: ...

    def say(self, words: str, path: Path, speed: float) -> Said: ...


@dataclass(frozen=True)
class Word:
    """A word of a line as written, and when the voice said it, in seconds from the clip's start."""

    text: str
    start: float
    end: float


@dataclass(frozen=True)
class Clip:
    file: Path
    seconds: float
    #: Each word of the line as written, in order, with its time in the clip.
    words: tuple[Word, ...] = ()
    #: Whether the voice reported its words' times; ``False`` when they were shared out by phonemes.
    timed: bool = True

    def at(self, phrase: str) -> float:
        """When the first word of ``phrase`` is said, in seconds from the clip's start.

        ``phrase`` is matched against the written words, ignoring case and punctuation; ``ValueError``
        names it when the line does not hold it.
        """

        wanted = [_bare(word) for word in phrase.split() if _bare(word)]
        have = [_bare(word.text) for word in self.words]
        for index in range(len(have) - len(wanted) + 1):
            if wanted and have[index : index + len(wanted)] == wanted:
                return self.words[index].start
        raise ValueError(f"the line {' '.join(w.text for w in self.words)!r} does not say {phrase!r}")


def _bare(word: str) -> str:
    """A word as its two forms are compared: lower case, letters and digits only."""

    return re.sub(r"[\W_]+", "", word.lower())


def align(written: Sequence[str], said: Sequence[str]) -> list[tuple[int, int]]:
    """For each written word, the span of ``said`` words (first index, one past the last) that stand for it.

    The two are compared as bare words (``difflib``). A run that differs is shared between its written
    words in order, each taking at least one said word (a word said in three, "sigrix.io", takes all
    three); a said word with no written one (a word the ``spoken`` form adds) joins the written word
    before it. ``ValueError`` when a written word is not said at all, or nothing is.
    """

    if not written:
        return []
    if not said:
        raise ValueError("nothing is said for the line's words")
    spans: list[list[int]] = [[-1, -1] for _ in written]
    lead = -1  # said words before the first written one, which that word takes
    matcher = difflib.SequenceMatcher(a=[_bare(w) for w in written], b=[_bare(w) for w in said], autojunk=False)
    for tag, a0, a1, b0, b1 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(a1 - a0):
                spans[a0 + offset] = [b0 + offset, b0 + offset + 1]
        elif tag == "replace":
            count, length = a1 - a0, b1 - b0
            for offset in range(count):
                first = b0 + min(offset * length // count, length - 1)
                last = b0 + max((offset + 1) * length // count, first - b0 + 1)
                spans[a0 + offset] = [first, last]
        elif tag == "delete":
            missing = " ".join(written[a0:a1])
            raise ValueError(f"the written words {missing!r} are not said in {' '.join(said)!r}")
        elif a0 > 0:  # insert: words said that nothing written stands for join the written word before them
            spans[a0 - 1][1] = b1
        else:
            lead = b0
    if lead >= 0:
        spans[0][0] = lead
    return [(first, last) for first, last in spans]


def spoken_word_times(
    words: Sequence[str], phonemes: Sequence[tuple[str, float, float]], seconds: float, counts: Sequence[int]
) -> tuple[list[tuple[float, float]], bool]:
    """When each of ``words`` was said, from the voice's phoneme timings, and whether they were the voice's.

    The phonemes fall into words on the spaces between them, a group of punctuation alone joining the
    word before it. The voice runs some words together ("of the" is one group): the words are laid over
    the groups in order, each group taking the run of words whose phoneme ``counts`` come nearest its own,
    and a run of several splits its group at the voice's phonemes by those counts, so every time is still
    the voice's. When there are more groups than words (or the voice reported no timings), the line's
    spoken phonemes, or its whole length, are shared over the words by ``counts``, and the times are not
    the voice's.
    """

    groups: list[list[tuple[str, float, float]]] = [[]]
    for phoneme in phonemes:
        if phoneme[0].isspace():
            if groups[-1]:
                groups.append([])
            continue
        groups[-1].append(phoneme)
    groups = [group for group in groups if group]
    merged: list[list[tuple[str, float, float]]] = []
    for group in groups:
        if merged and not any(_is_sound(char) for char, _, _ in group):
            merged[-1].extend(group)
        else:
            merged.append(group)
    if words and 0 < len(merged) <= len(words):
        times = []
        for group, run in zip(
            merged, _runs([sum(map(_is_sound, (p[0] for p in g))) for g in merged], counts), strict=True
        ):
            said = [phoneme for phoneme in group if _is_sound(phoneme[0])] or group
            times += _split(said, run)
        return times, True
    sounds = [p for p in phonemes if _is_sound(p[0])]
    start = sounds[0][1] if sounds else 0.0
    end = sounds[-1][2] if sounds else seconds
    total = sum(max(1, count) for count in counts) or 1
    times, at = [], start
    for count in counts:
        length = (end - start) * max(1, count) / total
        times.append((at, at + length))
        at += length
    return times, False


def _runs(groups: Sequence[int], counts: Sequence[int]) -> list[list[int]]:
    """``counts`` cut into ``len(groups)`` runs in order, one or more each, each run's sum nearest its group's."""

    words, size = len(counts), len(groups)
    best: dict[tuple[int, int], tuple[int, int]] = {(0, 0): (0, 0)}  # (groups, words) -> (cost, last run's start)
    for group in range(1, size + 1):
        for end in range(group, words - (size - group) + 1):
            options = [
                (best[(group - 1, start)][0] + abs(groups[group - 1] - sum(counts[start:end])), start)
                for start in range(group - 1, end)
                if (group - 1, start) in best
            ]
            best[(group, end)] = min(options)
    runs, end = [], words
    for group in range(size, 0, -1):
        start = best[(group, end)][1]
        runs.append(list(counts[start:end]))
        end = start
    return runs[::-1]


def _split(said: Sequence[tuple[str, float, float]], counts: Sequence[int]) -> list[tuple[float, float]]:
    """One group's phonemes cut into its words' times at the phonemes, by each word's share of ``counts``."""

    if len(counts) == 1:
        return [(said[0][1], said[-1][2])]
    total, cuts, at = sum(counts) or 1, [0], 0
    for count in counts[:-1]:
        at += count
        cuts.append(min(len(said) - 1, max(cuts[-1] + 1, round(at * len(said) / total))))
    cuts.append(len(said))
    times = []
    for first, stop in zip(cuts, cuts[1:], strict=False):
        if stop > first:
            times.append((said[first][1], said[stop - 1][2]))
        else:  # more words than phonemes: a word of no time at the last one's end
            times.append((times[-1][1] if times else said[0][1],) * 2)
    return times


def _is_sound(phoneme: str) -> bool:
    """Whether a phoneme is said: not a space and not punctuation."""

    return bool(phoneme.strip()) and phoneme not in ",.!?;:—…\"()-'“”"


def cache_folder() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "pageant"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch_model(folder: Path) -> Path:
    """The model's folder, with both files in it, each fetched once and checked."""

    folder.mkdir(parents=True, exist_ok=True)
    for name, digest in DIGESTS.items():
        path = folder / name
        if path.exists() and _sha256(path) == digest:
            continue
        sys.stderr.write(f"Fetching the voice model's {name} from {RELEASE}\n")
        partial = path.with_name(name + ".part")
        # A fixed https address, the project's own release.
        with urllib.request.urlopen(RELEASE + name, timeout=120) as response, partial.open("wb") as out:  # noqa: S310
            shutil.copyfileobj(response, out, 1 << 20)
        if _sha256(partial) != digest:
            partial.unlink()
            raise RuntimeError(f"{name} from {RELEASE} does not match its SHA-256, so it was not kept.")
        partial.replace(path)
    return folder


def _write_wav(path: Path, audio: np.ndarray, rate: int) -> None:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm.tobytes())


#: How many places a blend's shares are rounded to, so the same blend spelled with weights that differ
#: only by a rounding error (``0.7, 0.2, 0.1`` against ``7, 2, 1``) keeps its key, and so its clips.
PLACES = 6


def blend(voices: Mapping[str, float]) -> dict[str, float]:
    """A blend's voices, each with its share of one, in the order of their names.

    The weights are relative: ``{"am_onyx": 60, "am_michael": 40}`` and ``{"am_onyx": 0.6,
    "am_michael": 0.4}`` are one blend, at 0.6 and 0.4. A voice with no weight is left out, so is one
    whose share rounds away to nothing. Raises ``ValueError`` for a name that is not a string, a
    weight that is not a finite number of zero or more, or a blend with no voice in it.
    """

    wanted: dict[str, float] = {}
    for name, weight in voices.items():
        if not isinstance(name, str) or not name:
            raise ValueError(f"A voice in a blend is named by a string, not {name!r}.")
        if not isinstance(weight, int | float) or not math.isfinite(weight) or weight < 0:
            raise ValueError(f"The weight of {name} in a blend is a number of zero or more, not {weight!r}.")
        if weight:
            wanted[name] = float(weight)
    total = sum(wanted.values())
    shares = {name: share for name, weight in sorted(wanted.items()) if (share := round(weight / total, PLACES))}
    if not shares:
        raise ValueError("A blend needs a voice with a weight above zero.")
    return shares


class Voice:
    """One voice, or a blend of several, loaded the first time it has a line to say.

    A blend is a mapping of voice names to weights (``blend``): it speaks in the weighted mean of its
    voices' style vectors, and ``name`` holds its shares, so what a clip is cached by tells it from
    each voice in it. A blend of one voice is that voice.
    """

    def __init__(
        self,
        name: str | Mapping[str, float] = "af_heart",
        speed: float = 1.0,
        lang: str = "en-us",
        model: Path | None = None,
    ) -> None:
        #: The shares of a blend of two voices or more; empty for one voice, which ``name`` is.
        self.shares: dict[str, float] = {}
        if isinstance(name, str):
            self.name = name
        else:
            shares = blend(name)
            if len(shares) == 1:
                self.name = next(iter(shares))
            else:
                self.shares = shares
                self.name = "blend:" + json.dumps(shares, separators=(",", ":"))
        self.speed, self.lang = speed, lang
        #: A model file of Kokoro's other than the pinned one, to hear a line in: its digest names its clips.
        self.model = model
        self._digest = ""
        self._kokoro: Any = None

    def kokoro(self) -> Any:
        if self._kokoro is None:
            from kokoro_onnx import Kokoro  # heavy: loaded only when a line has to be spoken

            folder = fetch_model(cache_folder() / "kokoro")
            self._kokoro = Kokoro(str(self.model or folder / MODEL), str(folder / VOICES))
        return self._kokoro

    def identity(self, speed: float | None = None) -> str:
        """The model file, the voice (one voice's own name, or a blend's shares), the speed and language."""

        if not self._digest:
            self._digest = _sha256(self.model)[:16] if self.model else model_digest()
        return f"{self._digest}|{self.name}|{self.speed if speed is None else speed}|{self.lang}"

    def _style_of(self, name: str) -> np.ndarray:
        try:
            return np.asarray(self.kokoro().get_voice_style(name), dtype=np.float32)
        except KeyError:
            # What Kokoro says of a voice it has not, for the voice a line is spoken in by name.
            raise ValueError(f"Voice {name} not found in available voices") from None

    def style(self) -> np.ndarray:
        """The blend's style vector: its voices' own, each taken at its share and added."""

        styles = [self._style_of(name) * share for name, share in self.shares.items()]
        blended: np.ndarray = np.sum(styles, axis=0, dtype=np.float32)
        return blended

    def say(self, words: str, path: Path, speed: float | None = None) -> Said:
        """Speak ``words`` into ``path`` (at ``speed``, or the voice's own), and answer each word said with
        its start and end in the clip.

        The times are the model's own (``create_timed``); a model file that reports none has them
        shared out by phonemes, and says so (``Said.timed``).
        """

        voice = self.style() if self.shares else self.name
        kokoro = self.kokoro()
        speed = self.speed if speed is None else speed
        audio, rate, timings = kokoro.create_timed(words, voice=voice, speed=speed, lang=self.lang)
        # A short fade at each end, so no clip starts or stops with a click.
        ramp = min(len(audio) // 4, int(rate * 0.012))
        if ramp:
            audio[:ramp] *= np.linspace(0, 1, ramp)
            audio[-ramp:] *= np.linspace(1, 0, ramp)
        _write_wav(path, audio, rate)
        said = words.split()
        phonemes = [(str(t.phoneme), float(t.start), float(t.end)) for t in timings]
        times, timed = spoken_word_times(said, phonemes, len(audio) / rate, [self._sounds(word) for word in said])
        return Said(tuple((word, a, b) for word, (a, b) in zip(said, times, strict=True)), timed and bool(phonemes))

    def _sounds(self, word: str) -> int:
        """How many phonemes the voice says for ``word``, which a line's time is shared by when it has no
        timings of its own; its letters, where the voice cannot phonemize."""

        try:
            return max(1, sum(1 for phoneme in self.phonemes(word) if _is_sound(phoneme)))
        except Exception:  # noqa: BLE001 - a stand-in voice, or a tokenizer that refuses the word
            return max(1, len(_bare(word)))

    def phonemes(self, words: str) -> str:
        return str(self.kokoro().tokenizer.phonemize(words, lang=self.lang))


def model_digest() -> str:
    """What the model file is, for a clip's name: a clip another file spoke is never played for this one."""

    return DIGESTS[MODEL][:16]


def clip_name(voice: Speaker, words: str, speed: float | None = None) -> str:
    """A clip's name in the cache: all that makes the voice sound as it does (``Speaker.identity``: for
    Kokoro, the model file, the voice, its speed and language), and the words it says."""

    said = voice.identity(speed) if speed is not None else voice.identity(getattr(voice, "speed", 1.0))
    return hashlib.sha256(f"{said}|{words}".encode()).hexdigest()[:20]


def _shared(words: Sequence[str], seconds: float) -> list[tuple[float, float]]:
    """``seconds`` shared over ``words`` by their letters, for a clip whose voice gave no word times."""

    counts = [max(1, len(_bare(word))) for word in words]
    total, at, times = sum(counts) or 1, 0.0, []
    for count in counts:
        times.append((at, at + seconds * count / total))
        at += seconds * count / total
    return times


def _take(file: Path) -> Path:
    """A recording a person made, as a WAV file of 16-bit samples the mix reads: the file itself if it is
    one, else a copy ffmpeg makes in the cache, named by its bytes."""

    try:
        with wave.open(str(file), "rb") as clip:
            if clip.getsampwidth() == 2:
                return file
    except (wave.Error, EOFError):
        pass
    out = cache_folder() / "takes" / f"{_sha256(file)[:20]}.wav"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        from pageant import mixdown  # ffmpeg, which only recording needs

        partial = out.with_name(out.stem + ".part.wav")
        mixdown.ffmpeg("-i", str(file), "-ac", "1", "-c:a", "pcm_s16le", str(partial))
        partial.replace(out)
    return out


def _seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as clip:
        return clip.getnframes() / clip.getframerate()


def speak(
    lines: Mapping[str, Mapping[str, Any]],
    voice: Speaker,
    pronounce: Mapping[str, str] | None = None,
    speed: float = 1.0,
) -> dict[str, Clip]:
    """A clip for every line: its ``spoken`` words where it has them, else its ``text``, each word the
    lesson respells for the voice (``pronounce``, ``pronounce.py``) said as it says, with each written
    word's time in it; at the line's own ``speed``, else ``speed``.

    A line that names a ``file`` plays that recording instead, its words sharing its time. Every
    other line is matched word for written word before any is spoken, so a line whose two forms
    cannot be matched stops the lesson naming it, before the voice is loaded.
    """

    folder = cache_folder() / "voice"
    folder.mkdir(parents=True, exist_ok=True)
    plans = {}
    clips: dict[str, Clip] = {}
    for key, line in lines.items():
        written = line["text"].split()
        if line.get("file"):
            take = _take(Path(line["file"]))
            seconds = _seconds(take)
            times = _shared(written, seconds)
            clips[key] = Clip(
                take, seconds, tuple(Word(t, a, b) for t, (a, b) in zip(written, times, strict=True)), False
            )
            continue
        before = (line.get("spoken") or line["text"]).split()
        words = spoken(" ".join(before), pronounce or {})
        try:
            # Written to what the line says, then what it says to what the voice is given, respelled.
            first = align(written, before)
            second = align(before, words.split())
        except ValueError as unmatched:
            raise ValueError(f"The line {key!r} cannot be timed word for written word: {unmatched}") from None
        at = check_speed(line["speed"], f"The line {key!r}'s speed") if "speed" in line else speed
        plans[key] = (written, words, [(second[a][0], second[b - 1][1]) for a, b in first], at)
    for key, (written, words, spans, at) in plans.items():
        path = folder / f"{clip_name(voice, words, at)}.wav"
        sidecar = path.with_name(path.stem + WORDS_SUFFIX)
        if not path.exists() or not sidecar.exists():
            _keep(voice.say(words, path, at), words, sidecar)
        record = json.loads(sidecar.read_text(encoding="utf-8"))
        times = [(float(start), float(end)) for _, start, end in record["words"]]
        seconds = _seconds(path)
        timed_words = tuple(
            Word(text, times[first][0], times[last - 1][1]) for text, (first, last) in zip(written, spans, strict=True)
        )
        clips[key] = Clip(path, seconds, timed_words, bool(record.get("timed")))
    return {key: clips[key] for key in lines}


def _keep(said: Said, words: str, sidecar: Path) -> None:
    """Write what a voice said beside its clip, once it has answered each word it was given."""

    if [word for word, _, _ in said.words] != words.split():
        raise ValueError(f"The voice answered {len(said.words)} words for the {len(words.split())} of {words!r}.")
    record = {"timed": said.timed, "words": [[word, round(a, 3), round(b, 3)] for word, a, b in said.words]}
    sidecar.write_text(json.dumps(record), encoding="utf-8")


def readings(out: Path, voices: Sequence[str]) -> list[Path]:
    """Where each voice's reading of a line is written: ``out`` for one voice, else ``out`` named for each."""

    if len(voices) == 1:
        return [out]
    return [out.with_name(f"{out.stem}.{re.sub(r'[^A-Za-z0-9_.-]+', '-', name)}{out.suffix}") for name in voices]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Speak one line, to hear it and see when the voice says each word; in several voices, "
        "each reading beside the others, to choose a product's voice."
    )
    parser.add_argument("words")
    parser.add_argument("--voice", action="append", help="a Kokoro voice; give it again for another (af_heart)")
    parser.add_argument("--model", type=Path, help="a Kokoro model file to speak with, in place of the pinned one")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--lang", default="en-us")
    parser.add_argument("--out", type=Path, default=Path("line.wav"))
    args = parser.parse_args(argv)
    names = args.voice or ["af_heart"]
    check_speed(args.speed, "--speed")
    for name, path in zip(names, readings(args.out, names), strict=True):
        voice = Voice(name, speed=args.speed, lang=args.lang, model=args.model)
        said = voice.say(args.words, path)
        sys.stdout.write(f"{path}: {name}, {_seconds(path):.2f} s\n{voice.phonemes(args.words)}\n")
        for word, start, end in said.words:
            sys.stdout.write(f"{start:6.2f} {end:6.2f}  {word}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
