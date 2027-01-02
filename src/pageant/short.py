"""Render a storyboard (``storyboard.py``): a vertical video made from files a person already has.

``pageant short`` writes a folder as ``pageant record`` does: ``video.mp4`` (1080x1920, H.264 and AAC),
``cover.jpg`` (its first frame), ``captions.vtt``, ``report.md`` and ``report.json``, and ``lesson.json``, the
page an upload is known by.

- **The time is the lines'.** Every spoken line is spoken first, each on its own (``narrate.speak``), and its
  scene lasts its line with the lead before it and the breath after it that a lesson's has; a silent one
  lasts as long as it takes to read (``timeline.reading_seconds``), or longer where it says. A scene is a whole
  number of frames, and the video is its scenes end to end: each picture changes at the frame its line starts at.
- **The text is on the beat.** Where the music has a tempo (``pulse``), a silent scene starts on one of its beats
  and ends on another, the first by which its line has been read. So a spoken scene before a silent one runs on
  to a beat, which is under a beat more.
- **The pictures are ffmpeg's.** Footage is cut, scaled and cropped to the frame by ffmpeg, to the frame:
  a clip played on a filmed page trails the film's clock. A still is moved in on slowly, and a card, painted
  once by Chromium, is held. Each is converted to BT.709 on its way in (``to_bt709``).
- **Stock footage becomes footage.** A scene of it is searched for (``footage.py``) once its length is known, and
  its clip, fetched and kept, is cut as any other; ``footage.json`` and ``credits.json`` beside the video say what
  was found and whose it is. ``survey`` does the searching alone, for a person to choose from.
- **The captions are the film's.** They are painted by ``film.py`` over nothing, a frame for each of the
  video's, and ffmpeg lays them over the pictures in the one encode. So are a line in large (a ``statement``),
  the layer that darkens the picture behind it, and the mark in its corner: before each frame the film says
  what is up, and how far (``drawn``). A line in large that does not fit stops the run; nothing is shrunk.
- **A cross-fade** begins where its line starts, the scene before running on under it, so a video with one
  is as long as its lines too, and the scene before has to have the half second more.

A clip's length is checked against its scene's, and a spoken scene's is known only once its line is spoken.
So what can be told before is checked before anything is spoken (``look``): a file that is missing, unreadable
or smaller than the frame, and the whole length of a silent scene. The rest is checked once the lines are
spoken and before anything is painted or any folder made (``lengths``). Either way every scene at fault
is named and nothing is written but the voice's own cache, which the next run finds.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright

from pageant import bundle, footage, loudness, mixdown, music, narrate, publish, report, studio, timeline, typeface
from pageant.camera import PHONE
from pageant.film import FLAGS, FPS, Film, concat
from pageant.frame import CLEAR
from pageant.storyboard import Card, Footage, Refused, Scene, Still, Stock, Storyboard, check, document, named

WIDTH, HEIGHT = PHONE.frame
#: How long a cross-fade takes, in frames: half a second.
FADE = FPS // 2
#: How long a line in large takes to come up, in frames. It is fully up for as long as it takes to read after.
RISE = 8
#: How far off its beat a file's music may be by the video's end, in seconds, where it is started again.
OFF_BEAT = 0.05
#: How much larger a still is at its scene's end than at its start.
MOVE_IN = 1.08
#: The least a spoken scene lasts, in seconds: the lead and the breath round a line of no length.
SPOKEN_LEAST = studio.VOICE_LEAD + studio.VOICE_GAP
#: A clip's last frame is held this long at most, in seconds, where its file's length is rounded up past it.
SLACK = 0.1
#: What a clip of stock footage has to be to be shown.
RULE = footage.Rule(footage.Frame(WIDTH, HEIGHT))
#: The folder ``survey`` writes into, in the video's own.
SURVEY = "footage"
#: The containers of the pictures a still may be, as ffprobe names them.
PICTURES = frozenset({"png_pipe", "jpeg_pipe", "webp_pipe", "image2"})
#: What ffmpeg's scale filter calls each YUV matrix a file may be tagged with. BT.601's has two names in a file
#: and one here, as not every ffmpeg's filter knows the other (``bt470bg``).
MATRICES = {
    "bt709": "bt709",
    "smpte170m": "bt601",
    "bt470bg": "bt601",
    "smpte240m": "smpte240m",
    "fcc": "fcc",
    "bt2020nc": "bt2020",
    "bt2020c": "bt2020",
}
#: The primaries, other than BT.709's, and the curves ffmpeg's colorspace filter converts from.
PRIMARIES = frozenset({"bt470m", "bt470bg", "smpte170m", "smpte240m", "film", "smpte431", "smpte432", "bt2020"})
CURVES = frozenset({"gamma22", "gamma28", "smpte170m", "smpte240m", "iec61966-2-1", "bt2020-10", "bt2020-12"})
#: The curves of high dynamic range, which has to be brought down to a screen's: PQ and HLG.
HDR = frozenset({"smpte2084", "arib-std-b67"})
#: The page the film paints on: nothing, which the overlay draws over.
PAGE = "data:text/html,<!doctype html><title>Pageant</title><body></body>"
TAGS = "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
#: Each frame of a stream on the video's own clock, so a cut and a fade fall on the frame they are given.
CLOCKED = f"settb=1/{FPS},setpts=N,fps={FPS}"


@dataclass(frozen=True)
class Media:
    """What a file's picture is, as ffprobe reads it: its size as it is shown, its length and its colour."""

    width: int
    height: int
    #: How long its picture lasts, in seconds; 0 for a still picture.
    seconds: float
    pixels: str = ""
    matrix: str = ""
    primaries: str = ""
    curve: str = ""
    full: bool = False
    #: Whether its pixels are not square, and so are made square first.
    stretched: bool = False

    @property
    def hdr(self) -> bool:
        return self.curve in HDR


