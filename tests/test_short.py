"""A storyboard rendered (``pageant.short``): its time, what stops it, its pictures, and the video it makes.

What stops a render is held without rendering: the files looked at before anything is spoken, and a
spoken scene's clip measured once its line is, with no folder left. The pictures are read back from ffmpeg:
the colour of a file in each space it may come in, the crop about a point, a phone's clip turned upright,
and a still's move. And two storyboards are rendered whole, by a stand-in voice that speaks a tone: one of
every kind of scene, whose clip says in each frame's grey which of its frames it is, and one with no
spoken line.

They take the record extra, ffmpeg and, for the two renders, Chromium's headless shell, and are skipped
without, unless ``PAGEANT_STUDIO_TESTS=required``, as ``test_studio.py``'s are.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

import pytest
import short_check
from test_footage import Net, _pexels

from pageant import bundle, cli, footage, publish, storyboard
from pageant.frame import CLEAR, INSETS, Box, Inset, clear
from pageant.storyboard import Card, Footage, Music, Refused, Scene, Still, Stock, Storyboard

REQUIRED = os.environ.get("PAGEANT_STUDIO_TESTS") == "required"

try:
    import numpy as np

    from pageant import music, narrate, report, short, studio
except ModuleNotFoundError as missing:
    if REQUIRED:
        raise
    pytest.skip(f"these tests take the record extra; {missing.name} is not installed", allow_module_level=True)

if not shutil.which("ffmpeg") and not REQUIRED:
    pytest.skip("these tests take ffmpeg", allow_module_level=True)

PAGE = bundle.Page(folder="a-short", slug="a-short", title="A short", summary="One.", body="")
#: The colour each picture of ``_coloured`` is, as a screen shows it.
COLOUR = (200, 60, 40)
TAGGED = "-colorspace {} -color_primaries {} -color_trc {} -color_range {}"


class Tone:
    """A voice that says each line as a tone, as long as its first word says in seconds."""

    def __init__(self) -> None:
        self.said: list[str] = []

    def identity(self, speed: float) -> str:
        return "a tone"

    def say(self, words: str, path: Path, speed: float) -> narrate.Said:
        self.said.append(words)
        given, rate = words.split(), 24_000
        seconds = float(given[0])
        sound = 0.3 * np.sin(2 * np.pi * 440 * np.arange(round(seconds * rate)) / rate)
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes((sound * 32767).astype("<i2").tobytes())
        each = seconds / len(given)
        return narrate.Said(tuple((word, n * each, (n + 1) * each) for n, word in enumerate(given)), True)


@pytest.fixture(autouse=True)
def _own_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The voice's alone: XDG_CACHE_HOME would move Playwright's browsers too.
    monkeypatch.setattr(narrate, "cache_folder", lambda: tmp_path / "cache")
    monkeypatch.setattr(footage, "CACHE", tmp_path / "cache" / "footage")
    for site in footage.SOURCES.values():
        monkeypatch.delenv(site.variable, raising=False)


def test_every_matrix_is_named_as_every_ffmpeg_names_it() -> None:
    # The names ffmpeg's documentation gives the scale filter's in_color_matrix.
    documented = {"bt709", "fcc", "bt601", "bt470", "smpte170m", "smpte240m", "bt2020"}

    assert set(short.MATRICES.values()) <= documented


def _ffmpeg(*arguments: str) -> bytes:
    done = subprocess.run(["ffmpeg", "-v", "error", "-y", *arguments], capture_output=True, check=False)  # noqa: S607
    assert done.returncode == 0, done.stderr.decode()
    return done.stdout


def _clip(file: Path, seconds: float = 1, size: str = "1080x1920", *options: str) -> Path:
    """A clip of one colour, small in bytes and quick to make."""

    _ffmpeg(
        *("-f", "lavfi", "-i", f"color=c=0x3060A0:s={size}:r=30:d={seconds}"),
        *("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", *options, str(file)),
    )
    return file


def _board(*scenes: Scene, **more: Any) -> Storyboard:
    return Storyboard(page=PAGE, scenes=scenes, **{"voice": Tone(), **more})


def _render(board: Storyboard, out: Path, chromium: str | None = None) -> dict[str, Any]:
    return asyncio.run(short.render(board, out, chromium=chromium))


@pytest.fixture(scope="module")
def chromium() -> str | None:
    """The headless shell to draw with, or a skip: ``test_studio.py``'s rule."""

    named = os.environ.get("PAGEANT_CHROMIUM")
    if named:
        return named
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        try:
            playwright.chromium.launch().close()
        except Exception as error:
            if REQUIRED:
                raise
            pytest.skip(f"no Chromium to draw with: {error}")
    return None


# ── Its time ─────────────────────────────────────────────────────────────────


def test_a_scene_lasts_its_line_or_what_it_takes_to_read_in_whole_frames() -> None:
    card = Card("Notebook")
    scenes = [
        Scene("spoken", card),
        Scene("short", card, silent=True),
        Scene("x" * 50, card, silent=True, join="fade"),
        Scene("even", card),
    ]
    clips = {"scene 1": narrate.Clip(Path("a.wav"), 1.001), "scene 4": narrate.Clip(Path("b.wav"), 0.3)}

    timed = short.plan(scenes, clips)

    # 1.701 s is 102.06 frames, so 103; 2.4 s and 3 s are whole; so is 0.3 + 0.7.
    assert [part.frames for part in timed] == [103, 144, 180, 60]
    assert [part.start for part in timed] == [0, 103, 247, 427]
    assert [part.under for part in timed] == [0, short.FADE, 0, 0], "a scene runs on under the next one's fade"


