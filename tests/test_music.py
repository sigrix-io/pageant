"""The music bed (``pageant.music``): what it plays, section by section, and that it is the same each time.

The bed was one progression of 24 seconds, played the same way from its intro to its outro, so a
lesson of five minutes heard it come round a dozen times. It goes in sections now: the bed's own
progression opens it and comes back between three others, and the arpeggio changes its figure
each section and rests for one now and then. These hold the plan to that, and the sound to the
same length always giving the same track. A lesson can also play music of its own (``Lesson.music``):
a function that makes a track as the bed does, which the mix takes only as stereo floats, and which is
written as the bed always was, so a lesson that names none is mixed under the file it always had.

The bed takes numpy, which only the record extra installs: without it these are skipped, unless
``PAGEANT_STUDIO_TESTS=required``, as CI's studio job sets it.
"""

from __future__ import annotations

import math
import os
import wave
from pathlib import Path

import pytest

try:
    import numpy as np

    from pageant import music
except ModuleNotFoundError as missing:
    if os.environ.get("PAGEANT_STUDIO_TESTS") == "required":
        raise
    pytest.skip(f"the music takes the record extra; {missing.name} is not installed", allow_module_level=True)


def figure(section: music.Section) -> tuple[tuple[int, ...] | None, tuple[int, ...]]:
    return section.pattern, section.shape


def test_the_bed_opens_on_its_own_progression_played_as_it_always_was() -> None:
    first = music.plan(40)[0]

    assert first == music.Section(("Dmaj9", "Bm7", "Gmaj7", "A(add9)"), (1, 0, 1, 1, 0, 1, 0, 1), (0, 1, 2, 3, 2, 1))


def test_the_plan_has_a_section_for_every_24_seconds_and_is_the_same_for_the_same_length() -> None:
    assert len(music.plan(10)) == 1
    assert len(music.plan(24)) == 1
    assert len(music.plan(25)) == 2
    assert len(music.plan(300)) == 13
    assert music.plan(300) == music.plan(300)
    # A longer bed begins as the shorter one does.
    assert music.plan(600)[:13] == music.plan(300)


def test_its_own_progression_comes_back_between_each_of_the_others() -> None:
    order = [music.PROGRESSIONS.index(s.chords) for s in music.plan(1200)]

    assert order[0::2] == [0] * len(order[0::2])
    others = order[1::2]
    assert set(others) == {1, 2, 3}
    for i in range(0, len(others) - 2, 3):
        assert sorted(others[i : i + 3]) == [1, 2, 3], "each goes round once before any comes again"
    assert all(a != b for a, b in zip(others, others[1:], strict=False)), "never the same one twice running"


def test_no_eight_bars_come_back_played_the_same_way_for_minutes() -> None:
    sections = music.plan(1200)
    heard: dict[tuple[tuple[str, ...], tuple[tuple[int, ...] | None, tuple[int, ...]]], int] = {}
    for index, section in enumerate(sections):
        key = (section.chords, figure(section))
        if key in heard and section.pattern is not None:
            assert index - heard[key] >= 6, (
                f"section {index} plays section {heard[key]} again, {index - heard[key]} sections on"
            )
        heard[key] = index
    for before, after in zip(sections, sections[1:], strict=False):
        assert figure(before) != figure(after) or before.pattern is None


def test_the_arpeggio_rests_now_and_then_but_never_at_first_and_never_two_sections_close() -> None:
    rests = [index for index, section in enumerate(music.plan(1800)) if section.pattern is None]

    assert rests, "it rests at all"
    assert min(rests) >= 2
    assert all(b - a >= 3 for a, b in zip(rests, rests[1:], strict=False))
    assert len(rests) <= len(music.plan(1800)) // 3