@dataclass(frozen=True)
class Timed:
    """A scene in the video: the frame it starts at, its frames, and those it runs on under the next one's fade."""

    scene: Scene
    start: int
    frames: int
    under: int = 0
    clip: narrate.Clip | None = None

    @property
    def seconds(self) -> float:
        return self.frames / FPS

    @property
    def shown(self) -> int:
        """How many frames of its picture the video takes."""

        return self.frames + self.under


def probe(file: Path) -> Media:
    """What ``file``'s picture is, or ``ValueError`` if ffprobe reads none in it."""

    entries = (
        "stream=width,height,sample_aspect_ratio,duration,pix_fmt,color_space,color_primaries,color_transfer,"
        "color_range:stream_side_data=rotation:frame_side_data=rotation:format=format_name"
    )
    answer = _ffprobe(file, "-read_intervals", "%+#1", "-show_frames", "-show_entries", entries)
    stream = next(iter(answer.get("streams", [])), None)
    if not stream or not stream.get("width"):
        raise ValueError("ffmpeg reads no picture in it")
    kinds = set(str(answer.get("format", {}).get("format_name", "")).split(","))
    width, height = int(stream["width"]), int(stream["height"])
    across, _, down = str(stream.get("sample_aspect_ratio", "")).partition(":")
    stretched = across.isdigit() and down.isdigit() and int(across) > 0 and int(down) > 0 and across != down
    if stretched:
        width = round(width * int(across) / int(down))
    # A phone writes a clip as its sensor lies and says how to turn it, which ffmpeg does as it reads it.
    sides = [*stream.get("side_data_list", [])]
    sides += [side for frame in answer.get("frames", []) for side in frame.get("side_data_list", [])]
    turned = next((float(side["rotation"]) for side in sides if "rotation" in side), 0.0)
    if round(turned / 90) % 2:
        width, height = height, width
    return Media(
        width,
        height,
        0.0 if kinds & PICTURES else _lasts(file, stream),
        pixels=str(stream.get("pix_fmt", "")),
        matrix=str(stream.get("color_space", "")),
        primaries=str(stream.get("color_primaries", "")),
        curve=str(stream.get("color_transfer", "")),
        full=stream.get("color_range") == "pc",
        stretched=stretched,
    )


def _lasts(file: Path, stream: Mapping[str, Any]) -> float:
    """How long the picture lasts: as its stream says or, in a container whose streams do not (WebM), to the
    end of its last packet. The file's own length may be its sound's."""

    if stream.get("duration"):
        return float(stream["duration"])
    packets = _ffprobe(file, "-show_entries", "packet=pts_time,duration_time").get("packets", [])
    ends = [float(p["pts_time"]) + float(p.get("duration_time", 0)) for p in packets if "pts_time" in p]
    return max(ends, default=0.0)


