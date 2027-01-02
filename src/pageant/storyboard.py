"""A storyboard: a vertical video as its scenes in order, each a line and what it shows.

A lesson films a product's page; a storyboard is made from files a person already has. Its file is
Python naming a ``STORYBOARD``, as a lesson's names its ``LESSON``, or the same said as a JSON document of
the format ``pageant-storyboard/1``, which is what a draft is held to before anyone renders it:

    STORYBOARD = Storyboard(
        page=pages.SHORT,
        scenes=(
            Scene("Notes pile up.", Footage("desk.mp4", start=2)),
            Scene("Notebook keeps them on one page.", Still("page.png"), join="fade"),
            Scene("Wherever you write.", Stock("typing on a laptop"), silent=True),
            Scene("Try it today.", Card("Notebook", sub="One page"), silent=True),
        ),
    )

The format is written down in ``SPEC.md`` and as a JSON Schema with its case table, beside the lesson's
(``schema.py``). ``check`` holds a storyboard of either kind to it, and to the few rules the schema cannot
state (``rules``); the files it names are looked at when it is rendered (``short.py``). Standard library
only, so a draft is checked with nothing else installed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, is_dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pageant import bundle, footage, schema

if TYPE_CHECKING:
    from pageant.narrate import Speaker

FORMAT = "pageant-storyboard/1"
#: The beds a storyboard can name: ``none`` is no music. A bed added here needs no new version of the format.
BEDS = ("calm", "seeded", "none")
#: What a scene may show, by the member that says it.
SHOWS = ("footage", "still", "card", "stock")
_SCHEMA = schema.load(schema.STORYBOARD)


class Refused(ValueError):
    """A storyboard that cannot be rendered: every reason, each naming its scene."""

    def __init__(self, reasons: Sequence[str]) -> None:
        self.reasons = tuple(reasons)
        super().__init__("This storyboard cannot be rendered:\n" + "\n".join(f"- {reason}" for reason in reasons))


@dataclass(frozen=True)
class Footage:
    """A video clip, cut to its scene's length from ``start``; its own sound is dropped."""

    file: str | Path
    #: Where in the clip the scene starts, in seconds.
    start: float = 0.0
    #: Whether a clip that ends before its scene starts again from its beginning.
    loop: bool = False
    #: The point the picture is cropped about, as shares of its width and its height.
    focus: tuple[float, float] = (0.5, 0.5)


@dataclass(frozen=True)
class Still:
    """A PNG, JPEG or WebP picture, held with a slow move in on ``focus``."""

    file: str | Path
    focus: tuple[float, float] = (0.5, 0.5)


@dataclass(frozen=True)
class Card:
    """A title card, as a lesson's (``Studio.card``)."""

    title: str
    kicker: str = ""
    sub: str = ""
    points: tuple[str, ...] = ()
    checks: bool = False
    #: A picture over the words: an SVG, PNG, JPEG or WebP file.
    picture: str | Path | None = None
    #: Whether the card draws ``Storyboard.mark``.
    mark: bool = True


@dataclass(frozen=True)
class Stock:
    """A clip of free stock footage, found by search words (``footage.py``) and credited beside the video."""

    #: What to search for, in English, for this scene alone: at most 100 characters.
    words: str
    #: The clip a person chose, by its source and its id there: ``"pexels:123"``.
    pick: str | None = None
    #: As a ``Footage``'s.
    start: float = 0.0
    focus: tuple[float, float] = (0.5, 0.5)


#: What a scene may show.
Show = Footage | Still | Card | Stock


@dataclass(frozen=True)
class Scene:
    #: The line, as the caption shows it.
    text: str
    show: Show
    #: What the voice says, where it says the line differently.
    spoken: str = ""
    #: The line's own speed, in place of the storyboard's.
    speed: float | None = None
    #: The line is shown and not spoken, for as long as it takes to read.
    silent: bool = False
    #: How a silent line is drawn: ``caption``, small in its box at the foot, or ``statement``, large and heavy in
    #: the middle of what the players leave clear (``frame.py``), over a darkened picture, with a ``*starred*`` part
    #: in the accent colour.
    style: Literal["caption", "statement"] = "caption"
    #: How a statement's picture is darkened: ``even``ly, unless it says, or ``graded``, most behind the line.
    shade: Literal["even", "graded"] | None = None
    #: How long a silent scene lasts where that is more than its line takes to read: in beats of the music, or in
    #: seconds, which run on to a beat where the music has a tempo.
    beats: int | None = None
    seconds: float | None = None
    #: How the scene before gives way to this one.
    join: Literal["cut", "fade"] = "cut"

    @property
    def line(self) -> str:
        """The line as it is read: a statement's without the stars that mark its accent."""

        return self.text.replace("*", "") if self.style == "statement" else self.text