def _said(text: str, **more: Any) -> Scene:
    return Scene(text, **{"show": Still("a.png"), "silent": True, "style": "statement", **more})


def test_a_silent_scene_lasts_the_fewest_beats_it_can_be_read_in_or_as_long_as_it_says() -> None:
    card = Card("Notebook")
    scenes = [
        Scene("x" * 50, card, silent=True),  # 3 s to read: four beats exactly
        _said("x" * 50),  # and eight frames to come up: five
        Scene("short", card, silent=True, beats=6),
        Scene("short", card, silent=True, seconds=3.1),
        Scene("spoken", card),
        Scene("short", card, silent=True),
        Scene("spoken", card),
    ]
    clips = {"scene 5": narrate.Clip(Path("a.wav"), 1.0), "scene 7": narrate.Clip(Path("b.wav"), 1.0)}

    timed = short.plan(scenes, clips, music.BED.pulse)

    # A beat is 45 frames. The spoken scene before a silent one runs on from 1.7 s to a beat; the last does not.
    assert [part.frames for part in timed] == [180, 225, 270, 225, 135, 180, 102]


def test_scenes_change_on_the_beat_to_the_frame_however_it_falls_between_frames() -> None:
    beats = music.Pulse(60 / 97, 0.31)
    timed = short.plan([_said("Read this."), *[_said("And this.", beats=5)] * 40], {}, beats)

    due = [math.floor((beats.first + n * beats.beat) * 60 + 0.5) for n in range(400)]
    starts = [part.start for part in timed[1:]]
    assert set(starts) <= set(due)
    counted = [due.index(start) for start in starts]
    assert {b - a for a, b in zip(counted, counted[1:], strict=False)} == {5}, "no beat is gained or lost"
    assert due[counted[0]] >= short.reads(timed[0].scene) * 60 > due[counted[0] - 1]


def test_the_beat_is_the_beds_own_or_the_one_a_file_states() -> None:
    def of(**more: Any) -> music.Pulse | None:
        return short.pulse(_board(_said("Read this."), music=Music(**more)))

    assert of() == of(bed="calm") == music.Pulse(music.BEAT, 0)
    assert of(bed="seeded") == music.Pulse(60 / music.tuning("a-short").bpm, 0)
    assert of(bed="none") is None and of(file="a.mp3") is None
    assert of(file="a.mp3", tempo=120, first_beat=0.25) == music.Pulse(0.5, 0.25)


# ── What stops it ────────────────────────────────────────────────────────────


def test_a_clip_shorter_than_its_line_stops_the_render_naming_the_scene_with_nothing_written(tmp_path: Path) -> None:
    clip = _clip(tmp_path / "desk.mp4", 2)
    voice = Tone()
    board = _board(
        Scene("1.2 seconds fit", Footage(clip)),
        Scene("1.5 seconds do not", Footage(clip)),
        Scene("1.0 with a fade after it", Footage(clip)),
        Scene("0.5 and the end", Card("End"), join="fade"),
        voice=voice,
    )

    with pytest.raises(Refused) as refused:
        _render(board, tmp_path / "out")

    assert len(voice.said) == 4, "a line's length is known once it is spoken"
    second, third = refused.value.reasons
    assert second.startswith("Scene 2 (“1.5 seconds do not”): ") and "has 2.00 s" in second
    assert "the scene needs 2.20 s." in second
    assert third.startswith("Scene 3 ") and "needs 2.20 s, 0.5 s of it under the next scene's fade" in third
    assert not (tmp_path / "out").exists(), "nothing is written"


def test_what_can_be_told_before_is_told_before_anything_is_spoken(tmp_path: Path) -> None:
    clip, small = _clip(tmp_path / "desk.mp4", 1), _clip(tmp_path / "small.mp4", 1, "1920x1080")
    picture, words = tmp_path / "page.png", tmp_path / "words.txt"
    _ffmpeg("-i", str(clip), "-frames:v", "1", str(picture))
    words.write_text("not a picture", encoding="utf-8")
    voice = Tone()
    board = _board(
        Scene("1 missing", Footage(tmp_path / "gone.mp4")),
        Scene("1 small", Footage(small)),
        Scene("1 past its end", Footage(clip, start=1.5)),
        Scene("1 no picture", Still(words)),
        Scene("1 a clip for a still", Still(clip)),
        Scene("1 a still for a clip", Footage(picture)),
        Scene("1 a card", Card("One", picture=tmp_path / "gone.svg")),
        Scene("1 fine", Still(picture)),
        voice=voice,
        mark=words,
        music=Music(file=tmp_path / "gone.mp3"),
    )

    with pytest.raises(Refused) as refused:
        _render(board, tmp_path / "out")

    said = "\n".join(refused.value.reasons)
    assert sorted(re.findall(r"^Scene (\d)", said, re.MULTILINE)) == ["1", "2", "3", "4", "5", "6", "7"]
    for part in (
        "there is no file at",
        "small.mp4 is 1920x1080, smaller than the frame, 1080x1920",
        "lasts 1.00 s, and the scene starts 1.5 s into it",
        "words.txt is not a file it can show",
        "show a clip as footage",
        "show it as a still",
        "The storyboard's music: there is no file at",
        "The storyboard's mark: ",
    ):
        assert part in said, part
    assert voice.said == []
    assert not (tmp_path / "out").exists()


