"""A silent lesson's sound: the narration, a click for each click, and the music under them.

Each narration clip is levelled to the same loudness and starts where its caption appears;
the music (``music.py``) ducks under the voice, about 10 dB under it in a pause and about
15 dB under it while it speaks. The mix is then set to the lesson's loudness in two passes
(``loudness.py``): -16 LUFS, the level web players expect, unless the lesson says otherwise,
its peaks kept 2 dB under full scale, and muxed beside the untouched picture.

The music is Pageant's own bed unless the lesson says (``Lesson.music``): nothing, a bed of its own
in another key and tempo (``music.Seeded``), an audio file, looped to the video's length and faded
out, or a function of its own that makes the track as ``music.compose`` does. Each is mixed at the
lesson's ``music_level``, 0.14 of full scale unless it says, which the track is expected to be made
for: a full-scale track, as the bed is. Each key typed is a soft tick beside each click. And the
duck is how deep the voice presses the music down (``Lesson.duck``): a tutorial's, which takes a
steady tone about 4 dB down while a line is spoken, unless the lesson asks for more or less. A film
whose music is the point ducks it less.
"""

from __future__ import annotations

import os
import subprocess
import wave
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

import numpy as np

from pageant import loudness, music
from pageant.music import Score

RATE = 48_000
VOICE_RMS_DB = -20.0
#: How hard the compressor that ducks the music presses, once the voice is over its threshold.
RATIO = 4
#: How deep the music is ducked unless a lesson says: 1, which sets the compressor's threshold at half of
#: the level each clip of narration is normalised to (``VOICE_RMS_DB``), and takes a steady tone about
#: 4 dB down while a line is spoken. A lesson's ``duck`` is a multiple of it: each more halves the
#: threshold again, and takes it about 4.5 dB further, and 0 does not duck at all.
DUCK = 1.0
#: The deepest duck a lesson may ask for, about 27 dB: the compressor's threshold is not to go lower
#: than ffmpeg takes (0.001).
MOST_DUCK = 6.0
#: How far under full scale the music is mixed unless a lesson says (``Lesson.music_level``): the share of
#: the track's own level that is kept, so a full-scale track sits 17 dB down.
MUSIC_LEVEL = 0.14
#: How long a file's music takes to fade out at the video's end, in seconds, or half the video if it is shorter.
FADE_OUT = 4.0


def check_duck(duck: float) -> float:
    """``duck``, or ``ValueError`` if the compressor cannot make it: from 0 to ``MOST_DUCK`` times the default's depth."""

    if not 0 <= duck <= MOST_DUCK:
        raise ValueError(
            f"The music is ducked from 0 (not at all) to {MOST_DUCK:g} times a tutorial's depth, not {duck!r}."
        )
    return duck


def check_level(level: float) -> float:
    """``level``, or ``ValueError`` if it is not a share of the track's level above 0 and up to 1."""

    if not 0 < level <= 1:
        raise ValueError(
            f"The music's level is the share of the track kept, over 0 and up to 1 (``music=None`` is none), not {level!r}."
        )
    return level


def threshold(duck: float) -> float:
    """Where the compressor starts to press, as a share of full scale: the narration's level, halved once for each of ``duck``."""

    return float(10 ** (VOICE_RMS_DB / 20) / 2**duck)


def _ducked(level: float, duck: float) -> str:
    """The music (input 1) at ``level``, pressed down by the voice (``[key]``): ends at ``[ducked]``."""

    # A ratio of 1 presses nothing, whatever the threshold: ffmpeg's compressor passes the music as it is.
    ratio = RATIO if duck else 1
    return (
        f"[1:a]{STEREO},volume={level:g}[bed];"
        f"[bed][key]sidechaincompress=threshold={threshold(duck):g}:ratio={ratio}:attack=40:release=700[ducked]"
    )


STEREO = "aformat=sample_fmts=fltp:channel_layouts=stereo"


def graph(*, music: bool = True, duck: float = DUCK, level: float = MUSIC_LEVEL) -> str:
    """The filter graph that mixes the narration (input 0), the music if there is any (input 1), and the clicks.

    The voice keys a compressor that ducks the music: ``duck`` is how deep, ``0`` not at all, and
    ``DUCK`` the depth it has always been; ``level`` is how much of the track is kept before it.
    With no ``music`` there is nothing to duck.
    """

    stereo = STEREO
    if not music:
        return f"[0:a]{stereo}[voice];[1:a]{stereo}[click];[voice][click]amix=inputs=2:normalize=0:duration=first[mix]"
    return (
        f"[0:a]{stereo},asplit=2[voice][key];"
        f"{_ducked(level, duck)};"
        f"[2:a]{stereo}[click];"
        "[voice][ducked][click]amix=inputs=3:normalize=0:duration=first[mix]"
    )


