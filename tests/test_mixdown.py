"""The mix (``pageant.mixdown``): the music a lesson plays under its voice, and how deep the voice presses it down.

The music was Pageant's bed always, ducked as deep as a tutorial's. A film whose music is the point
(``Lesson.music``, ``Lesson.duck``) plays none, an audio file, or a track of its own, and ducks it less.
These hold the filter graph (the default's the one it always was), what a track is held to before ffmpeg
is asked to mix it, and, in ffmpeg, what ends up in the mix: each kind of music is heard, none is silence,
and a duck of twice the depth takes the music about twice as far down. The sounds are made here, a tone
for the voice and another for the music, so what the mix did to each is read off its spectrum.

The mix takes numpy, which only the record extra installs, and most of these take ffmpeg too, which CI's
studio job installs: without them these are skipped, unless ``PAGEANT_STUDIO_TESTS=required``, as that
job sets it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import wave
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

REQUIRED = os.environ.get("PAGEANT_STUDIO_TESTS") == "required"

try:
    import numpy as np

    from pageant import mixdown
except ModuleNotFoundError as missing:
    if REQUIRED:
        raise
    pytest.skip(f"the mix takes the record extra; {missing.name} is not installed", allow_module_level=True)

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None and not REQUIRED, reason="the mix is made by ffmpeg, which is not on the PATH"
)

RATE = mixdown.RATE
#: The video the sound goes under, in seconds, and when the voice speaks in it, and for how long.
SECONDS, VOICE_AT, VOICE_FOR = 10, 3.0, 4.0
#: The voice and the music are tones of their own, so the mix can be read for each apart.
VOICE_HZ, MUSIC_HZ = 1000, 220
#: What ``_level`` reads of a tone at the music's level in the mix, about 69 dB, and of another band of it,
#: about -32: a tone is heard above this, and a band with nothing in it is under the other.
HEARD, ABSENT = 40, 0


def test_the_default_graph_is_the_one_it_always_was() -> None:
    legacy = (
        "[0:a]aformat=sample_fmts=fltp:channel_layouts=stereo,asplit=2[voice][key];"
        "[1:a]aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.14[bed];"
        "[bed][key]sidechaincompress=threshold=0.05:ratio=4:attack=40:release=700[ducked];"
        "[2:a]aformat=sample_fmts=fltp:channel_layouts=stereo[click];"
        "[voice][ducked][click]amix=inputs=3:normalize=0:duration=first[mix]"
    )

    assert mixdown.graph() == legacy
    assert mixdown.GRAPH == legacy
    assert mixdown.graph(duck=mixdown.DUCK) == legacy


def test_a_duck_halves_the_compressors_threshold_once_for_each_and_none_presses_nothing() -> None:
    def compressor(duck: float) -> str:
        [line] = [part for part in mixdown.graph(duck=duck).split(";") if "sidechaincompress" in part]
        return line

    # The narration is normalised to -20 dBFS, which is 0.1: a tutorial's threshold is half of it.
    assert "threshold=0.05:ratio=4:" in compressor(1)
    assert "threshold=0.025:ratio=4:" in compressor(2)
    assert "threshold=0.0707107:ratio=4:" in compressor(0.5)
    assert "threshold=0.0015625:ratio=4:" in compressor(mixdown.MOST_DUCK)
    assert "ratio=1:" in compressor(0), "a ratio of 1 presses nothing, however low the threshold"


def test_a_mix_with_no_music_is_the_narration_and_the_clicks_alone() -> None:
    graph = mixdown.graph(music=False)

    assert "sidechaincompress" not in graph
    assert "volume=" not in graph
    assert "amix=inputs=2:" in graph
    assert "[1:a]" in graph
    assert "[2:a]" not in graph, "the clicks are the second input where there is no music"


@pytest.mark.parametrize("duck", [0, 0.5, 1, 2, mixdown.MOST_DUCK])
def test_a_duck_the_compressor_can_make_is_taken(duck: float) -> None:
    assert mixdown.check_duck(duck) == duck


@pytest.mark.parametrize("duck", [-0.1, mixdown.MOST_DUCK + 0.1, float("nan"), float("inf")])
def test_a_duck_it_cannot_make_is_refused_with_what_it_can(duck: float) -> None:
    with pytest.raises(ValueError, match=r"ducked from 0 \(not at all\) to 6 times a tutorial's depth"):
        mixdown.check_duck(duck)


def _voice(path: Path) -> Path:
    """The voice's clip: a loud tone, which the mix levels to the narration's own."""

    t = np.arange(int(VOICE_FOR * 24_000)) / 24_000
    _write(path, np.sin(2 * np.pi * VOICE_HZ * t) * 0.5, 24_000)
    return path


def _write(path: Path, samples: np.ndarray, rate: int) -> None:
    """A mono 16-bit WAV."""

    with wave.open(str(path), "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(rate)
        clip.writeframes((samples * 32767).astype("<i2").tobytes())


def _tone(seconds: float, hz: float = MUSIC_HZ) -> np.ndarray:
    """A steady stereo tone near full scale: a track as the bed is."""

    t = np.arange(int(seconds * RATE)) / RATE
    tone = np.sin(2 * np.pi * hz * t) * 0.9
    return np.stack([tone, tone], axis=1)


def _picture(path: Path, seconds: float = SECONDS) -> Path:
    """A video for the sound to go under: a small black one, as long as the film."""

    mixdown.ffmpeg(
        *("-f", "lavfi", "-i", f"color=c=black:s=64x36:r=30:d={seconds}"),
        *("-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)),
    )
    return path


def _floats(path: Path) -> np.ndarray:
    """The samples of the 32-bit float WAV the mix is levelled from, a row for each, a column for each channel."""

    data = path.read_bytes()
    at = 12
    while at + 8 <= len(data):
        name, size = data[at : at + 4], int.from_bytes(data[at + 4 : at + 8], "little")
        if name == b"data":
            return np.frombuffer(data[at + 8 : at + 8 + size], dtype="<f4").reshape(-1, 2)
        at += 8 + size + size % 2
    raise ValueError(f"{path} holds no samples")


def _mixed(
    folder: Path,
    voiced: bool = True,
    seconds: float = SECONDS,
    voice_at: float = VOICE_AT,
    clicks: Sequence[float] = (),
    **options: Any,
) -> tuple[Path, np.ndarray]:
    """``mixdown.mix`` in ``folder`` of a voice speaking from 3 s to 7 s of a 10 s video, as ``options`` say
    (or from ``voice_at`` in a video of ``seconds``); the video it made, and the mix as it was before it was
    levelled."""

    folder.mkdir(exist_ok=True)
    work = folder / "work"
    work.mkdir()
    out = folder / "out.mp4"
    voice = [(voice_at, _voice(folder / "voice.wav"))] if voiced else []
    mixdown.mix(voice, clicks, seconds, _picture(folder / "picture.mp4", seconds), out, work, **options)
    return out, _floats(work / "mix.wav")


def _heard(folder: Path, **options: Any) -> mixdown.BedLevel | None:
    """What ``mixdown.mix`` says of how far under the voice the music sat, for the voice of ``_mixed``."""

    folder.mkdir(exist_ok=True)
    work = folder / "work"
    work.mkdir()
    voice = [(VOICE_AT, _voice(folder / "voice.wav"))]
    spans = [(VOICE_AT, VOICE_AT + VOICE_FOR)]
    return mixdown.mix(
        voice, [], SECONDS, _picture(folder / "picture.mp4"), folder / "out.mp4", work, voiced=spans, **options
    )


def _level(mix: np.ndarray, hz: float, start: float, stop: float) -> float:
    """The mix's level, in dB, in a few hertz about ``hz`` between ``start`` and ``stop`` seconds."""

    part = mix[int(start * RATE) : int(stop * RATE)].mean(axis=1)
    spectrum = np.abs(np.fft.rfft(part * np.hanning(len(part)))) ** 2
    freqs = np.fft.rfftfreq(len(part), 1 / RATE)
    return float(10 * np.log10(spectrum[(freqs >= hz - 20) & (freqs <= hz + 20)].sum() + 1e-30))