def test_a_silent_scenes_clip_is_measured_before_anything_is_spoken(tmp_path: Path) -> None:
    clip, voice = _clip(tmp_path / "desk.mp4", 2), Tone()
    board = _board(Scene("1 spoken", Card("One")), Scene("Read this.", Footage(clip), silent=True), voice=voice)

    with pytest.raises(Refused, match=r"Scene 2 .* needs 3\.00 s\."):
        _render(board, tmp_path / "out")

    assert voice.said == []


def test_a_scene_given_less_time_than_its_line_takes_to_read_stops_the_render_with_the_beats_it_needs(
    tmp_path: Path,
) -> None:
    picture, voice = tmp_path / "page.png", Tone()
    _ffmpeg("-f", "lavfi", "-i", "color=c=white:s=1080x1920:d=0.1", "-frames:v", "1", str(picture))
    board = _board(
        Scene("1 spoken", Card("One")),
        _said("Read *this*.", show=Still(picture), beats=3),
        _said("And this.", show=Still(picture), beats=4),
        _said("And this too.", show=Still(picture), seconds=1),
        voice=voice,
    )

    with pytest.raises(Refused) as refused:
        _render(board, tmp_path / "out")

    assert refused.value.reasons == (
        "Scene 2 (“Read *this*.”): it is given 3 beats, and its line takes 2.53 s to read: it needs 4 beats.",
        "Scene 4 (“And this too.”): it is given 1 s, and its line takes 2.53 s to read: it needs 4 beats.",
    )
    assert voice.said == [] and not (tmp_path / "out").exists()


def test_a_file_that_goes_round_off_its_beat_stops_the_render(tmp_path: Path) -> None:
    score, picture = tmp_path / "score.wav", tmp_path / "page.png"
    _ffmpeg("-f", "lavfi", "-i", "sine=d=2.2", str(score))
    _ffmpeg("-f", "lavfi", "-i", "color=c=white:s=1080x1920:d=0.1", "-frames:v", "1", str(picture))
    board = _board(_said("Read this.", show=Still(picture)), music=Music(file=score, tempo=120))

    with pytest.raises(Refused, match="started again is off its beat"):
        _render(board, tmp_path / "out")

    assert not (tmp_path / "out").exists()
    short._looped(board, 2.1, short.pulse(board))
    _ffmpeg("-f", "lavfi", "-i", "sine=d=2", str(score))
    short._looped(board, 60, short.pulse(board))


def test_a_clip_that_may_loop_is_not_too_short(tmp_path: Path) -> None:
    clip = _clip(tmp_path / "desk.mp4", 1)
    scenes = [Scene("Read this.", Footage(clip, loop=True), silent=True)]

    short.lengths(short.plan(scenes, {}), short.look(_board(*scenes)))


def test_a_clips_length_is_its_pictures_not_its_sounds(tmp_path: Path) -> None:
    sound = ("-f", "lavfi", "-i", "sine=d=3", "-f", "lavfi", "-i", "color=s=1080x1920:r=30:d=1")
    for name, codecs in (("a.mp4", ("-c:v", "libx264")), ("a.webm", ("-c:v", "libvpx", "-c:a", "libopus"))):
        _ffmpeg(*sound, *codecs, "-pix_fmt", "yuv420p", str(tmp_path / name))

        assert short.probe(tmp_path / name).seconds == pytest.approx(1, abs=0.04), name