@dataclass(frozen=True)
class Music:
    """What plays under the lines: one of ``BEDS`` (``calm``, unless it says), or an audio file."""

    bed: str = ""
    file: str | Path | None = None
    #: How much of the track the mix keeps, and how far the voice presses it down, as a lesson's
    #: ``music_level`` and ``duck``.
    level: float = 0.14
    duck: float = 1.0
    #: A file's beats a minute, and the time of one of its beats, its first, in seconds (0, unless it says). A bed
    #: has its own. Nothing listens to a file to find them.
    tempo: float | None = None
    first_beat: float | None = None


@dataclass(frozen=True)
class Storyboard:
    #: Its page, whose ``folder`` the video is written into.
    page: bundle.Page
    scenes: tuple[Scene, ...]
    #: As ``Lesson.voice``: a name, or, in a Python file alone, a blend or a voice of another engine.
    voice: str | Mapping[str, float] | Speaker = "af_heart"
    speed: float = 1.0
    language: str = "en-us"
    music: Music = field(default_factory=Music)
    #: The product's mark, which the cards draw.
    mark: str | Path | None = None
    #: The corner of what the players leave clear that the mark is drawn in, small, over every scene but a card.
    mark_corner: Literal["top-left", "top-right"] | None = None
    #: Whether every clip of stock footage has to be one a person named (``Stock.pick``): a scene with none
    #: named then stops the render.
    picked: bool = False
    #: As ``Lesson.pronounce``, in a Python file alone: a document's scene has its ``spoken``.
    pronounce: Mapping[str, str] = field(default_factory=dict)

    def within(self, folder: Path) -> Storyboard:
        """This storyboard with each file it names found from ``folder``, its own file's."""

        def shown(show: Show) -> Show:
            if isinstance(show, Stock):
                return show
            if isinstance(show, Card):
                return show if show.picture is None else replace(show, picture=folder / show.picture)
            return replace(show, file=folder / show.file)

        return replace(
            self,
            scenes=tuple(replace(scene, show=shown(scene.show)) for scene in self.scenes),
            music=self.music if self.music.file is None else replace(self.music, file=folder / self.music.file),
            mark=None if self.mark is None else folder / self.mark,
        )


def document(board: Storyboard) -> dict[str, Any]:
    """``board`` as a document of the format. What only a Python file can say, a voice that is not a name and
    ``pronounce``, is left out of it."""

    page = {key: value for key, value in bundle.page_data(board.page).items() if key != "format"}
    return {
        "format": FORMAT,
        "page": {"folder": board.page.folder, **page},
        **({"voice": board.voice} if isinstance(board.voice, str) else {}),
        "speed": board.speed,
        "language": board.language,
        "music": _said(board.music),
        **({"mark": str(board.mark)} if board.mark is not None else {}),
        **({"mark_corner": board.mark_corner} if board.mark_corner is not None else {}),
        **({"picked": True} if board.picked else {}),
        "scenes": [
            {**_said(replace(scene, show=None)), type(scene.show).__name__.lower(): _said(scene.show)}  # type: ignore[arg-type]
            for scene in board.scenes
        ],
    }


def _said(value: Any) -> dict[str, Any]:
    """A dataclass's members as JSON writes them, without those left empty."""

    if not is_dataclass(value):
        return {}
    said = {}
    for name, held in vars(value).items():
        if held is None or held == "":
            continue
        said[name] = str(held) if isinstance(held, Path) else list(held) if isinstance(held, tuple) else held
    return said