def bed_graph(*, duck: float = DUCK, level: float = MUSIC_LEVEL) -> str:
    """The filter graph that makes the music as the mix hears it, ducked by the voice, and nothing else."""

    return f"[0:a]{STEREO}[key];{_ducked(level, duck)}"


#: The graph of a lesson with the bed and the depth and level it has always had: the music's level, and how far the
#: voice ducks it, over the narration, the music and the clicks, in that order.
GRAPH = graph()


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as clip:
        rate, channels = clip.getframerate(), clip.getnchannels()
        data = np.frombuffer(clip.readframes(clip.getnframes()), "<i2").astype(np.float64) / 32768
    return data.reshape(-1, channels).mean(axis=1), rate


def write_wav(path: Path, audio: np.ndarray) -> None:
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(pcm.tobytes())


def resample(audio: np.ndarray, source: int) -> np.ndarray:
    """Band-limited resampling to 48 kHz by FFT: enough for speech made at 24 kHz."""

    if source == RATE:
        return audio
    n = round(len(audio) * RATE / source)
    return np.asarray(np.fft.irfft(np.fft.rfft(audio), n) * (n / len(audio)))


def click_sound(release: bool, rng: np.random.Generator) -> np.ndarray:
    """A soft mouse click: a short tick and a damped blip, a little lower and quieter on release."""

    t = np.arange(int(0.035 * RATE)) / RATE
    tick = rng.standard_normal(len(t)) * np.exp(-t / 0.0015)
    blip = np.sin(2 * np.pi * (1500 if release else 1900) * t) * np.exp(-t / 0.005)
    sound = np.diff(0.5 * tick + blip, prepend=0.0)
    return np.asarray(sound / np.abs(sound).max() * (0.10 if release else 0.16))


def key_sound(rng: np.random.Generator) -> np.ndarray:
    """A soft tick for a key typed: shorter and quieter than a click, at a pitch that varies a little from key to key."""

    t = np.arange(int(0.02 * RATE)) / RATE
    tick = rng.standard_normal(len(t)) * np.exp(-t / 0.001)
    blip = np.sin(2 * np.pi * rng.uniform(2300, 3100) * t) * np.exp(-t / 0.003)
    sound = np.diff(0.6 * tick + blip, prepend=0.0)
    return np.asarray(sound / np.abs(sound).max() * rng.uniform(0.04, 0.07))


class BedLevel(NamedTuple):
    """How far under the voice the music sat, in dB: while it spoke, and between its lines (``None`` where there was none)."""

    speaking: float | None
    between: float | None


def _db(power: float) -> float:
    return round(10 * float(np.log10(max(power, 1e-12))), 1)


def bed_level(stem: np.ndarray, voiced: Sequence[tuple[float, float]]) -> BedLevel:
    """What ``stem``, the music as the mix hears it (samples by channels), sits at in dB under the voice.

    The narration's clips are each levelled to ``VOICE_RMS_DB``, so the voice is held to that: the music's
    power while a line is spoken, and between the lines, against it. The first and last frames are part
    of the music, so a fade in and out is in what is read.
    """

    power = (stem**2).mean(axis=1)
    speaking = np.zeros(len(power), dtype=bool)
    for start, end in voiced:
        speaking[max(0, int(start * RATE)) : max(0, int(end * RATE))] = True

    def under(mask: np.ndarray) -> float | None:
        return _db(float(power[mask].mean())) - VOICE_RMS_DB if mask.any() else None

    return BedLevel(under(speaking), under(~speaking))


def place(track: np.ndarray, sound: np.ndarray, at: float) -> None:
    start = int(max(0.0, at) * RATE)
    end = min(len(track), start + len(sound))
    if end > start:
        track[start:end] += sound[: end - start]


def _bed(source: Score, seconds: float, work: Path) -> Path | None:
    """The music as a 48 kHz stereo WAV in ``work`` for ffmpeg to mix, or ``None`` where there is none.

    A function makes its track for ``seconds`` and is held to what the mix takes (``music.checked``);
    a file is decoded by ffmpeg, whatever it is, looped for as long as the mix needs and faded out at
    the end, as long as a bed's fade is.
    """

    if source is None:
        return None
    wav = work / "music.wav"
    if callable(source):
        music.write_track(wav, music.checked(source(seconds), "The lesson's music"))
    else:
        fade = min(FADE_OUT, seconds / 2)
        ffmpeg(
            *("-stream_loop", "-1", "-i", os.fspath(source), "-vn", "-t", f"{seconds:.3f}"),
            *("-af", f"afade=t=out:st={seconds - fade:.3f}:d={fade:.3f}"),
            *("-ar", str(RATE), "-ac", "2", "-c:a", "pcm_s16le", str(wav)),
        )
    return wav