def _ducked(mix: np.ndarray) -> float:
    """How many dB under its level before the voice the music is once the voice has settled in."""

    return _level(mix, MUSIC_HZ, 1.0, 2.5) - _level(mix, MUSIC_HZ, 5.0, 6.5)


@needs_ffmpeg
def test_the_music_a_function_makes_is_asked_for_the_videos_length_and_a_second_more_and_is_heard(
    tmp_path: Path,
) -> None:
    asked: list[float] = []

    def score(seconds: float) -> np.ndarray:
        asked.append(seconds)
        return _tone(seconds)

    out, mix = _mixed(tmp_path, music=score)

    assert asked == [SECONDS + 1]
    assert _level(mix, MUSIC_HZ, 1.0, 2.5) > HEARD, "the lesson's own music is in the mix, before the voice"
    assert _level(mix, VOICE_HZ, 4.0, 6.0) > HEARD, "and so is the voice"
    assert len(mix) == pytest.approx((SECONDS + 1) * RATE, abs=RATE // 10)
    assert out.is_file()


@needs_ffmpeg
def test_no_music_leaves_the_voice_alone_in_silence(tmp_path: Path) -> None:
    _, mix = _mixed(tmp_path, music=None)

    assert np.abs(mix[: int((VOICE_AT - 0.1) * RATE)]).max() < 1e-6, "nothing plays before the voice"
    assert np.abs(mix[int((VOICE_AT + VOICE_FOR + 0.1) * RATE) :]).max() < 1e-6, "or after it"
    assert _level(mix, VOICE_HZ, 4.0, 6.0) > HEARD, "the voice is in the mix"


@needs_ffmpeg
@pytest.mark.parametrize("named", [Path, str], ids=["a path", "a string"])
def test_music_given_as_a_file_is_decoded_to_the_mix_whatever_its_rate_and_channels(
    tmp_path: Path, named: Callable[[Path], Any]
) -> None:
    # A mono file at 44.1 kHz, longer than the video: ffmpeg is to make 48 kHz stereo of it, and only what the mix needs.
    rate = 44_100
    score = tmp_path / "score.wav"
    _write(score, np.sin(2 * np.pi * 330 * np.arange(20 * rate) / rate) * 0.9, rate)

    _, mix = _mixed(tmp_path / "mixed", music=named(score))

    assert _level(mix, 330, 1.0, 2.5) > HEARD, "the file is in the mix"
    assert _level(mix, MUSIC_HZ, 1.0, 2.5) < ABSENT, "and the music the lesson did not name is not"
    assert np.abs(mix[:, 0] - mix[:, 1]).max() < 1e-6, "a mono file is in both channels"
    assert len(mix) == pytest.approx((SECONDS + 1) * RATE, abs=RATE // 10), "no longer than the video, as the file is"


@needs_ffmpeg
def test_music_the_lesson_names_is_mixed_at_the_beds_level_not_louder(tmp_path: Path) -> None:
    # The bed's own gain, 0.14, is what any track gets: a tone at 0.9 of full scale is 0.126 in the mix.
    _, mix = _mixed(tmp_path, voiced=False, music=_tone)

    assert float(np.abs(mix).max()) == pytest.approx(0.9 * 0.14, rel=0.02)


@needs_ffmpeg
def test_a_duck_of_twice_the_depth_takes_the_music_about_twice_as_far_down(tmp_path: Path) -> None:
    depths = {}
    for duck in (0, 0.5, 1, 2):
        _, mix = _mixed(tmp_path / f"duck-{duck}", music=_tone, duck=duck)
        depths[duck] = _ducked(mix)
    _, by_default = _mixed(tmp_path / "default", music=_tone)

    assert depths[0] == pytest.approx(0, abs=0.1), "a duck of 0 leaves the music where it was"
    assert depths[1] == pytest.approx(4.0, abs=0.8), "a tutorial's takes a steady tone about 4 dB down"
    assert depths[0.5] / depths[1] == pytest.approx(0.5, abs=0.1)
    assert depths[2] / depths[1] == pytest.approx(2.0, abs=0.3)
    assert _ducked(by_default) == pytest.approx(depths[1], abs=0.05), "no duck given is a duck of 1"


@needs_ffmpeg
def test_a_film_with_music_and_no_one_speaking_is_mixed_all_the_same(tmp_path: Path) -> None:
    out, mix = _mixed(tmp_path, voiced=False, music=_tone)

    assert _ducked(mix) == pytest.approx(0, abs=0.1), "with no voice there is nothing to press it down"
    sound = subprocess.run(  # noqa: S603 -- ffprobe, with arguments this test spells
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name,sample_rate"]  # noqa: S607
        + ["-of", "csv=p=0", str(out)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert sound.stdout.strip() == "aac,48000"


@needs_ffmpeg
def test_music_shorter_than_the_film_plays_once_and_the_film_goes_on_without_it(tmp_path: Path) -> None:
    out, mix = _mixed(tmp_path, voiced=False, music=lambda seconds: _tone(3.0))

    assert _level(mix, MUSIC_HZ, 0.5, 2.5) > HEARD, "it plays from the start of the film"
    assert _level(mix, MUSIC_HZ, 5.0, 9.0) < ABSENT, "and is not played again once it is over"
    length = subprocess.run(  # noqa: S603 -- ffprobe, with arguments this test spells
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    assert float(length.stdout) == pytest.approx(SECONDS, abs=0.1), "the film is as long as it was"


@needs_ffmpeg
def test_music_given_as_a_file_shorter_than_the_film_is_looped_and_faded_out_at_its_end(tmp_path: Path) -> None:
    track = tmp_path / "loop.wav"
    _write(track, _tone(3.0)[:, 0], RATE)

    _, mix = _mixed(tmp_path / "mixed", voiced=False, music=track)

    assert _level(mix, MUSIC_HZ, 5.0, 6.5) > HEARD, "it plays again once it is over"
    assert _level(mix, MUSIC_HZ, 8.0, 9.5) > HEARD
    assert _level(mix, MUSIC_HZ, 10.0, 10.9) < _level(mix, MUSIC_HZ, 5.0, 6.5) - 12, "and fades out at the end"
    assert len(mix) == pytest.approx((SECONDS + 1) * RATE, abs=RATE // 10)


@needs_ffmpeg
def test_a_film_shorter_than_the_fade_is_faded_over_half_of_it(tmp_path: Path) -> None:
    track = tmp_path / "loop.wav"
    _write(track, _tone(5.0)[:, 0], RATE)
    bed = mixdown._bed(track, 2.0, tmp_path)

    assert bed is not None
    with wave.open(str(bed), "rb") as clip:
        samples = np.frombuffer(clip.readframes(clip.getnframes()), "<i2")
    assert len(samples) == 2 * 2 * RATE
    assert abs(samples[: RATE // 2]).max() > 20_000, "the first half is at its level"
    assert abs(samples[-2_000:]).max() < 1_000, "and the end has faded away"


@needs_ffmpeg
@pytest.mark.parametrize("seconds", [0.5, 2, 3])
def test_a_narrated_video_of_a_few_seconds_is_mixed_under_the_bed(tmp_path: Path, seconds: float) -> None:
    # The bed is asked for the video's length and a second more, and raised under four seconds (#8759 in
    # sigrix-io/sigrix), so a video under three stopped in the mix after its film was made and its voice spoken.
    out, mix = _mixed(tmp_path, seconds=seconds, voice_at=0.1)

    assert out.is_file()
    assert len(mix) == pytest.approx((seconds + 1) * RATE, abs=RATE // 10)
    assert np.abs(mix).max() > 0


@needs_ffmpeg
def test_music_that_is_not_there_stops_the_mix_with_what_ffmpeg_said(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match=r"(?s)ffmpeg failed: .*nothing-here\.wav"):
        _mixed(tmp_path, music=tmp_path / "nothing-here.wav")


@pytest.mark.parametrize(
    ("track", "reason"),
    [
        (lambda seconds: np.zeros(int(seconds * RATE)), r"array of shape \(\d+,\); stereo at 48 kHz is \(samples, 2\)"),
        (lambda seconds: np.zeros((2, int(seconds * RATE))), r"array of shape \(2, \d+\); stereo at 48 kHz"),
        (lambda seconds: np.zeros((0, 2)), r"array of shape \(0, 2\); stereo at 48 kHz is \(samples, 2\)"),
        (lambda seconds: np.zeros((int(seconds * RATE), 2), dtype=np.int16), "of int16, not floats between -1 and 1"),
        (lambda seconds: np.full((int(seconds * RATE), 2), np.nan), "samples that are not numbers"),
    ],
    ids=["mono", "channels first", "no samples", "integers", "not a number"],
)
def test_a_track_that_is_not_stereo_floats_is_refused_before_ffmpeg_is_asked_for_anything(
    tmp_path: Path, track: Callable[[float], np.ndarray], reason: str
) -> None:
    # Nothing here takes ffmpeg: the track is held to what the mix takes before it is written for ffmpeg to read.
    work = tmp_path / "work"
    work.mkdir()

    with pytest.raises(ValueError, match=f"The lesson's music .*{reason}"):
        mixdown.mix([], [], 2, tmp_path / "picture.mp4", tmp_path / "out.mp4", work, music=track)

    assert not (work / "music.wav").exists()


def test_a_duck_the_mix_cannot_make_is_refused_before_anything_is_written(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()

    with pytest.raises(ValueError, match="ducked from 0"):
        mixdown.mix([], [], 2, tmp_path / "picture.mp4", tmp_path / "out.mp4", work, duck=7)

    assert list(work.iterdir()) == []


def test_the_graph_keeps_the_share_of_the_music_a_lesson_asks_for_and_no_other_part_changes() -> None:
    assert "volume=0.3[bed]" in mixdown.graph(level=0.3)
    assert mixdown.graph(level=mixdown.MUSIC_LEVEL) == mixdown.GRAPH
    assert mixdown.graph(level=0.3).replace("volume=0.3", "volume=0.14") == mixdown.GRAPH

    ducked = mixdown.bed_graph(duck=2, level=0.3)
    assert ducked.startswith("[0:a]") and ducked.endswith("[ducked]")
    assert "volume=0.3[bed]" in ducked and "threshold=0.025:" in ducked and "amix" not in ducked


@pytest.mark.parametrize("level", [0.01, 0.14, 1])
def test_a_level_that_keeps_some_of_the_track_is_taken(level: float) -> None:
    assert mixdown.check_level(level) == level


@pytest.mark.parametrize("level", [0, -0.1, 1.01, float("nan"), float("inf")])
def test_a_level_that_keeps_none_or_more_than_the_track_is_refused(level: float) -> None:
    with pytest.raises(ValueError, match=r"over 0 and up to 1 \(``music=None`` is none\)"):
        mixdown.check_level(level)


def test_a_key_is_a_soft_tick_quieter_and_shorter_than_a_click_and_not_the_same_each_time() -> None:
    rng = np.random.default_rng(4)
    ticks = [mixdown.key_sound(rng) for _ in range(20)]
    click = mixdown.click_sound(False, np.random.default_rng(3))

    assert all(len(tick) == int(0.02 * RATE) < len(click) for tick in ticks)
    assert all(0.03 < np.abs(tick).max() < 0.08 for tick in ticks)
    assert max(np.abs(tick).max() for tick in ticks) < np.abs(click).max()
    assert len({round(float(np.abs(tick).max()), 4) for tick in ticks}) > 10
    assert (mixdown.key_sound(np.random.default_rng(4)) == ticks[0]).all(), "the same seed, the same tick"


def test_how_far_under_the_voice_the_music_sat_is_read_by_the_second_the_voice_spoke() -> None:
    quiet, loud = 10 ** (-40 / 20), 10 ** (-30 / 20)
    stem = np.full((4 * RATE, 2), loud)
    stem[RATE : 2 * RATE] = quiet

    heard = mixdown.bed_level(stem, [(1.0, 2.0)])

    assert heard.speaking == pytest.approx(-40 - mixdown.VOICE_RMS_DB, abs=0.1)
    assert heard.between == pytest.approx(-30 - mixdown.VOICE_RMS_DB, abs=0.1)
    assert mixdown.bed_level(stem, []).speaking is None, "no one spoke"
    assert mixdown.bed_level(stem, [(0.0, 4.0)]).between is None, "no pause"


@needs_ffmpeg
def test_the_music_is_kept_at_the_share_a_lesson_asks_for(tmp_path: Path) -> None:
    _, half = _mixed(tmp_path / "half", voiced=False, music=lambda seconds: _tone(seconds), level=0.07)
    _, whole = _mixed(tmp_path / "whole", voiced=False, music=lambda seconds: _tone(seconds))

    assert _level(whole, MUSIC_HZ, 1.0, 5.0) - _level(half, MUSIC_HZ, 1.0, 5.0) == pytest.approx(6.0, abs=0.5)


@needs_ffmpeg
def test_the_mix_says_how_far_under_the_voice_the_music_sat_while_it_spoke_and_between_lines(tmp_path: Path) -> None:
    heard = _heard(tmp_path, music=lambda seconds: _tone(seconds))

    assert heard is not None and heard.speaking is not None and heard.between is not None
    # A tone of 0.9 kept at 0.14 is about -20 dBFS in power, and the voice is at -20: the music sat about even
    # with the voice between lines, before the voice pressed it down.
    assert heard.speaking < heard.between - 2, "the voice ducks the music"
    assert -30 < heard.between < 0


@needs_ffmpeg
def test_a_mix_with_no_music_says_nothing_of_it(tmp_path: Path) -> None:
    assert _heard(tmp_path, music=None) is None


@needs_ffmpeg
def test_each_key_typed_is_heard_as_a_tick_where_it_was_typed_and_nowhere_else(tmp_path: Path) -> None:
    keys = [1.0 + 0.1 * index for index in range(8)]

    _, mix = _mixed(tmp_path, voiced=False, music=None, keys=keys)

    def rms(start: float, stop: float) -> float:
        return float(np.sqrt(np.mean(mix[int(start * RATE) : int(stop * RATE)] ** 2)))

    assert rms(1.0, 1.9) > 10 * max(rms(3.0, 5.0), 1e-9), "ticks at the keys, and none where there were none"
    assert rms(1.0, 1.9) > 1e-3


@needs_ffmpeg
def test_a_film_with_no_voice_and_no_music_is_mixed_for_its_clicks(tmp_path: Path) -> None:
    out, mix = _mixed(tmp_path, voiced=False, music=None, clicks=[2.0, 4.0])

    assert out.is_file()
    assert np.abs(mix[int(2.0 * RATE) : int(2.2 * RATE)]).max() > 0.05, "the click is in it"
    assert np.abs(mix[int(3.0 * RATE) : int(3.5 * RATE)]).max() == 0, "and nothing else"