def _ffprobe(file: Path, *arguments: str) -> dict[str, Any]:
    done = subprocess.run(  # noqa: S603 -- ffprobe, with arguments this module spells
        ["ffprobe", "-v", "error", "-select_streams", "v:0", *arguments, "-of", "json", str(file)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise ValueError("ffmpeg cannot read it")
    answer: dict[str, Any] = json.loads(done.stdout)
    return answer


def _has_zscale() -> bool:
    done = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return " zscale " in done.stdout


def look(board: Storyboard) -> dict[int, Media]:
    """Each footage's and still's picture, by its scene's index; or ``Refused``, with every file that is
    missing, unreadable, smaller than the frame or shorter than its scene is already known to be."""

    found: list[str] = []
    media: dict[int, Media] = {}
    pictures = [("The storyboard's mark", board.mark)]
    if board.music.file is not None and not Path(board.music.file).is_file():
        found.append(f"The storyboard's music: there is no file at {board.music.file}.")
    for index, scene in enumerate(board.scenes):
        name, show = named(index, scene.text), scene.show
        if isinstance(show, Card):
            pictures.append((name, show.picture))
            continue
        if isinstance(show, Stock):
            continue
        file = Path(show.file)
        if not file.is_file():
            found.append(f"{name}: there is no file at {file}.")
            continue
        try:
            seen = probe(file)
        except ValueError as error:
            found.append(f"{name}: {file} is not a file it can show: {error}.")
            continue
        media[index] = seen
        if isinstance(show, Footage) and not seen.seconds:
            found.append(f"{name}: {file} is a picture; show it as a still.")
        elif isinstance(show, Still) and seen.seconds:
            found.append(f"{name}: {file} is not a PNG, JPEG or WebP picture; show a clip as footage.")
        if seen.width < WIDTH or seen.height < HEIGHT:
            found.append(
                f"{name}: {file} is {seen.width}x{seen.height}, smaller than the frame, {WIDTH}x{HEIGHT}, it has to cover."
            )
        if seen.hdr and not _has_zscale():
            found.append(
                f"{name}: {file} is in high dynamic range, which takes an ffmpeg built with zscale (libzimg) to convert."
            )
        if isinstance(show, Footage) and seen.seconds and show.start >= seen.seconds:
            found.append(f"{name}: {file} lasts {seen.seconds:.2f} s, and the scene starts {show.start:g} s into it.")
    for name, picture in pictures:
        if picture is None:
            continue
        if Path(picture).suffix.lower() not in studio.PICTURE_TYPES:
            found.append(f"{name}: {picture} is not an SVG, PNG, JPEG or WebP file, known by its suffix.")
        elif not Path(picture).is_file():
            found.append(f"{name}: there is no file at {picture}.")
    # A silent scene's length is known now, and a spoken one's is its lead and its breath at the least. A scene
    # already at fault is not measured too.
    beats = pulse(board)
    found += paced(board.scenes, beats)
    if found:
        raise Refused(found)
    lengths(plan(board.scenes, {}, beats), media)
    return media


def pulse(board: Storyboard) -> music.Pulse | None:
    """Where the beats of the storyboard's music are, or ``None`` where it has none or its file states no tempo."""

    score = board.music
    if score.file is not None:
        return music.Pulse(60 / score.tempo, score.first_beat or 0.0) if score.tempo else None
    beds = {"none": None, "seeded": music.tuning(board.page.folder).pulse}
    return beds.get(score.bed, music.BED.pulse)


def reads(scene: Scene) -> float:
    """The least a silent scene lasts, in seconds: its line read, and come up first where it is in large."""

    return timeline.reading_seconds(scene.line) + (RISE / FPS if scene.style == "statement" else 0.0)


def paced(scenes: Sequence[Scene], beats: music.Pulse | None) -> list[str]:
    """Why each silent scene given less time than its line takes to read cannot be rendered."""

    found = []
    for index, scene in enumerate(scenes):
        if not scene.silent:
            continue
        least, name = reads(scene), named(index, scene.text)
        needs = f"{math.ceil(least / beats.beat - 1e-6)} beats" if beats else ""
        if scene.beats is not None and beats and scene.beats * beats.beat < least - 1e-6:
            given = "1 beat" if scene.beats == 1 else f"{scene.beats} beats"
            found.append(f"{name}: it is given {given}, and its line takes {least:.2f} s to read: it needs {needs}.")
        elif scene.seconds is not None and scene.seconds < least - 1e-6:
            found.append(
                f"{name}: it is given {scene.seconds:g} s, and its line takes {least:.2f} s to read"
                + (f": it needs {needs}." if needs else ".")
            )
    return found


def _looped(board: Storyboard, seconds: float, beats: music.Pulse | None) -> None:
    """Refuse a file with a tempo that ends before the video does and, started again, is off its beat."""

    if board.music.file is None or beats is None or not any(scene.silent for scene in board.scenes):
        return
    file = Path(board.music.file)
    lasts = float(_ffprobe(file, "-show_entries", "format=duration").get("format", {}).get("duration", 0))
    if lasts <= 0 or lasts >= seconds:
        return
    off = abs(lasts - round(lasts / beats.beat) * beats.beat) * (math.ceil(seconds / lasts) - 1)
    if off > OFF_BEAT:
        raise Refused(
            [
                f"The storyboard's music: {file} lasts {lasts:.2f} s and the video {seconds:.2f} s, and {file.name} "
                "started again is off its beat. Name a longer one, or cut it to a whole number of its beats."
            ]
        )


def key(index: int) -> str:
    """A scene's line by name, as the voice and the report say it."""

    return f"scene {index + 1}"


def _on_beat(start: int, seconds: float, beats: music.Pulse) -> int:
    """The frame of the first beat ``seconds`` or more after the frame ``start``, which is taken to be on a beat
    where it is the frame nearest to one."""

    at = start / FPS
    nearest = beats.first + round((at - beats.first) / beats.beat) * beats.beat
    if abs(nearest - at) * FPS < 0.51:
        at = nearest
    count = math.ceil((at + seconds - beats.first) / beats.beat - 1e-6)
    return math.floor((beats.first + count * beats.beat) * FPS + 0.5)


def plan(scenes: Sequence[Scene], clips: Mapping[str, narrate.Clip], beats: music.Pulse | None = None) -> list[Timed]:
    """Each scene's place in the video: a silent scene from a beat to a beat, where the music has any. A spoken
    line with no clip yet is given the least it can last."""

    timed: list[Timed] = []
    start = 0
    for index, scene in enumerate(scenes):
        clip = clips.get(key(index))
        if scene.silent:
            given = scene.beats * beats.beat if scene.beats and beats else scene.seconds or 0.0
            seconds = max(reads(scene), given)
        else:
            seconds = SPOKEN_LEAST + (clip.seconds if clip else 0.0)
        # Up to a whole frame, so a line is never cut; a length that is one already stays it.
        frames = math.ceil(seconds * FPS - 1e-6)
        after = scenes[index + 1] if index + 1 < len(scenes) else None
        end = start + frames
        if beats and (scene.silent or (after is not None and after.silent)):
            end = _on_beat(start, seconds, beats)
            # How far a line not spoken yet runs on is not known, only that the next scene starts on a beat.
            frames = frames if not scene.silent and clip is None else end - start
        timed.append(Timed(scene, start, frames, FADE if after is not None and after.join == "fade" else 0, clip))
        start = end
    return timed


def lengths(timed: Sequence[Timed], media: Mapping[int, Media]) -> None:
    """Refuse, naming each, every scene whose clip ends before it does and was not asked to loop."""

    found = []
    for index, part in enumerate(timed):
        show = part.scene.show
        if not isinstance(show, Footage) or show.loop:
            continue
        left, needs = media[index].seconds - show.start, part.shown / FPS
        if left < needs - 0.5 / FPS:
            least = "" if part.scene.silent or part.clip else "at least "
            fade = f", {part.under / FPS:g} s of it under the next scene's fade" if part.under else ""
            found.append(
                f"{named(index, part.scene.text)}: {show.file} has {left:.2f} s from {show.start:g} s on, and the "
                f"scene needs {least}{needs:.2f} s{fade}. Name a longer clip, start it earlier, or let it loop."
            )
    if found:
        raise Refused(found)


# ── Stock footage ────────────────────────────────────────────────────────────


def _timed(board: Storyboard, clips: Mapping[str, narrate.Clip]) -> list[Timed]:
    """Each scene's place in the video, as the render has it, so a clip is asked to last as long as it is shown."""

    return plan(board.scenes, clips, pulse(board))


def _wanted(timed: Sequence[Timed]) -> list[footage.Wanted]:
    """What each scene of stock footage asks for, its clip as long as the scene and any fade after it."""

    return [
        footage.Wanted(show.words, show.start + part.shown / FPS, show.pick, index + 1)
        for index, part in enumerate(timed)
        if isinstance(show := part.scene.show, Stock)
    ]


def _askable(board: Storyboard, sources: Sequence[footage.Source]) -> None:
    """Refuse what is known of the stock footage before a line is spoken: a clip not named, and no source to ask."""

    wanted = _wanted(_timed(board, {}))
    if board.picked:
        footage.unpicked(wanted)
    footage.askable(wanted, sources)


def _stocked(
    board: Storyboard, timed: Sequence[Timed], sources: Sequence[footage.Source]
) -> tuple[Storyboard, footage.Plan]:
    """``board`` with each scene of stock footage showing its clip's file, found and fetched, and the plan of them."""

    chosen = footage.plan(_wanted(timed), sources, rule=RULE, require_picks=board.picked, cache=footage.CACHE)
    files = footage.fetch_plan(chosen, sources, rule=RULE, cache=footage.CACHE)
    found = []
    for number, taken in chosen.taken:
        try:
            probe(files[number])
        except ValueError as error:
            # Kept for good, it would stop every run after this one.
            files[number].unlink()
            found.append(f"{named(number - 1, board.scenes[number - 1].text)}: {taken.key}'s file is no clip: {error}.")
    if found:
        raise Refused(found)
    scenes = [
        replace(scene, show=Footage(files[index + 1], start=scene.show.start, focus=scene.show.focus))
        if isinstance(scene.show, Stock)
        else scene
        for index, scene in enumerate(board.scenes)
    ]
    return replace(board, scenes=tuple(scenes)), chosen


def survey(board: Storyboard, out: Path) -> dict[str, Any]:
    """Search for ``board``'s stock footage and render nothing: every candidate of each scene in ``footage.json``
    and, a still of each, in a contact sheet, in a folder of the video's own in ``out``.

    Where a scene of stock footage is spoken its line is spoken first, as its clip has to last as long; the lines
    are kept, and a render does not speak them again. ``problems`` are the scenes that cannot be shown yet.
    """

    check(document(board))
    stock = [scene for scene in board.scenes if isinstance(scene.show, Stock)]
    if not stock:
        raise Refused(["No scene of it shows stock footage."])
    if hurried := paced(board.scenes, pulse(board)):
        raise Refused(hurried)
    sources = footage.configured()
    try:
        footage.askable(_wanted(_timed(board, {})), sources, searching=True)
        clips = {} if all(scene.silent for scene in stock) else _speak(board)
        wanted = _wanted(_timed(board, clips))
        found = footage.survey(wanted, sources, rule=RULE, require_picks=board.picked, cache=footage.CACHE)
    except footage.Refused as refused:
        raise Refused(refused.reasons) from None
    folder = out / board.page.folder / SURVEY
    footage.write_plan(found, folder)
    sheet = footage.contact_sheet(found, folder, publish.urllib_transport)
    return {
        "contact sheet": str(sheet),
        "candidates": str(folder / footage.FOOTAGE),
        "scenes": {
            f"scene {choice.scene}": choice.taken.key if choice.taken else "no clip named" for choice in found.choices
        },
        "problems": list(found.problems),
    }


# ── The pictures ─────────────────────────────────────────────────────────────


def _cropped(media: Media, focus: Sequence[float]) -> tuple[float, float, float, float]:
    """Where the frame is cut from ``media`` scaled to cover it (left and top), and where ``focus`` is in the frame."""

    scale = max(WIDTH / media.width, HEIGHT / media.height)
    across, down = media.width * scale, media.height * scale
    left = min(max(focus[0] * across - WIDTH / 2, 0), max(across - WIDTH, 0))
    top = min(max(focus[1] * down - HEIGHT / 2, 0), max(down - HEIGHT, 0))
    return left, top, focus[0] * across - left, focus[1] * down - top


def to_bt709(media: Media, focus: Sequence[float] = (0.5, 0.5)) -> str:
    """The filters that make ``media`` a frame of the video: square pixels, scaled to cover it, cropped about
    ``focus``, and in BT.709 in TV range.

    A file that names no matrix is read as BT.709, as a picture this large is, unless it is a JPEG, which is
    BT.601. Other primaries are converted where the file is tagged with them, and high dynamic range is
    brought down to a screen's.
    """

    left, top, _, _ = _cropped(media, focus)
    cover = f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase:force_divisible_by=2"
    crop = f"crop={WIDTH}:{HEIGHT}:{left:.0f}:{top:.0f},setsar=1"
    square = ["scale=iw*sar:ih", "setsar=1"] if media.stretched else []
    read = "full" if media.full else "tv"
    if media.hdr:
        primaries = media.primaries if media.primaries in {"bt2020", "smpte432"} else "bt2020"
        matrix = "bt709" if media.matrix == "bt709" else "bt2020nc"
        linear = f"zscale=tin={media.curve}:min={matrix}:pin={primaries}:rin={read}:t=linear:npl=203"
        down = ["format=gbrpf32le", "zscale=p=bt709", "tonemap=tonemap=mobius:desat=0"]
        return ",".join([*square, cover, crop, linear, *down, "zscale=t=bt709:m=bt709:r=tv", "format=yuv420p", TAGS])
    source = ""
    if not media.pixels.startswith(("rgb", "bgr", "gbr", "argb", "abgr", "pal")):
        untagged = "bt601" if media.pixels.startswith("yuvj") else "bt709"
        full = media.full or media.pixels.startswith("yuvj")
        source = f":in_color_matrix={MATRICES.get(media.matrix, untagged)}:in_range={'full' if full else 'tv'}"
    filters = [*square, f"{cover}{source}:out_color_matrix=bt709:out_range=tv", "format=yuv420p", crop]
    if media.primaries in PRIMARIES:
        curve = media.curve if media.curve in CURVES else "bt709"
        filters.append(
            f"colorspace=all=bt709:range=tv:ispace=bt709:irange=tv:iprimaries={media.primaries}:itrc={curve}"
        )
    return ",".join([*filters, TAGS])


def _held(frames: int) -> str:
    """One picture held for ``frames`` frames."""

    return f"settb=1/{FPS},setpts=N,loop=loop={frames - 1}:size=1,{CLOCKED}"


def _moving(media: Media, focus: Sequence[float], frames: int) -> str:
    """The slow move in on a still: from the whole frame to ``MOVE_IN`` times larger, about its focus.

    Made by the perspective filter, which reads between pixels, so the move is even: ``zoompan`` and ``crop``
    step a pixel at a time, which shows as a shake in a move this slow.
    """

    _, _, x, y = _cropped(media, focus)
    # The filter counts its frames from 1.
    zoom = f"(1+{MOVE_IN - 1:g}*(on-1)/{max(frames - 1, 1)})"
    left, top = f"{x:.2f}*(1-1/{zoom})*W/{WIDTH}", f"{y:.2f}*(1-1/{zoom})*H/{HEIGHT}"
    right, bottom = f"{left}+W/{zoom}", f"{top}+H/{zoom}"
    corners = ":".join(
        f"{name}='{value}'"
        for name, value in zip(
            ("x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3"),
            (left, top, right, top, left, bottom, right, bottom),
            strict=True,
        )
    )
    return f"perspective={corners}:interpolation=cubic:sense=source:eval=frame"


def graph(timed: Sequence[Timed], media: Mapping[int, Media]) -> str:
    """The filter graph of the one encode: each scene's picture (an input each, in order), joined, with the
    captions (the input after them) laid over, as ``[v]``."""

    chains = []
    for index, part in enumerate(timed):
        show = part.scene.show
        if isinstance(show, Footage):
            # Its last frame is held for what its file's rounding leaves short, never for a missing length.
            filters = (
                f"setpts=PTS-STARTPTS,fps={FPS},tpad=stop_mode=clone:stop_duration={SLACK:g},"
                f"trim=end_frame={part.shown},{to_bt709(media[index], show.focus)},{CLOCKED}"
            )
        elif isinstance(show, Still):
            move = _moving(media[index], show.focus, part.shown)
            filters = f"{to_bt709(media[index], show.focus)},{_held(part.shown)},{move}"
        else:
            filters = f"{to_bt709(Media(WIDTH, HEIGHT, 0, pixels='rgb24'))},{_held(part.shown)}"
        chains.append(f"[{index}:v]{filters}[s{index}]")
    so_far = "s0"
    for index, part in enumerate(timed[1:], start=1):
        if part.scene.join == "fade":
            join = f"xfade=transition=fade:duration={FADE / FPS:.6f}:offset={part.start / FPS:.6f}"
        else:
            join = "concat=n=2:v=1:a=0"
        chains.append(f"[{so_far}][s{index}]{join},{CLOCKED}[j{index}]")
        so_far = f"j{index}"
    chains.append(f"[{len(timed)}:v]scale=out_color_matrix=bt709:out_range=tv,format=yuva420p,{CLOCKED}[drawn]")
    chains.append(f"[{so_far}][drawn]overlay=format=yuv420:eof_action=repeat,{TAGS}[v]")
    return ";".join(chains)


def encode(
    timed: Sequence[Timed], media: Mapping[int, Media], cards: Mapping[int, Path], drawn: Path, out: Path
) -> None:
    """The video's picture, with no sound: the scenes, joined, under the captions ``drawn`` lists (``film.concat``)."""

    inputs: list[str] = []
    for index, part in enumerate(timed):
        show = part.scene.show
        if isinstance(show, Footage):
            looped = ("-stream_loop", "-1") if show.loop else ()
            # A little more than the scene is read, so the frame its last one comes from is there.
            read = part.shown / FPS + 1
            # One thread to decode each: every clip is open at once, and a thread's frames of 4K are many.
            inputs += [*looped, "-threads", "1", "-ss", f"{show.start:.6f}", "-t", f"{read:.6f}", "-i", str(show.file)]
        else:
            inputs += ["-i", str(show.file) if isinstance(show, Still) else str(cards[index])]
    frames = sum(part.frames for part in timed)
    mixdown.ffmpeg(
        *inputs,
        *("-r", str(FPS), "-f", "concat", "-safe", "0", "-i", str(drawn)),
        *("-filter_complex", graph(timed, media), "-map", "[v]", "-an", "-fps_mode", "cfr", "-r", str(FPS)),
        *("-frames:v", str(frames), *studio.ENCODER, "-movflags", "+faststart", str(out)),
    )
    packets = _ffprobe(out, "-count_packets", "-show_entries", "stream=nb_read_packets")
    written = int(packets["streams"][0]["nb_read_packets"])
    if written != frames:
        raise RuntimeError(f"ffmpeg wrote {written} frames of the video's {frames}.")


# ── What Pageant draws ───────────────────────────────────────────────────────


def _address(picture: str | Path) -> str:
    return studio.data_address(Path(picture))


def _card(card: Card, board: Storyboard) -> dict[str, Any]:
    """A card as ``overlay.js`` draws it, its pictures in ``data:`` addresses."""

    return {
        "kicker": card.kicker,
        "title": card.title,
        "sub": card.sub,
        "points": list(card.points),
        "checks": card.checks,
        "mark": _address(board.mark) if card.mark and board.mark is not None else "",
        "picture": _address(card.picture) if card.picture is not None else "",
    }


async def paint(
    board: Storyboard, timed: Sequence[Timed], work: Path, chromium: str | None
) -> tuple[dict[int, Path], Path]:
    """Each card as a picture, by its scene's index, and the list of the captions' frames, one for each of the
    video's, painted over nothing."""

    frames = work / "frames"
    frames.mkdir()
    cards: dict[int, Path] = {}
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            executable_path=chromium, args=[*FLAGS, f"--force-device-scale-factor={PHONE.scale:g}"]
        )
        try:
            context = await browser.new_context(viewport=None)
            await context.add_init_script(script='window.__demoOptions = {"pointer": false};')
            await context.add_init_script(script=typeface.script())
            await context.add_init_script(path=studio.HERE / "overlay.js")
            page = await context.new_page()
            page.set_default_timeout(studio.WAIT_SECONDS * 1000)
            film = Film(await context.new_cdp_session(page), frames, screen=PHONE)
            await studio.set_screen(film, PHONE)
            # What the page does not paint is clear in the frame, not white.
            await film.cdp.send(
                "Emulation.setDefaultBackgroundColorOverride", {"color": {"r": 0, "g": 0, "b": 0, "a": 0}}
            )
            await film.start()
            try:
                await page.goto(PAGE)
                await page.wait_for_function("() => window.__demo && window.__demo.ready()")
                for index, part in enumerate(timed):
                    if isinstance(part.scene.show, Card):
                        cards[index] = await _plate(film, page, board, index, work)
                # A page of its own, which no card was drawn on.
                await page.goto(PAGE)
                await page.wait_for_function("() => window.__demo && window.__demo.ready()")
                await _stage(page, board)
                await _lines(film, timed, board.mark_corner is not None)
            finally:
                await film.stop()
        finally:
            await browser.close()
    drawn = work / "frames.txt"
    drawn.write_text(concat(film.shots), encoding="utf-8")
    return cards, drawn


async def _plate(film: Film, page: Any, board: Storyboard, index: int, work: Path) -> Path:
    """The card of the scene at ``index`` as a PNG the size of the frame, laid out above its line."""

    scene = board.scenes[index]
    assert isinstance(scene.show, Card)  # noqa: S101 -- its caller's own check, for the type
    answer = await page.evaluate(
        "([spec, caption]) => window.__demo.plate(spec, caption)", [_card(scene.show, board), scene.text]
    )
    if not answer["drawn"]:
        raise Refused([f"{named(index, scene.text)}: its card's picture or mark is not one the page can draw."])
    if not answer["fits"]:
        raise Refused([f"{named(index, scene.text)}: its card's words do not fit above its line; give it fewer."])
    picture = await film.picture()
    if picture is None:
        raise RuntimeError("Chromium painted no picture of a card.")
    out = work / f"card-{index}.png"
    out.write_bytes(picture)
    return out


async def _stage(page: Any, board: Storyboard) -> None:
    """Set what the lines in large and the mark are drawn in, and refuse, naming each, every line that does not fit."""

    box = [side / PHONE.scale for side in (CLEAR.left, CLEAR.top, CLEAR.width, CLEAR.height)]
    corner = board.mark_corner
    mark = _address(board.mark) if corner and board.mark is not None else ""
    if not await page.evaluate("(given) => window.__demo.stage(...given)", [box, mark, (corner or "").split("-")[-1]]):
        raise Refused([f"The storyboard's mark: {board.mark} is not a picture the page can draw."])
    found = []
    for index, scene in enumerate(board.scenes):
        if scene.style == "statement" and not await page.evaluate("(text) => window.__demo.fits(text)", scene.text):
            found.append(
                f"{named(index, scene.text)}: its line does not fit on three lines in large; give it fewer words."
            )
    if found:
        raise Refused(found)


def drawn(timed: Sequence[Timed], index: int, at: int, marked: bool) -> dict[str, Any]:
    """What is up in the frame ``at`` frames into the scene at ``index``, as ``overlay.js``'s ``frame`` draws it.

    A line in large comes up over ``RISE`` frames, but for the video's first, which is up at once and on its
    cover. The dark layer and the mark change with the picture at a cut, and come and go as the line does at a fade.
    """

    def over(part: Timed) -> dict[str, float]:
        shade = (part.scene.shade or "even") if part.scene.style == "statement" else ""
        return {
            "even": float(shade == "even"),
            "graded": float(shade == "graded"),
            "mark": float(marked and not isinstance(part.scene.show, Card)),
        }

    scene, held = timed[index].scene, over(timed[index])
    risen = min((at + 1) / RISE, 1.0)
    if scene.join == "fade" and index:
        before = over(timed[index - 1])
        held = {name: round(before[name] + (held[name] - before[name]) * risen, 4) for name in held}
    large = scene.style == "statement"
    return {
        "caption": None if large else scene.text,
        "statement": scene.text if large else None,
        "up": round(1 - (1 - risen) ** 3, 4) if large and index else 1.0,
        **held,
    }


async def _lines(film: Film, timed: Sequence[Timed], marked: bool) -> None:
    """Film the lines: what is up in a frame (``drawn``) is drawn in the hook of that frame, so it is in it
    and in none before. The first line is up as the video starts, and is on its cover."""

    first = 0
    changes: dict[int, dict[str, Any]] = {}
    for index, part in enumerate(timed):
        # Nothing moves in a scene once its line is up.
        for at in range(min(RISE, part.frames)):
            changes[part.start + at] = drawn(timed, index, at, marked)
    total = sum(part.frames for part in timed)

    async def before(number: int) -> None:
        nonlocal first
        if not first:
            first = number
            film.roll()
        at = number - first
        if at == total:
            film.rolling = False
        if at not in changes:
            return
        answer = await film.cdp.send(
            "Runtime.evaluate", {"expression": f"window.__demo.frame({json.dumps(changes[at])})"}
        )
        if answer.get("exceptionDetails"):
            raise RuntimeError(f"The line at {at / FPS:g} s was not drawn: {answer['exceptionDetails']}")

    film.before = before
    await film.until(film.hooked + 1)
    await film.until(first + total)
    film.before = None
    filmed = sum(shot.frames for shot in film.shots)
    if filmed != total:
        raise RuntimeError(f"The film kept {filmed} frames of the video's {total}.")


# ── The video ────────────────────────────────────────────────────────────────


def _score(board: Storyboard) -> music.Score:
    """What plays under the lines, as the mix takes it."""

    if board.music.file is not None:
        return board.music.file
    beds: dict[str, music.Score] = {
        "": music.compose,
        "calm": music.compose,
        "seeded": music.Seeded(board.page.folder),
        "none": None,
    }
    return beds[board.music.bed]


def _speak(board: Storyboard) -> dict[str, narrate.Clip]:
    """A clip for each spoken scene's line, by its ``key``, each spoken on its own so it stays with its picture."""

    lines: dict[str, dict[str, Any]] = {}
    for index, scene in enumerate(board.scenes):
        if not scene.silent:
            lines[key(index)] = {
                "text": scene.text,
                **({"spoken": scene.spoken} if scene.spoken else {}),
                **({"speed": scene.speed} if scene.speed is not None else {}),
            }
    if not lines:
        return {}
    voice = board.voice
    if isinstance(voice, str | Mapping):
        voice = narrate.Voice(voice, speed=board.speed, lang=board.language)
    try:
        return narrate.speak(lines, voice, board.pronounce, speed=board.speed)
    except ValueError as error:
        # A line whose written and spoken words cannot be matched, which is told before any is spoken; a voice
        # that is not there.
        raise Refused([str(error)]) from None


def _runs(timed: Sequence[Timed]) -> list[int]:
    """How many frames in a row each picture is, as the report reads a film's: a card is one held still, and
    footage and a still's move are taken as changing at every frame."""

    return [
        run for part in timed for run in ([part.frames] if isinstance(part.scene.show, Card) else [1] * part.frames)
    ]


async def render(
    board: Storyboard, out: Path, *, chromium: str | None = None, keep_work: bool = False
) -> dict[str, Any]:
    """Render ``board``, whose files are found already (``Storyboard.within``), into a folder of its own in
    ``out``, and say what was made. ``Refused``, with every scene at fault, where it cannot be: nothing is
    written then, and a video an earlier run left there is as it was."""

    check(document(board))
    sources = footage.configured()
    chosen: footage.Plan | None = None
    try:
        _askable(board, sources)
        media = look(board)
        clips = _speak(board)
        beats = pulse(board)
        timed = _timed(board, clips)
        lengths(timed, media)
        _looped(board, sum(part.frames for part in timed) / FPS, beats)
        if any(isinstance(scene.show, Stock) for scene in board.scenes):
            board, chosen = _stocked(board, timed, sources)
            media, timed = look(board), _timed(board, clips)
            lengths(timed, media)
    except footage.Refused as refused:
        raise Refused(refused.reasons) from None

    made = not out.exists()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"{board.page.folder}-", dir=out))
    try:
        return await _render(board, timed, media, chosen, out, work, chromium)
    finally:
        if not keep_work:
            shutil.rmtree(work)
            if made and not any(out.iterdir()):
                out.rmdir()