def rules(data: Mapping[str, Any]) -> list[schema.Problem]:
    """Each rule of the format a schema cannot state that ``data``, a document its schema takes, breaks."""

    found = []

    def broken(at: str, message: str) -> None:
        found.append(schema.Problem(at, "rule", message))

    music = data.get("music", {})
    if "bed" in music and "file" in music:
        broken("/music", "names a bed and a file, and one of them plays.")
    if music.get("bed", BEDS[0]) not in BEDS:
        broken("/music/bed", f"is not a bed Pageant has: {', '.join(BEDS)}.")
    for member in ("tempo", "first_beat"):
        if member in music and "file" not in music:
            broken(f"/music/{member}", "is a file's, and the music names none; a bed has its own.")
    if "file" in music and "first_beat" in music and "tempo" not in music:
        broken("/music/first_beat", "is of no use without the file's tempo.")
    beating = "tempo" in music if "file" in music else music.get("bed") != "none"
    if "mark_corner" in data and "mark" not in data:
        broken("/mark_corner", "is a corner for the storyboard's mark, and it names none.")
    picks: set[str] = set()
    for index, scene in enumerate(data["scenes"]):
        at = f"/scenes/{index}"
        shows = [name for name in SHOWS if name in scene]
        if len(shows) != 1:
            broken(at, f"shows {' and '.join(shows) or 'nothing'}; a scene shows one of {', '.join(SHOWS)}.")
        if index == 0 and scene.get("join") == "fade":
            broken(f"{at}/join", "is a fade, and the first scene has none before it to fade from.")
        if scene.get("silent"):
            for member in ("spoken", "speed"):
                if member in scene:
                    broken(f"{at}/{member}", "is the voice's, and a silent scene's line is not spoken.")
        else:
            for member in ("beats", "seconds"):
                if member in scene:
                    broken(f"{at}/{member}", "is a silent scene's; a spoken one lasts as long as its line.")
        if "beats" in scene and "seconds" in scene:
            broken(f"{at}/seconds", "is its length twice: a scene is given beats or seconds.")
        elif "beats" in scene and scene.get("silent") and not beating:
            broken(f"{at}/beats", "has no beat to count: the storyboard's music has no tempo.")
        if scene.get("style") == "statement":
            if not scene.get("silent"):
                broken(f"{at}/style", "is a statement, which is shown and not spoken: the scene is to be silent.")
            if "card" in scene:
                broken(
                    f"{at}/style", "is a statement, which is drawn over footage or a still; a card has its own words."
                )
            if scene["text"].count("*") % 2:
                broken(f"{at}/text", "has a star with no other to close it; a *starred* part is in the accent colour.")
            elif not scene["text"].replace("*", "").strip():
                broken(f"{at}/text", "is nothing but stars.")
        elif "shade" in scene:
            broken(f"{at}/shade", "darkens the picture behind a statement, and the scene's line is a caption.")
        pick = scene.get("stock", {}).get("pick", "")
        if not pick:
            continue
        if pick.partition(":")[0] not in footage.SOURCES:
            broken(f"{at}/stock/pick", f"is from no source Pageant has: {', '.join(footage.SOURCES)}.")
        elif pick in picks:
            broken(f"{at}/stock/pick", "is a clip another scene shows, and no clip is shown twice.")
        picks.add(pick)
    return found


def check(data: Any) -> None:
    """Refuse, with every reason at once, a document the format's schema or its ``rules`` refuse."""

    found = schema.problems(data, _SCHEMA) or rules(data)
    if found:
        raise Refused([_worded(problem, data) for problem in found])


def named(index: int, text: str) -> str:
    """A scene as a refusal names it: its number, from 1, and its line."""

    return f"Scene {index + 1} (“{text if len(text) <= 50 else text[:49] + '…'}”)"


def _worded(problem: schema.Problem, data: Any) -> str:
    scene = re.match(r"/scenes/(\d+)", problem.at)
    if scene is None:
        return str(problem)
    index = int(scene.group(1))
    held = data["scenes"][index]
    text = held.get("text") if isinstance(held, dict) else None
    where = problem.at[scene.end() :]
    return f"{named(index, text if isinstance(text, str) else '')}{', ' + where if where else ''}: {problem.message}"


def read(data: Any) -> Storyboard:
    """The storyboard a document says, or ``Refused`` with every reason."""

    check(data)
    page = data["page"]
    return Storyboard(
        page=bundle.Page(
            folder=page.get("folder", page["slug"]),
            slug=page["slug"],
            title=page["title"],
            summary=page["summary"],
            body=page.get("body_markdown", ""),
            category=page.get("category", "tutorials"),
            tags=tuple(page.get("tags", ())),
            youtube_url=page.get("youtube_url", ""),
        ),
        scenes=tuple(_scene(scene) for scene in data["scenes"]),
        music=Music(**_known(Music, data.get("music", {}))),
        **{
            name: data[name] for name in ("voice", "speed", "language", "mark", "mark_corner", "picked") if name in data
        },
    )


def _known(kind: type, data: Mapping[str, Any]) -> dict[str, Any]:
    """The members of ``data`` that ``kind`` has; a reader passes over the others."""

    fields = kind.__dataclass_fields__  # type: ignore[attr-defined]
    return {name: tuple(value) if isinstance(value, list) else value for name, value in data.items() if name in fields}


def _scene(data: Mapping[str, Any]) -> Scene:
    kind, said = next(
        (kind, data[name]) for name, kind in zip(SHOWS, (Footage, Still, Card, Stock), strict=True) if name in data
    )
    words = {name: value for name, value in _known(Scene, data).items() if name != "show"}
    return Scene(show=kind(**_known(kind, said)), **words)


def read_file(file: Path) -> Storyboard:
    """The storyboard a JSON file says, its files found from its own folder."""

    def no_number(word: str) -> None:
        raise ValueError(f"{word} is no number JSON has")

    try:
        data = json.loads(file.read_text(encoding="utf-8"), parse_constant=no_number)
    except ValueError as error:
        raise Refused([f"{file} is not a JSON document: {error}"]) from None
    return read(data).within(file.resolve().parent)


__all__ = [
    "BEDS",
    "FORMAT",
    "SHOWS",
    "Card",
    "Footage",
    "Music",
    "Refused",
    "Scene",
    "Still",
    "Stock",
    "Storyboard",
    "check",
    "document",
    "named",
    "read",
    "read_file",
    "rules",
]