def test_every_chord_a_section_plays_is_voiced_rooted_and_arpeggiated_in_its_register() -> None:
    names = {name for progression in music.PROGRESSIONS for name in progression}

    assert names == set(music.CHORDS) == set(music.ROOTS) == set(music.ARPEGGIOS)
    for name in names:
        assert all(47 <= note <= 69 for note in music.CHORDS[name]), name
        assert 35 <= music.ROOTS[name] <= 45, name
        assert all(64 <= note <= 85 for note in music.ARPEGGIOS[name]), name
        assert sorted(music.ARPEGGIOS[name]) == music.ARPEGGIOS[name], name
    for progression in music.PROGRESSIONS:
        assert progression[-1] in {"A(add9)", "Bm7"}, "each leads back to the bed's own Dmaj9"


def test_the_same_length_always_gives_the_same_track_at_minus_one_dbfs() -> None:
    first, again = music.compose(30), music.compose(30)

    assert first.shape == (30 * music.RATE, 2)
    assert (first == again).all()
    assert abs(float(abs(first).max()) - 10 ** (-1 / 20)) < 1e-9


def _envelope_before(n: int, attack: float, release: float) -> np.ndarray:
    # ``music.envelope`` as it was until a bed could be shorter than its fades (#8759 in sigrix-io/sigrix).
    shape = np.ones(n)
    rise, fall = int(attack * music.RATE), int(release * music.RATE)
    shape[:rise] = np.sin(np.linspace(0, np.pi / 2, rise)) ** 2
    shape[n - fall :] *= np.cos(np.linspace(0, np.pi / 2, fall)) ** 2
    return shape


@pytest.mark.parametrize("seconds", [0.5, 1, 3, 3.5, 4])
def test_a_bed_of_a_few_seconds_is_as_long_as_it_was_asked_for_and_starts_and_ends_silent(seconds: float) -> None:
    # Its fade-out was four seconds, and a bed shorter than that stopped with a ValueError.
    track = music.compose(seconds)

    assert track.shape == (int(seconds * music.RATE), 2)
    assert np.isfinite(track).all()
    assert abs(float(abs(track).max()) - 10 ** (-1 / 20)) < 1e-9
    assert abs(track[0]).max() == 0
    assert abs(track[-1]).max() < 1e-3