def test_the_command_says_why_and_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "board.json").write_text(
        json.dumps(
            {
                "format": storyboard.FORMAT,
                "page": {"slug": "a-short", "title": "A short", "summary": "One."},
                "scenes": [{"text": "Notes pile up.", "footage": {"file": "desk.mp4"}}],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "board.py").write_text("STORYBOARD = None\n", encoding="utf-8")

    assert cli.main(["short", str(tmp_path / "board.json")]) == 1
    assert "Scene 1 (“Notes pile up.”): there is no file at" in capsys.readouterr().err
    assert cli.main(["short", str(tmp_path / "board.py")]) == 1
    assert "names no STORYBOARD" in capsys.readouterr().err
    assert cli.main(["short", str(tmp_path / "gone.json")]) == 1
    assert "There is no file at" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


# ── Its pictures ─────────────────────────────────────────────────────────────


def _shown(file: Path, focus: tuple[float, float] = (0.5, 0.5)) -> np.ndarray:
    """The first frame of ``file`` as the video has it, read back as BT.709 in TV range."""

    back = "scale=in_color_matrix=bt709:in_range=tv,format=rgb24"
    chain = f"{short.to_bt709(short.probe(file), focus)},{back}"
    raw = _ffmpeg("-i", str(file), "-vf", chain, "-frames:v", "1", "-f", "rawvideo", "-")
    return np.frombuffer(raw, np.uint8).reshape(short.HEIGHT, short.WIDTH, 3).astype(int)


@pytest.mark.parametrize(
    ("name", "made", "options"),
    [
        ("709.mp4", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", TAGGED.format(*["bt709"] * 3, "tv")),
        ("untagged.mp4", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", ""),
        ("601.mp4", "scale=out_color_matrix=smpte170m:out_range=tv,format=yuv420p", "-colorspace smpte170m"),
        ("full.mp4", "scale=out_color_matrix=bt709:out_range=pc,format=yuv420p", TAGGED.format(*["bt709"] * 3, "pc")),
        (
            "2020.mp4",
            "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
            "colorspace=all=bt2020:iall=bt709:irange=tv:format=yuv420p10",
            TAGGED.format("bt2020nc", "bt2020", "bt2020-10", "tv"),
        ),
        ("a.png", "format=rgb24", "-frames:v 1"),
        ("a.jpg", "format=yuvj420p", "-frames:v 1 -q:v 1"),
    ],
    ids=["bt709", "no tags", "bt601", "full range", "bt2020", "png", "jpeg"],
)
def test_every_input_is_converted_to_bt709(tmp_path: Path, name: str, made: str, options: str) -> None:
    red, green, blue = COLOUR
    _ffmpeg(
        *("-f", "lavfi", "-i", f"color=c=0x{red:02X}{green:02X}{blue:02X}:s=1200x2000:r=30:d=0.2", "-vf", made),
        *(("-c:v", "libx264", "-qp", "4") if name.endswith(".mp4") else ()),
        *(*options.split(), str(tmp_path / name)),
    )

    shown = _shown(tmp_path / name)[960, 540]

    # A file read by another matrix, range or primaries is 10 to 40 out.
    assert np.abs(shown - COLOUR).max() <= 6, tuple(shown)


@pytest.mark.skipif(not short._has_zscale(), reason="this ffmpeg has no zscale")
@pytest.mark.parametrize("curve", sorted(short.HDR))
def test_high_dynamic_range_is_brought_down_to_a_screens(tmp_path: Path, curve: str) -> None:
    red, green, blue = COLOUR
    linear = "format=gbrpf32le,zscale=tin=bt709:pin=bt709:min=gbr:rin=pc:t=linear:p=bt709:m=gbr:r=pc:npl=203"
    wide = f"zscale=tin=linear:pin=bt709:min=gbr:rin=pc:npl=203:t={curve}:p=bt2020:m=bt2020nc:r=tv"
    file = tmp_path / "hdr.mp4"
    _ffmpeg(
        *("-f", "lavfi", "-i", f"color=c=0x{red:02X}{green:02X}{blue:02X}:s=1080x1920:r=30:d=0.1"),
        *("-vf", f"{linear},format=gbrpf32le,{wide},format=yuv420p10le", "-c:v", "libx264", "-qp", "4"),
        *(*TAGGED.format("bt2020nc", "bt2020", curve, "tv").split(), str(file)),
    )

    shown = _shown(file)[960, 540]

    # Read as it is, the curve makes it a dull grey; brought down, it is the colour, a little darker.
    assert np.abs(shown - COLOUR).max() <= 20, tuple(shown)


def test_a_picture_is_cropped_about_its_point_and_no_further_than_its_edge(tmp_path: Path) -> None:
    file = tmp_path / "wide.png"
    # 4000x2000: black, but for a white band 200 wide about a quarter of the way across.
    _ffmpeg(
        *("-f", "lavfi", "-i", "color=c=black:s=4000x2000:d=0.1", "-vf", "drawbox=x=900:w=200:h=2000:c=white:t=fill"),
        *("-frames:v", "1", str(file)),
    )

    def band(focus: tuple[float, float]) -> tuple[int, int]:
        lit = np.flatnonzero(_shown(file, focus)[960, :, 0] > 128)
        return (int(lit[0]), int(lit[-1])) if len(lit) else (-1, -1)

    # Scaled by 0.96, the band is 192 wide; about its own middle, it is in the middle of the frame.
    assert band((0.25, 0.5)) == pytest.approx((540 - 96, 540 + 95), abs=2)
    assert band((0.0, 0.5)) == pytest.approx((864, 864 + 191), abs=2), "the frame stops at the picture's edge"
    assert band((0.5, 0.5)) == (-1, -1)


def test_a_phones_clip_is_read_as_it_is_turned(tmp_path: Path) -> None:
    lying = _clip(tmp_path / "lying.mp4", 0.2, "1920x1080")
    turned = tmp_path / "turned.mp4"
    _ffmpeg("-display_rotation", "90", "-i", str(lying), "-c", "copy", str(turned))

    seen = short.probe(turned)

    assert (seen.width, seen.height) == (1080, 1920)
    assert _shown(turned).shape == (1920, 1080, 3)


def test_a_still_moves_in_evenly_about_its_point(tmp_path: Path) -> None:
    file, frames = tmp_path / "lines.png", 60
    # A thin line 400 pixels to the right of the point moved in on, and one on it.
    lines = "drawbox=x=300:w=8:h=1920:c=white:t=fill,drawbox=x=700:w=8:h=1920:c=white:t=fill"
    _ffmpeg("-f", "lavfi", "-i", f"color=c=black:s=1080x1920:d=0.1,{lines}", "-frames:v", "1", str(file))
    focus = (304 / 1080, 0.5)
    media = short.probe(file)
    chain = f"{short.to_bt709(media, focus)},{short._held(frames)},{short._moving(media, focus, frames)}"
    raw = _ffmpeg("-i", str(file), "-vf", f"{chain},crop=1080:2:0:960,format=gray", "-f", "rawvideo", "-")
    rows = np.frombuffer(raw, np.uint8).reshape(frames, 2, 1080)[:, 0].astype(float) - 16

    def middles(left: int, right: int) -> np.ndarray:
        part = np.clip(rows[:, left:right], 0, None)
        return (part * np.arange(left, right)).sum(axis=1) / part.sum(axis=1)

    assert np.abs(middles(280, 330) - 303.5).max() < 0.3, "its point stays where it is"
    line = middles(680, 760)
    assert line[0] == pytest.approx(703.5, abs=0.2)
    assert line[-1] - line[0] == pytest.approx(400 * (short.MOVE_IN - 1), abs=0.5)
    steps = np.diff(line)
    # 32 pixels in 59 steps: a move a whole pixel at a time would have steps of 0 and of 1.
    assert steps.min() > 0.3 and steps.max() < 0.8, steps


# ── A line in large ──────────────────────────────────────────────────────────


def test_what_the_players_leave_clear_is_clear_of_each() -> None:
    assert clear([Inset("a", 10, 20, 30, 40, ""), Inset("b", 15, 5, 60, 7, "")], (100, 200)) == Box(40, 15, 40, 125)
    assert len(INSETS) == 3 and CLEAR == clear()
    for inset in INSETS:
        assert CLEAR.left >= inset.left and CLEAR.top >= inset.top, inset.player
        assert CLEAR.right <= 1080 - inset.right and CLEAR.bottom <= 1920 - inset.bottom, inset.player


def test_the_film_is_told_what_is_up_in_each_frame() -> None:
    scenes = [
        _said("One."),
        _said("Two.", shade="graded"),
        Scene("Three.", Card("Three"), silent=True, join="fade"),
        _said("Four.", join="fade"),
    ]
    timed = short.plan(scenes, {})

    def up(index: int, at: int) -> tuple[Any, ...]:
        seen = short.drawn(timed, index, at, True)
        assert (seen["caption"] is None) != (seen["statement"] is None)
        return tuple(seen[name] for name in ("up", "even", "graded", "mark"))

    assert up(0, 0) == (1, 1, 0, 1), "the first line is on the cover"
    assert 0 < up(1, 0)[0] < up(1, 3)[0] < 1 and up(1, 7)[0] == 1, "another comes up over eight frames"
    assert up(1, 0)[1:] == (0, 1, 1), "the dark layer changes with the picture at a cut"
    assert up(2, 3) == (1, 0, 0.5, 0.5) and up(2, 7) == (1, 0, 0, 0), "and comes and goes at a fade; a card has no mark"
    assert up(3, 3)[1:] == (0.5, 0, 0.5)


def _light(colour: np.ndarray) -> np.ndarray:
    """WCAG's relative luminance of sRGB colours."""

    share = colour / 255
    linear = np.where(share <= 0.04045, share / 12.92, ((share + 0.055) / 1.055) ** 2.4)
    return linear @ np.array([0.2126, 0.7152, 0.0722])


def test_a_line_in_large_is_in_the_clear_frame_and_can_be_read_over_a_white_clip_and_a_black_one(
    tmp_path: Path, chromium: str | None
) -> None:
    clips = {}
    for name in ("white", "black"):
        clips[name] = tmp_path / f"{name}.mp4"
        _ffmpeg(
            *("-f", "lavfi", "-i", f"color=c={name}:s=1080x1920:r=30:d=4", "-c:v", "libx264", "-preset", "ultrafast"),
            *("-pix_fmt", "yuv420p", str(clips[name])),
        )
    mark = tmp_path / "mark.svg"
    mark.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><rect width="9" height="9" fill="#f00"/></svg>'
    )
    text = "Every line of it is *readable here* on three"
    shown = [(name, shade) for shade in ("even", "graded") for name in clips]
    board = _board(
        *(_said(text, show=Footage(clips[name]), shade=shade) for name, shade in shown),
        mark=mark,
        mark_corner="top-right",
    )

    made = _render(board, tmp_path / "out", chromium)

    folder = Path(made["bundle"])
    assert short_check.problems(folder) == []
    assert made["spoken"] == 0
    beat = 45
    starts = [scene["frame"] for scene in json.loads((folder / "report.json").read_text(encoding="utf-8"))["scenes"]]
    assert starts == [n * 4 * beat for n in range(4)], "each changes on one of the bed's beats"
    captions = (folder / "captions.vtt").read_text(encoding="utf-8")
    assert captions.count("readable") == 4 and "*" not in captions and "00:00:03.000 --> " in captions
    back = "scale=in_color_matrix=bt709:in_range=tv,format=rgb24"
    for start, (name, shade) in zip(starts, shown, strict=True):
        pick = f"select=eq(n\\,{start + 60}),{back}"
        raw = _ffmpeg("-i", str(folder / "video.mp4"), "-vf", pick, "-frames:v", "1", "-f", "rawvideo", "-")
        picture = np.frombuffer(raw, np.uint8).reshape(1920, 1080, 3).astype(float)
        red = (picture[..., 0] > 150) & (picture[..., 1] < 60)
        down, across = np.nonzero(red)
        assert down.min() >= CLEAR.top - 1 and across.max() <= CLEAR.right and across.min() > 540, (
            "the mark, at the right"
        )
        white = picture.min(axis=2) > 225
        accent = (picture[..., 0] > 225) & (picture[..., 2] < 130) & (picture[..., 1] > 170)
        down, across = np.nonzero(white | accent)
        assert CLEAR.left <= across.min() and across.max() < CLEAR.right, (name, shade)
        assert CLEAR.top <= down.min() and down.max() < CLEAR.bottom, (name, shade)
        assert down.max() - down.min() > 200, "three lines of it"
        assert abs((down.min() + down.max()) / 2 - (CLEAR.top + CLEAR.height / 2)) < 20, "in the middle of the frame"
        # The lightest the picture is beside the letters, clear of their soft edge, against each of their colours.
        rows = picture[down.min() : down.max()]
        behind = max(_light(rows[:, :20]).max(), _light(rows[:, -20:]).max())
        for part in (white, accent):
            letters = np.median(_light(picture[part]))
            assert (letters + 0.05) / (behind + 0.05) >= 3, (name, shade)


def test_a_line_too_long_for_three_lines_stops_the_render_naming_its_scene(
    tmp_path: Path, chromium: str | None
) -> None:
    picture = tmp_path / "page.png"
    _ffmpeg("-f", "lavfi", "-i", "color=c=white:s=1080x1920:d=0.1", "-frames:v", "1", str(picture))
    long, wide = "A line of so many words that it does not fit on three lines", "Incomprehensibilities"
    board = _board(*(_said(text, show=Still(picture)) for text in ("This one fits.", long, wide)))

    with pytest.raises(Refused) as refused:
        _render(board, tmp_path / "out", chromium)

    assert [reason.split(" (")[0] for reason in refused.value.reasons] == ["Scene 2", "Scene 3"]
    assert "does not fit on three lines" in refused.value.reasons[0]
    assert not (tmp_path / "out").exists()


# ── The video ────────────────────────────────────────────────────────────────


def _counting(file: Path) -> Path:
    """Two seconds at 30 frames a second, with a loud sound a second longer: frame ``n`` is a grey of ``30 + 3n``."""

    _ffmpeg(
        *("-f", "lavfi", "-i", "nullsrc=s=16x16:r=30:d=2,format=gray,geq=lum='30+3*N'"),
        *("-f", "lavfi", "-i", "sine=f=3000:d=3", "-vf", "scale=1080:1920:flags=neighbor:out_range=pc,format=yuvj420p"),
        *("-c:v", "libx264", "-preset", "ultrafast", "-qp", "4", "-color_range", "pc", "-c:a", "aac", str(file)),
    )
    return file


def _sound(video: Path) -> np.ndarray:
    raw = _ffmpeg("-i", str(video), "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "-")
    return np.frombuffer(raw, "<f4")


def _pitch(sound: np.ndarray, hertz: float) -> float:
    """How much of ``hertz`` there is in ``sound``, as a tone's amplitude."""

    turn = np.exp(-2j * np.pi * hertz * np.arange(len(sound)) / 48_000)
    return float(2 * np.abs((sound * turn).mean()))


def test_a_storyboard_is_as_long_as_its_lines_with_each_picture_on_its_own(
    tmp_path: Path, chromium: str | None
) -> None:
    clip, picture = _counting(tmp_path / "count.mp4"), tmp_path / "page.png"
    _ffmpeg("-f", "lavfi", "-i", "color=c=0xE8E0D0:s=1200x2100:d=0.1", "-frames:v", "1", str(picture))
    mark = tmp_path / "mark.svg"
    mark.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><rect width="9" height="9"/></svg>')
    board = _board(
        Scene("0.45 from a little way in", Footage(clip, start=0.3)),
        Scene("0.5 a card", Card("A card", points=("One", "Two")), join="fade"),
        Scene("0.8 a still", Still(picture)),
        Scene("1.5 and round again", Footage(clip, start=1, loop=True)),
        mark=mark,
        music=Music(bed="none"),
    )
    out = tmp_path / "out"

    made = _render(board, out, chromium)

    folder = out / "a-short"
    assert [path.name for path in out.iterdir()] == ["a-short"], "no work is left"
    names = {"video.mp4", "cover.jpg", "captions.vtt", "report.md", "report.json", "lesson.json"}
    assert {path.name for path in folder.iterdir()} == names
    assert short_check.problems(folder) == []
    assert made["frames"] == 69 + 72 + 90 + 132

    # The clip's own frames, two of the video's each: from its frame 9, and from 30 round to 0 after 59.
    raw = _ffmpeg(
        "-i", str(folder / "video.mp4"), "-vf", "crop=16:16:200:200,scale=1:1,format=gray", "-f", "rawvideo", "-"
    )
    grey = np.frombuffer(raw, np.uint8).astype(float)
    count = (grey - 30) / 3
    due = [9 + at // 2 for at in range(69)]
    assert np.abs(count[:69] - due).max() < 0.7
    due = [30 + at // 2 if at < 60 else at // 2 - 30 for at in range(132)]
    assert np.abs(count[231:] - due).max() < 0.7

    # Each line is heard over its own scene, 0.25 s in, and the clip's own sound is not.
    sound = _sound(folder / "video.mp4")
    for start, seconds in ((0, 0.45), (69 / 60, 0.5), (141 / 60, 0.8), (231 / 60, 1.5)):
        begins = round((start + studio.VOICE_LEAD) * 48_000)
        said = sound[begins : begins + round(seconds * 48_000)]
        assert _pitch(said, 440) > 0.1
        assert _pitch(said, 3000) < 0.001
        assert np.abs(sound[max(0, begins - 9600) : begins - 480]).max() < 0.02, "quiet before the line"

    cues = (folder / "captions.vtt").read_text(encoding="utf-8")
    assert "00:00:01.150 --> " in cues and "0.5 a card" in cues
    quality = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    assert quality["vertical"] and quality["size"] == "1080x1920"
    assert quality["voice"]["words_timed"] == ["scene 1", "scene 2", "scene 3", "scene 4"]
    assert quality["loudness"]["target"] == -14
    # The cover is the first frame, its caption up, in the colours a screen shows.
    cover = _ffmpeg(
        "-i", str(folder / "cover.jpg"), "-vf", "crop=16:16:200:200,scale=1:1,format=gray", "-f", "rawvideo", "-"
    )
    assert cover[0] == pytest.approx(57, abs=3)


def test_a_storyboard_with_no_spoken_line_has_its_music_and_no_voice(tmp_path: Path, chromium: str | None) -> None:
    voice = Tone()
    board = _board(
        Scene("Read this.", Card("One"), silent=True),
        Scene("And read this one too, which is a line that takes longer.", Card("Two"), silent=True),
        voice=voice,
    )
    (tmp_path / "out" / "a-short").mkdir(parents=True)
    (tmp_path / "out" / "a-short" / "youtube.txt").write_text("kept", encoding="utf-8")
    # An earlier video's, which had stock footage.
    for name in ("credits.json", "footage.json"):
        (tmp_path / "out" / "a-short" / name).write_text("[]", encoding="utf-8")

    made = _render(board, tmp_path / "out", chromium)

    folder = Path(made["bundle"])
    assert voice.said == [] and made["spoken"] == 0
    assert short_check.problems(folder) == []
    assert made["frames"] == 180 + 225, "four beats of the bed, and five"
    loud = report.measure_loudness(folder / "video.mp4")
    assert loud.integrated == pytest.approx(-14, abs=1)
    assert "voice" not in (folder / "report.md").read_text(encoding="utf-8").lower()
    assert "And read this one" in (folder / "captions.vtt").read_text(encoding="utf-8")
    assert "after the last line" not in (folder / "report.md").read_text(encoding="utf-8")
    assert (folder / "youtube.txt").read_text(encoding="utf-8") == "kept"
    assert not (folder / "credits.json").exists() and not (folder / "footage.json").exists()


def test_a_card_that_cannot_be_drawn_stops_the_render_and_leaves_an_earlier_video_as_it_was(
    tmp_path: Path, chromium: str | None
) -> None:
    earlier = tmp_path / "out" / "a-short" / "video.mp4"
    earlier.parent.mkdir(parents=True)
    earlier.write_bytes(b"an earlier one")
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"no picture")
    tall = Card("A title of several words " * 4, sub="A sentence under it. " * 9, points=("A point to make " * 4,) * 6)

    for card, why in ((Card("One", picture=broken), "is not one the page can draw"), (tall, "do not fit")):
        with pytest.raises(Refused, match=f"Scene 1 .*{why}"):
            _render(_board(Scene("Read this.", card, silent=True)), tmp_path / "out", chromium)

    assert earlier.read_bytes() == b"an earlier one"
    assert [path.name for path in (tmp_path / "out").iterdir()] == ["a-short"]


# ── Stock footage ────────────────────────────────────────────────────────────


@pytest.fixture
def pexels(monkeypatch: pytest.MonkeyPatch) -> Net:
    """Pexels, played: two clips that fit 2.4 s, told apart by their length, and one too narrow."""

    net = Net(
        {
            "api.pexels.com": publish.Response(
                200, {}, _pexels((1, 9, 720, 1280), (2, 3, 1080, 1920), (3, 4, 1080, 1920))
            )
        }
    )
    monkeypatch.setattr(footage, "configured", lambda: [footage.Pexels(net, {"PEXELS_API_KEY": "a key"})])
    monkeypatch.setattr(publish, "urllib_transport", net)
    return net


def _answers(net: Net, clip: Path) -> None:
    net.answers["videos.pexels.com"] = publish.Response(200, {}, clip.read_bytes())


def _addresses(net: Net, host: str) -> list[str]:
    return [request.url for request in net.requests if f"//{host}/" in request.url]


def test_a_storyboard_that_asks_for_every_clip_to_be_picked_renders_once_each_is(
    tmp_path: Path, chromium: str | None, pexels: Net
) -> None:
    _answers(pexels, _clip(tmp_path / "found.mp4", 4))
    out, voice = tmp_path / "out", Tone()
    scenes = (
        Scene("Read this.", Stock("papers on a desk"), silent=True),
        Scene("0.5 a card, whose line is a good deal longer", Card("One"), join="fade"),
    )
    board = _board(*scenes, voice=voice, picked=True, music=Music(bed="none"))

    with pytest.raises(Refused, match=r'Scene 1 \("papers on a desk"\) names no clip'):
        _render(board, out, chromium)
    assert pexels.requests == [] and voice.said == [] and not out.exists()

    picked = Scene("Read this.", Stock("papers on a desk", pick="pexels:3", start=1), silent=True)
    board = _board(picked, scenes[1], voice=voice, picked=True, music=Music(bed="none"))
    pexels.clips["3"] = json.dumps(json.loads(_pexels((3, 4, 1080, 1920)))["videos"][0]).encode()
    made = _render(board, out, chromium)

    folder = out / "a-short"
    assert short_check.problems(folder) == []
    assert made["credits"] == str(folder / "credits.json")
    [credit] = json.loads((folder / "credits.json").read_text(encoding="utf-8"))
    assert credit == {
        "scene": 1,
        "id": "pexels:3",
        "source": "pexels",
        "page": "https://www.pexels.com/video/3/",
        "maker": "Ann",
        "maker_page": "https://www.pexels.com/@ann",
        "terms": "https://www.pexels.com/license/",
    }
    assert json.loads((folder / "footage.json").read_text(encoding="utf-8"))["scenes"][0]["taken"] == "pexels:3"
    raw = _ffmpeg(
        *("-i", str(folder / "video.mp4"), "-frames:v", "1", "-vf"),
        *("scale=in_color_matrix=bt709,crop=16:16:200:200,scale=1:1,format=rgb24", "-f", "rawvideo", "-"),
    )
    assert np.abs(np.frombuffer(raw, np.uint8).astype(int) - (0x30, 0x60, 0xA0)).max() <= 6, "the clip is shown"

    asked = len(pexels.requests)
    short._stocked(board, short.plan(board.scenes, short._speak(board)), footage.configured())
    assert len(pexels.requests) == asked, "a second run asks the network for nothing"


def test_stock_footage_has_to_last_its_line_once_it_is_spoken_and_the_fade_after_it(
    tmp_path: Path, pexels: Net
) -> None:
    _answers(pexels, _clip(tmp_path / "found.mp4", 4))
    board = _board(
        # 2.0 s and 0.7 round it fit the 3 s clip; the half second of the fade does not.
        Scene("2.0 s said", Stock("a desk")),
        Scene("2.0 s more", Stock("a desk"), join="fade"),
        Scene("9.0 s too long", Stock("a desk")),
    )
    with pytest.raises(Refused) as refused:
        _render(board, tmp_path / "out")

    [reason] = refused.value.reasons
    assert reason.startswith('Scene 3 ("a desk"): no clip fits, of 3 found') and "9.70 s" in reason
    assert _addresses(pexels, "videos.pexels.com") == [], "no clip is fetched for a run that stops"
    assert not (tmp_path / "out").exists()

    timed = short.plan(board.scenes[:2], short._speak(board))
    shown, chosen = short._stocked(_board(*board.scenes[:2]), timed, footage.configured())
    assert [clip.key for _, clip in chosen.taken] == ["pexels:3", "pexels:2"]
    assert all(isinstance(scene.show, Footage) for scene in shown.scenes)


def test_stock_footage_has_to_last_the_whole_beats_its_scene_does(tmp_path: Path, pexels: Net) -> None:
    # At 80 beats a minute 2.4 s to read is four beats, 3 s; with a fade after it, the 3 s clip is too short.
    board = _board(
        Scene("Read this.", Stock("a desk"), silent=True), Scene("Read this.", Card("One"), silent=True, join="fade")
    )

    found = short.survey(board, tmp_path / "out")
    assert found["scenes"] == {"scene 1": "pexels:3"}

    hurried = _board(Scene("Read this.", Stock("a desk"), silent=True, beats=1))
    with pytest.raises(Refused, match="Scene 1 .* it needs 4 beats"):
        short.survey(hurried, tmp_path / "out")


def test_a_clip_shorter_than_its_source_says_stops_the_render(tmp_path: Path, pexels: Net) -> None:
    _answers(pexels, _clip(tmp_path / "found.mp4", 1))

    with pytest.raises(Refused, match=r"Scene 1 .*pexels_2-1080x1920\.mp4 has 1\.00 s .* needs 3\.00 s"):
        _render(_board(Scene("Read this.", Stock("a desk"), silent=True)), tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_a_file_that_is_no_clip_is_not_kept(tmp_path: Path, pexels: Net) -> None:
    pexels.answers["videos.pexels.com"] = publish.Response(200, {}, b"<html>busy</html>")
    board = _board(Scene("Read this.", Stock("a desk"), silent=True))

    for asked in (1, 2):
        with pytest.raises(Refused, match="Scene 1 .*pexels:2's file is no clip"):
            _render(board, tmp_path / "out")
        assert len(_addresses(pexels, "videos.pexels.com")) == asked, "the next run asks for it again"


def test_stock_footage_with_no_key_stops_before_anything_is_spoken(tmp_path: Path) -> None:
    voice = Tone()
    board = _board(Scene("1.0 said", Stock("a desk")), voice=voice)

    for run in (lambda: _render(board, tmp_path / "out"), lambda: short.survey(board, tmp_path / "out")):
        with pytest.raises(Refused, match="PEXELS_API_KEY or PIXABAY_API_KEY"):
            run()
    assert voice.said == [] and not (tmp_path / "out").exists()


def test_the_footage_command_writes_a_sheet_to_choose_from_and_renders_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pexels: Net
) -> None:
    pexels.answers["images.pexels.com"] = publish.Response(200, {}, b"JPG")
    document = {
        "format": storyboard.FORMAT,
        "page": {"slug": "a-short", "title": "A short", "summary": "One."},
        "picked": True,
        "scenes": [
            # Neither a file that is missing nor a line of another scene keeps a person from choosing.
            {"text": "Spoken.", "footage": {"file": "gone.mp4"}},
            {"text": "Read this.", "silent": True, "stock": {"words": "a desk"}},
        ],
    }
    board = tmp_path / "board.json"
    board.write_text(json.dumps(document), encoding="utf-8")

    assert cli.main(["short", "footage", str(board)]) == 0
    made = json.loads(capsys.readouterr().out)
    folder = tmp_path / "out" / "a-short" / "footage"
    assert made["contact sheet"] == str(folder / "contact-sheet.html") and made["scenes"] == {
        "scene 2": "no clip named"
    }
    assert {path.name for path in folder.iterdir()} == {"contact-sheet.html", "footage.json", "frames"}
    assert (folder / "contact-sheet.html").read_text(encoding="utf-8").count("<img") == 3
    assert [path.name for path in folder.parent.iterdir()] == ["footage"], "no video"
    assert _addresses(pexels, "videos.pexels.com") == [], "no clip is fetched to look at"

    document["scenes"][1]["stock"]["pick"] = "pexels:1"  # type: ignore[index]
    board.write_text(json.dumps(document), encoding="utf-8")
    assert cli.main(["short", "footage", str(board)]) == 1, "a clip that cannot be shown"
    assert "covers the frame" in json.loads(capsys.readouterr().out)["problems"][0]

    del document["scenes"][1]  # type: ignore[attr-defined]
    board.write_text(json.dumps(document), encoding="utf-8")
    assert cli.main(["short", "footage", str(board)]) == 1
    assert "No scene of it shows stock footage" in capsys.readouterr().err