async def _render(
    board: Storyboard,
    timed: Sequence[Timed],
    media: Mapping[int, Media],
    chosen: footage.Plan | None,
    out: Path,
    work: Path,
    chromium: str | None,
) -> dict[str, Any]:
    # Made whole in the work folder, then moved into place.
    folder = work / "made"
    folder.mkdir()
    cards, drawn = await paint(board, timed, work, chromium)
    picture, mp4 = work / "picture.mp4", folder / bundle.VIDEO
    encode(timed, media, cards, drawn, picture)
    _cover(picture, work / "cover.png", folder / bundle.COVER)

    seconds = sum(part.frames for part in timed) / FPS
    spoken = [(part.start / FPS + studio.VOICE_LEAD, part.clip) for part in timed if part.clip is not None]
    voiced = [(at, at + clip.seconds) for at, clip in spoken]
    score, target, bed = _score(board), loudness.target(None, upright=True), None
    sound = bool(spoken) or score is not None
    mixed = work / "mixed.mp4"
    if sound:
        bed = mixdown.mix(
            [(at, clip.file) for at, clip in spoken],
            (),
            seconds,
            picture,
            mixed,
            work,
            target,
            music=score,
            duck=board.music.duck,
            level=board.music.level,
            voiced=voiced,
        )
    language = ("-metadata:s:a:0", f"language={narrate.track_language(board.language)}") if spoken else ()
    mixdown.ffmpeg(
        *("-i", str(mixed if sound else picture), "-map", "0", "-c", "copy", *language),
        *("-metadata", f"title={board.page.title}", "-movflags", "+faststart", str(mp4)),
    )

    cues = []
    for part in timed:
        at = part.start / FPS
        words = studio.said(part.scene.text, part.clip, at + studio.VOICE_LEAD) if part.clip is not None else ()
        cues += timeline.phrases(timeline.Cue(at, at + part.seconds, part.scene.line, words))
    (folder / bundle.CAPTIONS).write_text(timeline.webvtt(cues), encoding="utf-8")
    quality = report.build(
        seconds=seconds,
        fps=FPS,
        size=(WIDTH, HEIGHT),
        lines=[
            report.Line(
                part.start / FPS,
                part.start / FPS + part.seconds,
                part.scene.line,
                SPOKEN_LEAST + part.clip.seconds if part.clip is not None else 0.0,
                timeline.reading_seconds(part.scene.line) if part.clip is None else 0.0,
            )
            for part in timed
        ],
        voiced=voiced,
        runs=_runs(timed),
        chapters=(),
        loudness=report.measure_loudness(mp4) if sound else None,
        target=target if sound else None,
        music={"level": board.music.level, **bed._asdict()} if bed is not None else None,
        timed={key(index): part.clip.timed for index, part in enumerate(timed) if part.clip is not None},
        encoding=report.measure_picture(mp4),
        cues=cues,
    )
    beats = pulse(board)
    quality["beat"] = {"seconds": beats.beat, "first": beats.first} if beats else None
    quality["scenes"] = [
        {
            "frame": part.start,
            "frames": part.frames,
            "shows": type(part.scene.show).__name__.lower(),
            "join": part.scene.join,
            "line": round(part.clip.seconds, 4) if part.clip is not None else None,
            "style": part.scene.style,
            "beats": part.scene.beats,
            "seconds": part.scene.seconds,
            "text": part.scene.line,
        }
        for part in timed
    ]
    report.write(folder, quality, board.page.title)
    bundle.write_page(board.page, folder)
    final = out / board.page.folder
    final.mkdir(exist_ok=True)
    if chosen is not None:
        footage.write(chosen, (), folder)
    else:
        # An earlier video's, whose clips are not in this one.
        for name in (footage.FOOTAGE, footage.CREDITS):
            (final / name).unlink(missing_ok=True)
    for file in sorted(folder.iterdir()):
        file.replace(final / file.name)
    return {
        "bundle": str(final),
        "video": str(final / bundle.VIDEO),
        "seconds": round(seconds, 2),
        "frames": sum(part.frames for part in timed),
        "scenes": len(timed),
        "spoken": len(spoken),
        "report": str(final / report.MARKDOWN),
        **({"credits": str(final / footage.CREDITS)} if chosen is not None else {}),
        "to look at": quality["findings"],
    }


def _cover(picture: Path, frame: Path, out: Path) -> None:
    """The video's first frame as a JPEG, by way of a PNG: its colours as a screen shows them, not as it holds them."""

    mixdown.ffmpeg(
        *("-i", str(picture), "-frames:v", "1"),
        *("-vf", "scale=in_color_matrix=bt709:in_range=tv,format=rgb24", str(frame)),
    )
    studio.still(frame, out)


__all__ = [
    "Media",
    "Timed",
    "drawn",
    "encode",
    "graph",
    "lengths",
    "look",
    "paced",
    "paint",
    "plan",
    "probe",
    "pulse",
    "render",
    "survey",
    "to_bt709",
]