@pytest.mark.parametrize("seconds", [4, 10, 40])
def test_a_bed_four_seconds_long_or_more_is_note_for_note_what_it_was(
    seconds: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The only change for a short bed is in its fades: with the fades as they were, every length that worked
    # then gives the same samples, compared here rather than against hashes, which differ by numpy build.
    now = music.compose(seconds)
    monkeypatch.setattr(music, "envelope", _envelope_before)

    assert (music.compose(seconds) == now).all()


def test_the_beds_wav_is_the_one_it_always_was(tmp_path: Path) -> None:
    # What ``music.write`` made before a lesson could name its own music: the bed, clipped and in 16 bits.
    # A lesson that names none is mixed under exactly this file, so the track a tutorial gets is unchanged.
    music.write(tmp_path / "bed.wav", 8)

    pcm = (np.clip(music.compose(8), -1, 1) * 32767).astype("<i2")
    with wave.open(str(tmp_path / "bed.wav"), "rb") as clip:
        assert (clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) == (2, 2, music.RATE)
        assert clip.readframes(clip.getnframes()) == pcm.tobytes()


def test_a_track_a_lessons_music_makes_is_written_as_the_bed_is(tmp_path: Path) -> None:
    track = np.stack([np.linspace(-1, 1, 480), np.linspace(1, -1, 480)], axis=1)

    music.write_track(tmp_path / "own.wav", music.checked(track))

    with wave.open(str(tmp_path / "own.wav"), "rb") as clip:
        samples = np.frombuffer(clip.readframes(clip.getnframes()), "<i2").reshape(-1, 2)
    assert samples.shape == (480, 2)
    assert samples[0].tolist() == [-32767, 32767]
    assert samples[-1].tolist() == [32767, -32767]


def test_a_track_beyond_full_scale_is_clipped_not_wrapped(tmp_path: Path) -> None:
    music.write_track(tmp_path / "loud.wav", music.checked(np.array([[2.0, -3.0], [0.0, 0.5]])))

    with wave.open(str(tmp_path / "loud.wav"), "rb") as clip:
        samples = np.frombuffer(clip.readframes(clip.getnframes()), "<i2").reshape(-1, 2)
    assert samples.tolist() == [[32767, -32767], [0, 16383]]


@pytest.mark.parametrize(
    ("track", "reason"),
    [
        (np.zeros(480), r"array of shape \(480,\); stereo at 48 kHz is \(samples, 2\)"),
        (np.zeros((2, 480)), r"array of shape \(2, 480\)"),
        (np.zeros((480, 1)), r"array of shape \(480, 1\)"),
        (np.zeros((0, 2)), r"array of shape \(0, 2\).*with a sample or more"),
        (np.zeros((480, 2), dtype=np.int16), "of int16, not floats between -1 and 1"),
        (np.full((480, 2), np.inf), "samples that are not numbers"),
        ([[0.0, 0.0]] * 480 + [[0.0, np.nan]], "samples that are not numbers"),
        (None, r"array of shape \(\)"),
    ],
    ids=["mono", "channels first", "one channel", "no samples", "integers", "infinite", "a list with a NaN", "nothing"],
)
def test_a_track_that_is_not_stereo_floats_is_refused_with_whose_it_is_and_why(track: object, reason: str) -> None:
    with pytest.raises(ValueError, match=f"^The film's music .*{reason}"):
        music.checked(track, "The film's music")


def test_a_track_of_stereo_floats_is_taken_as_it_is() -> None:
    track = np.zeros((480, 2), dtype=np.float32)

    assert music.checked(track) is track
    assert music.checked(track.tolist()).shape == (480, 2), "a list of rows is an array"


def _onsets(track: np.ndarray) -> np.ndarray:
    """How sharply the low end (the kick and the bass) rises, every 10 ms."""

    low = music.smooth(track, 150).mean(axis=1)
    hop = music.RATE // 100
    energy = np.sqrt(np.add.reduceat(low**2, np.arange(0, len(low), hop)))
    return np.asarray(np.maximum(0, np.diff(energy)))


@pytest.mark.parametrize("name", sorted(music.GROOVES))
def test_a_lively_bed_is_the_same_on_a_second_run_and_peaks_at_minus_one_dbfs(name: str) -> None:
    track = music.lively(12, name)

    assert track.shape == (12 * music.RATE, 2)
    assert np.array_equal(track, music.lively(12, name)), "the same length, groove and seed"
    assert not np.array_equal(track, music.lively(12, name, seed=12)), "another seed is another take"
    assert 20 * np.log10(np.abs(track).max()) == pytest.approx(-1.0, abs=1e-6)
    assert np.abs(track[:48]).max() < 0.2 and np.abs(track[-48:]).max() < 0.01, "on its first beat; faded out"


@pytest.mark.parametrize("name", sorted(music.GROOVES))
def test_a_lively_beds_beats_are_where_its_tempo_puts_them(name: str) -> None:
    groove = music.GROOVES[name]
    onsets = _onsets(music.lively(16, name))

    # The strongest rise in the low end near each beat is within 30 ms of it, and between beats it is quieter.
    beats = groove.beats(15)[1:]
    for at in beats:
        frame = round(at * 100)
        assert abs(int(np.argmax(onsets[frame - 5 : frame + 6])) - 5) <= 3, f"the beat at {at:.2f} s"
    between = [
        onsets[round((at + groove.beat / 2) * 100) - 2 : round((at + groove.beat / 2) * 100) + 3].max() for at in beats
    ]
    on = [onsets[round(at * 100) - 3 : round(at * 100) + 4].max() for at in beats]
    assert np.median(on) > 2 * np.median(between), "the beat is the strongest pulse"
    assert len(groove.beats(60)) == math.ceil(60 / groove.beat), "a beat every 60/tempo seconds from the first"