def mix(
    voice: Sequence[tuple[float, Path]],
    clicks: Sequence[float],
    seconds: float,
    picture: Path,
    out: Path,
    work: Path,
    target: float = loudness.WEB,
    *,
    music: Score = music.compose,
    duck: float = DUCK,
    level: float = MUSIC_LEVEL,
    keys: Sequence[float] = (),
    voiced: Sequence[tuple[float, float]] = (),
) -> BedLevel | None:
    """``out``: ``picture`` with the narration clips at their times, the clicks, the typing, and the music, at ``target`` LUFS.

    ``music`` is what plays under them (``Lesson.music``): the bed unless it says, ``None`` for none,
    the path of an audio file, or a function of a length in seconds that returns the track. It is
    mixed for ``seconds`` and a second more, with ``level`` of it kept, and ``duck`` is how deep the voice
    presses it down, ``DUCK`` being a tutorial's. ``keys`` are when each key was typed, and ``voiced`` when
    the voice spoke, which is what the answer is read against: how far under the voice the music sat
    (``BedLevel``), or ``None`` where there is no music.
    """

    check_duck(duck)
    check_level(level)
    total = int(seconds * RATE) + RATE
    narration = np.zeros(total)
    for at, file in voice:
        clip, rate = read_wav(file)
        clip = resample(clip, rate)
        clip *= 10 ** (VOICE_RMS_DB / 20) / (np.sqrt(np.mean(clip**2)) or 1.0)
        place(narration, clip, at)
    rng = np.random.default_rng(3)
    clicking = np.zeros(total)
    for at in clicks:
        place(clicking, click_sound(False, rng), at)
        place(clicking, click_sound(True, rng), at + 0.07)
    ticking = np.random.default_rng(4)
    for at in keys:
        place(clicking, key_sound(ticking), at)
    write_wav(work / "narration.wav", narration)
    write_wav(work / "clicks.wav", clicking)
    bed = _bed(music, seconds + 1, work)
    mixed = work / "mix.wav"
    # Kept in floating point until it is levelled, so a sum over full scale is not clipped first.
    ffmpeg(
        *("-i", str(work / "narration.wav")),
        *(("-i", str(bed)) if bed is not None else ()),
        *("-i", str(work / "clicks.wav")),
        *(
            "-filter_complex",
            graph(music=bed is not None, duck=duck, level=level),
            "-map",
            "[mix]",
            "-c:a",
            "pcm_f32le",
            str(mixed),
        ),
    )
    report = ffmpeg_report("-i", str(mixed), "-af", loudness.first_pass(target), "-f", "null", "-")
    leveller = loudness.second_pass(target, loudness.measured(report))
    ffmpeg(
        *("-i", str(picture), "-i", str(mixed), "-af", f"{leveller},aresample=48000"),
        *("-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k"),
        *("-shortest", "-movflags", "+faststart", str(out)),
    )
    if bed is None:
        return None
    stem = work / "ducked.wav"
    ffmpeg(
        *("-i", str(work / "narration.wav"), "-i", str(bed)),
        *("-filter_complex", bed_graph(duck=duck, level=level), "-map", "[ducked]", "-c:a", "pcm_f32le", str(stem)),
    )
    return bed_level(_floats(stem), voiced)


def _floats(path: Path) -> np.ndarray:
    """The samples of a 32-bit float stereo WAV ffmpeg wrote, a row for each and a column for each channel."""

    data = path.read_bytes()
    at = 12
    while at + 8 <= len(data):
        name, size = data[at : at + 4], int.from_bytes(data[at + 4 : at + 8], "little")
        if name == b"data":
            return np.frombuffer(data[at + 8 : at + 8 + size], dtype="<f4").astype(np.float64).reshape(-1, 2)
        at += 8 + size + size % 2
    raise RuntimeError(f"ffmpeg wrote no samples to {path}.")


def ffmpeg(*arguments: str) -> None:
    """Run ffmpeg quietly, overwriting its output; a failure raises, with what ffmpeg said."""

    _run("error", arguments)


def ffmpeg_report(*arguments: str) -> str:
    """Run ffmpeg and answer what it reported, which is where a measuring filter prints what it found."""

    return _run("info", arguments)


def _run(level: str, arguments: Sequence[str]) -> str:
    done = subprocess.run(  # noqa: S603 -- ffmpeg, with arguments these modules spell
        ["ffmpeg", "-y", "-hide_banner", "-nostats", "-loglevel", level, *arguments],  # noqa: S607 -- the ffmpeg on PATH
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {done.stderr.strip()}")
    return done.stderr
