"""Record a lesson as code: the real app in a real browser, with a voice, captions and chapters.

A lesson is a storyboard: a table of what it says, and its steps, each a highlight, a click or a
caption. The studio starts the lesson's app (``apps.py``), opens it in Chromium's headless shell at
1280x720 CSS pixels and a device scale of 1.5, so frames are 1920x1080 and text is sharp, or on a
phone's screen held upright, 360x640 at 3 for 1080x1920 frames (``Lesson.screen``), draws the
cursor, spotlight, captions and cards over the page (``overlay.js``), and paints every frame of the
video itself, 60 a second, on a clock it keeps (``film.py``): every motion in it, the pointer's, a
scroll's, a fade's, is as even on a slow machine as on a fast one. A lesson that lets it zooms
in on what each spotlight shows (``Lesson.zoom``, ``camera.py``). It writes a folder of the
lesson's own in the output folder, named by its page, which is the lesson's bundle (``bundle.py``):

- ``video.mp4``: H.264 and AAC at 1080p (1080x1920 on a phone's screen) and 60 fps, with its chapters as markers;
- ``cover.jpg``: the poster, which is the title card;
- ``captions.vtt``: the captions, every line spoken;
- ``chapters.vtt`` and ``chapters.txt``: the chapters, for a web page's player and for a
  YouTube description;
- ``lesson.json``: its page.

Every line is spoken before the recording starts (``narrate.py``), so each caption is held
exactly as long as its voice, and the sound is mixed in at the end (``mixdown.py``). A step the app
no longer has (a locator that finds nothing) stops the recording with an error, and the page is
kept as ``failure.png`` beside it, so an app that changed never ships a stale video.

A step that goes to another page (a link, a form post, a redirect such as a checkout's) starts a
new document, and the overlay starts afresh in each, so the studio keeps what is on screen (the
chapter label, the caption, the title card and where the pointer is) and draws it on every page
the lesson goes to as that page loads. ``rehearse`` runs a lesson as ``record`` does, with nothing
spoken or filmed and every long wait cut short, to find a step the app no longer has before a
recording spends its minutes on it.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import math
import mimetypes
import os
import shutil
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from re import Pattern
from typing import Any, Literal

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import FloatRect, Frame, Locator, Page, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from pageant import apps, bundle, camera, loudness, mixdown, music, narrate, report, timeline, typeface
from pageant.apps import App, Running
from pageant.camera import LANDSCAPE, WHOLE, Screen, View
from pageant.film import FLAGS, FPS, PAINT_SECONDS, Film, concat
from pageant.music import Score

HERE = Path(__file__).resolve().parent
#: The frame a lesson chose for its thumbnail (``Studio.thumbnail``), in the work folder.
THUMBNAIL_SHOT = "thumbnail-shot.jpg"
#: What the encode does to each frame, the PNGs the film kept (sRGB, full range): keep its top-left, the screen's
#: frame (``film.SPARE``); convert it once to BT.709 in TV range, as HD is read wherever no tag is; and sample it
#: to 4:2:0, and the frames themselves say so (``setparams``: ffmpeg 9 keeps only the matrix from the encoder's
#: options). The file says so three ways (``PICTURE_TAGS``). Frames that were JPEGs were BT.601, and tagged as it.
PICTURE_FILTER = (
    "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
    "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
)
PICTURE_TAGS = ("-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv")
#: A keyframe at least every two seconds at 60 frames a second, and four reference frames, which keeps a 1080p60
#: file at level 4.2 (x264's default of five makes it 5.0).
KEYFRAMES = ("-g", str(2 * FPS), "-refs", "4")
#: How a video's picture is encoded, once: a lesson's, and a storyboard's (``short.py``).
ENCODER = ("-c:v", "libx264", "-preset", "slow", "-crf", "20", *KEYFRAMES, *PICTURE_TAGS)
#: The largest thumbnail YouTube takes, in bytes: 2 MB.
THUMBNAIL_BYTES = 2 * 1024 * 1024
#: A voice starts a moment after its caption fades in, and the next line waits a breath after it.
VOICE_LEAD = 0.25
VOICE_GAP = 0.45
#: A step that scrolls to an element reads its box this often, in seconds, until two reads agree,
#: and moves on this long after the scroll began at most. Chromium's smooth scroll takes longer the
#: further it goes: about 450 ms for 500 px, and 1.5 s for the longest.
SETTLE_POLL = 0.12
SETTLE_CAP = 3.0
#: A draw that a page load cuts off is made again on the page that replaced it, up to this many
#: pages in a row.
DRAW_ATTEMPTS = 3
#: What a card's or the thumbnail's picture may be (``Lesson.pictures``), by its file's suffix, and the
#: type its ``data:`` address names: the pictures every browser draws in an ``<img>``.
PICTURE_TYPES = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
#: In a rehearsal, no wait is longer than this, in seconds.
REHEARSAL_WAIT = 0.25
#: How long the spotlight takes to fade out, in seconds (``overlay.js``).
SPOT_FADE = 0.35
#: How long, in real seconds, a frame waits for the page to draw the pointer and the camera before it
#: is painted without them.
HOOK_WAIT = 1.0
#: The foot of the landscape screen a caption of two lines covers, in CSS pixels (``Screen.band``).
CAPTION_BAND = LANDSCAPE.band
#: How far, in CSS pixels, an element may have moved by the time the mouse goes down before the
#: pointer goes after it (``Studio.click``).
AIM = 3.0
#: How many frames a step waits for a view transition to end before it skips it (``Studio.glide``):
#: a page change's fades last a fraction of a second, and Chromium gives up on one after four.
TRANSITION_FRAMES = 90
#: How long a step's own waits for the page (Playwright's) may take, in the machine's seconds: the
#: page moves only as frames are painted, which a busy machine paints more slowly, so the 30 s
#: Playwright's waits default to is the machine's time, not the film's, and too short.
WAIT_SECONDS = 180
#: Whether an element is in view already, so a step that points at it does not scroll there: all of
#: it on screen, and either in a bar that stays put as the page scrolls (fixed, or sticky, which
#: Chromium scrolls the page under rather than bring it nearer) or above the captions (the screen's
#: ``band``, its argument) with nothing over its middle, such as a sticky top bar.
IN_VIEW = """(el, band) => {
  const r = el.getBoundingClientRect();
  if (!r.width || !r.height || r.top < 0 || r.left < 0 || r.bottom > innerHeight || r.right > innerWidth) {
    return false;
  }
  for (let at = el; at; at = at.parentElement) {
    if (["fixed", "sticky"].includes(getComputedStyle(at).position)) return true;
  }
  const over = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return r.bottom <= innerHeight - band && !!over && el.contains(over);
}"""


def _clock_defined(clock: str) -> str:
    """A function for the page to wait on: whether ``clock`` (``Lesson.page_clock``) names a function there yet."""

    return f"() => {{ try {{ return typeof ({clock}) === 'function'; }} catch (error) {{ return false; }} }}"


def _clock_call(clock: str, seconds: float) -> str:
    """The call that draws the page at ``seconds``: ``clock`` called with it as the expression names it, so a
    method keeps its object; awaited, for a function that is ``async``. ``false`` where the page has no such
    function in the document it is on, which is a page between documents."""

    return (
        "(async () => {"
        f" try {{ if (typeof ({clock}) !== 'function') return false; }} catch (error) {{ return false; }}"
        f" await ({clock})({json.dumps(seconds)}); return true; }})()"
    )


@dataclass(frozen=True)
class Mark:
    """A product's mark, drawn on the title cards: the address its app serves it at, and the file.

    The card loads it from the page's own origin, so an app's CSP allows it; the filmed terminal's
    page serves the same file at the same address.
    """

    url: str
    file: Path


@dataclass(frozen=True)
class Lesson:
    #: Its page on the site, which names the folder it is recorded into.
    page: bundle.Page
    #: The title card, which is also the poster: ``kicker``, ``title`` and ``sub``.
    title: Mapping[str, str]
    #: Every line, by key: ``text`` is the caption, and ``spoken`` what the voice says instead, if anything;
    #: ``speed``, the line's own speed; ``file``, a recording a person made, played in place of the voice's.
    narration: Mapping[str, Mapping[str, Any]]
    run: Callable[[Studio], Awaitable[None]]
    #: The app the lesson films, and how to start it (``apps.py``).
    app: App
    #: Kokoro's voice by name, or a blend of several: a mapping of names to weights, ``{"am_onyx": 0.6,
    #: "am_michael": 0.4}``, which speaks in the weighted mean of their style vectors (``narrate.py``); or
    #: another voice, any object that keeps ``narrate.Speaker``, which Kokoro is then never loaded for.
    voice: str | Mapping[str, float] | narrate.Speaker = "af_heart"
    #: How fast the voice speaks, 1 being its own pace (0.5 to 2); a line's ``speed`` is its own.
    speed: float = 1.0
    #: The narration's language: what Kokoro speaks in (``en-us``, ``en-gb``, ``fr-fr``, ``es``, ...), and
    #: the audio track's language tag (``eng``). Another voice keeps its own, and the tag follows this.
    language: str = "en-us"
    color_scheme: Literal["light", "dark"] = "light"
    #: Steps before the recording starts, on the page itself (``studio.page``): what an
    #: earlier lesson showed, so this one starts where it left off.
    setup: Callable[[Studio], Awaitable[None]] | None = None
    #: Stand-in programs on the app's PATH and the terminal's, each a name and what it runs with this
    #: Python: a script and its first arguments, such as a stand-in for a service the app calls.
    commands: Mapping[str, Sequence[str | Path]] = field(default_factory=dict)
    mark: Mark | None = None
    #: Pictures a card or the thumbnail may show beside its words, by name: each an SVG, PNG, JPEG or WebP
    #: file. A card names one as its ``picture`` (the title card, a step's ``s.card`` and ``s.tell``, and the
    #: thumbnail's words alike), which is drawn to the left of the card's words on the landscape screen and
    #: above them on a phone's. It reaches the page as a ``data:`` address, so the app's CSP has to allow
    #: ``img-src data:``: a card whose picture the page does not draw stops the lesson.
    pictures: Mapping[str, Path] = field(default_factory=dict)
    #: Where the chapter label sits: ``top-right``, or ``top-left`` for an app whose controls are on the right.
    label_corner: Literal["top-right", "top-left"] = "top-right"
    #: How long the label shows after its chapter starts, in seconds; ``None`` keeps it up until the next one.
    label_seconds: float | None = None
    #: Words the voice says differently from how they are written, each respelled in every line it speaks
    #: (``pronounce.py``): ``{"example.io": "example dot eye oh"}``. The captions keep the written form.
    pronounce: Mapping[str, str] = field(default_factory=dict)
    #: The mix's loudness in LUFS (``loudness.py``), for every recording of the lesson, unless it is ``None``:
    #: then each is mixed for where it plays, -14, what YouTube plays every video at, for the YouTube cut and
    #: a vertical video, and -16, what web players expect, for the lesson's own recording on a computer's screen.
    loudness: float | None = None
    #: How far the camera may zoom in on what a spotlight shows: 1, the default, never zooms; 2 shows
    #: it up to twice as large (``camera.py``). The captions, the label and the cards keep their size.
    #: Only on the landscape screen: on a phone's, the page is laid out for the phone already.
    zoom: float = 1.0
    #: The YouTube thumbnail's words: a short ``title`` (a ``*starred*`` part in the accent colour), and
    #: optionally a ``kicker`` above it (the title card's, unless given) and a ``brand`` beside the
    #: ``mark``; and a ``picture`` of ``Lesson.pictures``, if it names one, standing between the words and
    #: the frame. The frame is the one the lesson chose with ``Studio.thumbnail``; the YouTube cut
    #: (``record(youtube=True)``) composes it, as ``thumbnail.jpg``. Only on the landscape screen.
    thumbnail: Mapping[str, str] | None = None
    #: The screen the lesson is filmed on (``camera.py``): a computer's, ``LANDSCAPE``, unless it says;
    #: or a phone's held upright, ``camera.PHONE``, for a vertical video, where the page is laid out for
    #: a phone and the overlay too, and the captions stay in the picture, as such a video is watched.
    screen: Screen = LANDSCAPE
    #: Whether the video opens on the title card (``title``, which is also the poster): up before the video
    #: starts, for the lesson's own steps to lift. ``False`` opens on the page, and the poster is the video's
    #: first frame. ``title`` is still the video's name in its file and its report, and the card's words
    #: wherever the lesson's own steps draw it again.
    title_card: bool = True
    #: Whether the pointer is drawn (``overlay.js``): the arrow, or a fingertip on a phone's screen, and the
    #: ripple a click makes. ``False`` draws neither, and the page sees no mouse until a step moves it; a
    #: step that glides or clicks still moves the mouse and clicks.
    pointer: bool = True
    #: Whether captions are drawn into the picture, as the lesson's own recording draws them. ``False``
    #: draws none, as the YouTube cut draws none; ``captions.vtt`` has every line either way.
    captions_drawn: bool = True
    #: What plays under the voice (``mixdown.py``): Pageant's own bed (``music.compose``) unless it says;
    #: ``None`` for none; ``music.Seeded()``, a bed of its own in another key and tempo, seeded by the lesson's
    #: folder (``music.Seeded("words")`` by those words); the path of an audio file, which is mixed from the
    #: video's start, looped to its length and faded out; or a function of a length in seconds that returns
    #: the track, an array of shape ``(samples, 2)`` of floats between -1 and 1 at 48 kHz, made as the bed
    #: is, for the mix puts every track under the voice at the bed's level. A lesson with no narration, no
    #: click and no typing has no sound, as it always had, unless it names music of its own.
    music: Score = music.compose
    #: How much of the music's track the mix keeps, 0.14 unless it says: the bed sits 17 dB under full scale
    #: at it. Over 0 and up to 1; ``music=None`` is none. The report says how far under the voice it sat.
    music_level: float = mixdown.MUSIC_LEVEL
    #: How deep the voice presses the music down, as a multiple of a tutorial's: 1, which takes a steady tone
    #: about 4 dB lower while a line is spoken; 0.5 about half as far, for a film whose music is the point;
    #: 0 not at all, up to 6 (``mixdown.py``).
    duck: float = mixdown.DUCK
    #: A function the page draws itself with, named as an expression (``"window.render"``), which the film
    #: calls before each frame of the video with its time in seconds: frame ``n`` is drawn by ``render(n / 60)``,
    #: so a page that is a function of its time is filmed frame by frame, whatever the machine takes to
    #: paint it. It may be ``async``, though the page's own timers do not run while it is called. ``None``
    #: leaves the page to run on the film's time, as a product's does.
    page_clock: str | None = None

    def __post_init__(self) -> None:
        if not self.screen.landscape:
            if self.zoom > 1:
                raise ValueError(
                    "The camera zooms on the landscape screen only: a lesson on another screen keeps zoom at 1, "
                    "its page laid out for that screen already."
                )
            if self.thumbnail is not None:
                raise ValueError("A YouTube thumbnail is composed for a lesson on the landscape screen only.")
        # What the mix and the voice cannot take is refused as the lesson is made, not once it has been filmed.
        if isinstance(self.voice, Mapping):
            narrate.blend(self.voice)
        elif not isinstance(self.voice, str | narrate.Speaker):
            raise TypeError(
                f"A lesson's voice is a Kokoro voice's name, a blend of them, or a narrate.Speaker, not {self.voice!r}."
            )
        narrate.check_speed(self.speed)
        for key, line in self.narration.items():
            if "speed" in line:
                narrate.check_speed(line["speed"], f"The line {key!r}'s speed")
            if line.get("file") and not Path(line["file"]).is_file():
                raise ValueError(f"The line {key!r} names the file {line['file']}, which is not there.")
        mixdown.check_duck(self.duck)
        mixdown.check_level(self.music_level)
        if not (self.music is None or callable(self.music) or isinstance(self.music, str | os.PathLike)):
            raise TypeError(
                "A lesson's music is None, the path of an audio file, or a function of a length in seconds "
                f"that makes the track, not {self.music!r}."
            )
        for name, file in self.pictures.items():
            if Path(file).suffix.lower() not in PICTURE_TYPES:
                raise ValueError(
                    f"Lesson.pictures[{name!r}] is {file}: a picture is an SVG, PNG, JPEG or WebP file, "
                    "known by its suffix."
                )
        for where, words in (("title card", self.title), ("thumbnail", self.thumbnail or {})):
            named = words.get("picture")
            if named and named not in self.pictures:
                raise ValueError(f"The {where} names the picture {named!r}, which Lesson.pictures does not hold.")
        if self.page_clock is not None and not (isinstance(self.page_clock, str) and self.page_clock.strip()):
            raise ValueError(
                f"A lesson's page_clock is the name of a function on its page, such as 'window.render', not {self.page_clock!r}."
            )

    @property
    def slug(self) -> str:
        """The folder the lesson is recorded into, and its name for a YouTube upload."""

        return self.page.folder


def _files(served: Mapping[str, Path]) -> type[BaseHTTPRequestHandler]:
    """A server for the filmed terminal's page, and the product's mark at its address: nothing else."""

    class Files(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = served.get(self.path.split("?", 1)[0])
            if path is None:
                self.send_error(404)
                return
            body = path.read_bytes()
            kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", f"{kind}; charset=utf-8" if kind == "text/html" else kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Files


@dataclass
class _Caption:
    start: float
    text: str
    end: float | None = None
    #: How long its voice took with the lead before it and the breath after; 0 for a line not spoken.
    spoken: float = 0.0
    #: Each word of its text and when its voice says it (``timeline.Cue.words``); none for a line not spoken.
    words: tuple[tuple[str, float, float], ...] = ()


def said(text: str, clip: narrate.Clip, start: float) -> tuple[tuple[str, float, float], ...]:
    """The words of ``text`` with the times its ``clip``, which begins at ``start``, says them; none where
    the clip holds a different number of words."""

    if len(clip.words) != len(text.split()):
        return ()
    return tuple((word.text, start + word.start, start + word.end) for word in clip.words)


def _middle(box: FloatRect | None) -> tuple[float, float] | None:
    return None if box is None else (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def _held(before: FloatRect | None, after: FloatRect | None) -> bool:
    """Whether an element held still between two reads of its box: its middle, where the pointer
    goes, within half a pixel of where it was, or the element not shown at either."""

    was, now = _middle(before), _middle(after)
    if was is None or now is None:
        return was is None and now is None
    return math.dist(was, now) < 0.5


@dataclass
class Studio:
    """What a lesson's steps call. Times are seconds since the recording started."""

    page: Page
    lesson: Lesson
    clips: Mapping[str, narrate.Clip]
    work: Path
    #: The frames, and the clock the studio keeps by them (``film.py``).
    film: Film
    #: When the video starts, in seconds of film.
    started: float = 0.0
    captions: list[_Caption] = field(default_factory=list)
    spoken_only: list[timeline.Cue] = field(default_factory=list)
    spoken: list[tuple[float, Path]] = field(default_factory=list)
    #: When the voice spoke each line: its start and its end, in seconds of the video.
    voiced: list[tuple[float, float]] = field(default_factory=list)
    clicks: list[float] = field(default_factory=list)
    #: When each key was typed (``Studio.type``), which the mix gives a soft tick.
    keys: list[float] = field(default_factory=list)
    marks: list[timeline.Mark] = field(default_factory=list)
    voice_until: float = 0.0
    #: Where the pointer is: the middle of the screen until a step moves it.
    mouse: tuple[float, float] = field(init=False)
    #: The terminal page's address, and what a command typed there runs with.
    terminal_url: str = ""
    shell_env: Mapping[str, str] = field(default_factory=dict)
    where: str = "~"
    #: The chapter label on screen. It, the caption and the title card on screen, and the pointer at
    #: ``mouse``, are drawn again on every page the lesson goes to, as that page loads.
    label: str | None = None
    #: A rehearsal (``rehearse``): nothing is spoken or filmed, and no wait is longer than
    #: ``REHEARSAL_WAIT``.
    rehearsal: bool = False
    #: Whether a caption is drawn into the picture. The YouTube cut draws none: YouTube shows the
    #: lesson's ``captions.vtt`` itself, which the studio writes either way.
    captions_drawn: bool = True
    _caption: str | None = field(default=None, init=False, repr=False)
    _card: Mapping[str, Any] | None = field(default=None, init=False, repr=False)
    #: Each picture a card has drawn, by name, as its ``data:`` address, read from its file once.
    _pictures: dict[str, str] = field(default_factory=dict, init=False, repr=False)
    #: Takes away the script that hands what is on screen to the next document (``_carry``).
    _uncarry: Callable[[], Awaitable[None]] | None = field(default=None, init=False, repr=False)
    #: Takes the label down ``Lesson.label_seconds`` after its chapter started (``_label_after``).
    _label_down: asyncio.Task[None] | None = field(default=None, init=False, repr=False)
    _carrying: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)
    _drawing: set[asyncio.Task[None]] = field(default_factory=set, init=False, repr=False)
    #: The pointer on its way somewhere: its points, a frame each, from the frame after this one.
    _reaching: tuple[list[tuple[float, float]], int] | None = field(default=None, init=False, repr=False)
    #: Where the camera looks, and its move: from one view to another, from a frame, over so many frames.
    _view: View = field(default=WHOLE, init=False, repr=False)
    _move: tuple[View, View, int, int] | None = field(default=None, init=False, repr=False)
    #: The view the overlay was last drawn for, so a still camera on the whole screen costs no call a
    #: frame; ``None`` when a draw went unanswered, so the next frame draws again.
    _drawn_for: View | None = field(default=WHOLE, init=False, repr=False)
    #: The video starts with the next frame (``_begin``): the film's hook for that frame rolls and starts the clock.
    _starting: bool = field(default=False, init=False, repr=False)
    #: Whether the page is drawn by its own clock (``Lesson.page_clock``), once the video has started.
    _clocked: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        screen = self.lesson.screen
        self.mouse = (screen.width / 2, screen.height / 2)
        self.page.on("framenavigated", self._went)

    def clock(self) -> float:
        """Seconds since the video started, on the film's clock."""

        return self.film.clock() - self.started

    async def sleep(self, ms: float) -> None:
        await self._wait(ms / 1000)

    async def _wait(self, seconds: float) -> None:
        """Wait, as a recording does, in frames; a rehearsal waits ``REHEARSAL_WAIT`` at most."""

        await self.film.seconds(min(seconds, REHEARSAL_WAIT) if self.rehearsal else seconds)

    async def _begin(self) -> None:
        """Start the video with the next frame the film paints, and wait for that frame.

        The film rolls and the studio's clock starts inside the film's hook for that frame (``_start``),
        before the frame is painted, and so before the page is drawn for its time (``_draw_page``): the
        frame is the video's first, at time 0. Called from here, in a step, ``Film.roll`` would keep the
        frame already being painted, whose hook ran before the video started: with the page drawn for
        its time, that frame shows the page at some time before 0.
        """

        clock = self.lesson.page_clock
        if clock is not None:
            # The page may still be loading the function it is to be drawn with.
            try:
                await self.page.wait_for_function(_clock_defined(clock))
            except PlaywrightTimeoutError:
                raise RuntimeError(
                    f"The page has no function {clock} {WAIT_SECONDS:g} s after it loaded, "
                    "and Lesson.page_clock names the function it is drawn with."
                ) from None
        self._starting = True
        await self.film.until(self.film.hooked + 1)

    def _start(self) -> None:
        """The video starts with the frame the film is about to paint: it is kept, and it is time 0.

        A rehearsal keeps no frame, so it only starts the clock, which its page clock then draws by.
        """

        if not self.rehearsal:
            self.film.roll()
        self.started = self.film.clock()
        self._clocked = self.lesson.page_clock is not None

    async def _draw_page(self) -> None:
        """Draw the page at the video's time, as the lesson's page clock says: ``Lesson.page_clock`` called
        with the seconds since the video started, before the frame it is for is painted.

        The time is the frame's number over ``FPS``, worked out from the frames and not the seconds so that
        frame ``n`` is drawn by exactly ``n / 60``; the frames a cut leaves out are left out of it too, so the
        page stands still through one. A page between documents has nothing to draw on, or no such function
        yet: it is asked again at the next frame. A function that throws stops the recording with what it
        said, and one that is not answered in ``PAINT_SECONDS`` with that said.
        """

        clock = self.lesson.page_clock
        if clock is None:
            return
        seconds = round(self.clock() * FPS) / FPS
        send = self.film.cdp.send(
            "Runtime.evaluate",
            {"expression": _clock_call(clock, seconds), "awaitPromise": True, "returnByValue": True},
        )
        try:
            answer = await asyncio.wait_for(send, PAINT_SECONDS)
        except PlaywrightError:
            return
        except TimeoutError:
            raise RuntimeError(
                f"The page did not answer its clock, {clock}, in {PAINT_SECONDS:g} s of asking at {seconds:g} s."
            ) from None
        problem = answer.get("exceptionDetails")
        if problem:
            said = (problem.get("exception") or {}).get("description") or problem.get("text") or "an error"
            raise RuntimeError(f"The page's clock, {clock}, failed at {seconds:g} s: {said[:400]}")

    async def _frame(self, number: int) -> None:
        """Before frame ``number`` is painted: the video starts, if it is to, with this frame; the page is
        drawn at its time, if it has a clock; the pointer's next point on its way, and where the camera looks.

        Run by the film before every frame, so a pointer moves a point a frame and a camera a step a
        frame, however long the steps around them take. It talks to the page over the film's own
        connection, which waits for no page to load, so a frame is never held up by one. The page is
        drawn first, so what the camera reads of it, its scroll, is as the frame will show it.
        """

        if self._starting:
            self._starting = False
            self._start()
        if self._clocked:
            await self._draw_page()
        point = None
        if self._reaching is not None:
            points, first = self._reaching
            index = number - first - 1
            if 0 <= index < len(points):
                point = points[index]
        view = self._view_at(number)
        if point is None and view == WHOLE and self._drawn_for == WHOLE:
            self.film.clip = None
            return
        script = (
            "(() => { const demo = window.__demo; if (!demo) return null;"
            + (f" demo.point({point[0]}, {point[1]});" if point else "")
            + f" return demo.camera({view.x}, {view.y}, {view.scale}); }})()"
        )
        try:
            # A page between documents can leave the call unanswered until a frame is painted, which
            # this call is holding up: that frame is painted whole instead.
            answer = await asyncio.wait_for(
                self.film.cdp.send("Runtime.evaluate", {"expression": script, "returnByValue": True}), HOOK_WAIT
            )
            scroll = answer.get("result", {}).get("value")
        except (PlaywrightError, TimeoutError):
            scroll = None
        self._drawn_for = view if scroll is not None else None
        if view == WHOLE or scroll is None:
            self.film.clip = None
        else:
            left, top = scroll
            self.film.clip = {"x": view.x + left, "y": view.y + top, "width": view.width, "height": view.height}

    def _view_at(self, number: int) -> View:
        """Where the camera looks in frame ``number``: still, or part of the way through a move."""

        if self._move is not None:
            start, end, first, frames = self._move
            if number >= first + frames:
                self._view, self._move = end, None
            else:
                return camera.between(start, end, (number - first) / frames)
        return self._view

    async def _look(self, view: View, *, wait: bool = False) -> None:
        """Move the camera to ``view`` over ``camera.MOVE_SECONDS``, from wherever it is; ``wait`` for it to get there."""

        first = self.film.hooked
        now = self._view_at(first + 1)
        if now == view and self._move is None:
            return
        frames = camera.frames_for(camera.MOVE_SECONDS, FPS)
        self._move = (now, view, first, frames)
        if wait:
            await self.film.until(first + frames)

    def _cut(self, view: View) -> None:
        """Show ``view`` from the next frame, with no move: a page that changed, a card, the terminal."""

        self._view, self._move = view, None

    def _screen(self) -> dict[str, Any]:
        """What is on screen, as ``overlay.js`` draws it: the label, the caption, the card, and the pointer."""

        card = None if self._card is None else dict(self._card)
        return {
            "label": self.label,
            "corner": self.lesson.label_corner,
            "caption": self._caption if self.captions_drawn else None,
            "card": card,
            "at": list(self.mouse),
        }

    async def _on_page(self, expression: str, arg: Callable[[], Any] = lambda: None) -> None:
        """Evaluate ``expression`` with ``arg()`` on the page as it is now.

        A page load can cut it off: a click that went to another page, or a redirect, replaces the
        document it was sent to while it runs. Then it is made again, ``arg()`` read afresh, on the
        document that replaced it, up to ``DRAW_ATTEMPTS`` in a row; anything else fails each time,
        and the last failure is raised.
        """

        for attempt in range(1, DRAW_ATTEMPTS + 1):
            try:
                await self.page.evaluate(expression, arg())
                return
            except PlaywrightError:
                if attempt == DRAW_ATTEMPTS or self.page.is_closed():
                    raise

    async def _carry(self) -> None:
        """Hand what is on screen to the next document the page loads, to draw before its first frame.

        A script of the page's own, which runs as each new document starts, after the overlay's and
        before the page's scripts, in the page itself and not the frames in it; it is replaced each
        time what is on screen changes.
        """

        async with self._carrying:
            script = f"window === window.top && window.__demo && window.__demo.show({json.dumps(self._screen())});"
            carried = await self.page.add_init_script(script=script)
            if self._uncarry is not None:
                await self._uncarry()
            self._uncarry = carried.close

    async def _show(self) -> None:
        """Draw what is on screen on the page as it is now, and on the next page from its first frame."""

        await self._carry()
        await self._on_page("screen => window.__demo.show(screen)", self._screen)

    def _went(self, frame: Frame) -> None:
        """A page the lesson went to, as it starts to load: draw on it what the last page had.

        The next document drew what was on screen as it started (``_carry``), but a step that ran
        while it loaded may have changed that, so it is drawn again now.
        """

        if frame.parent_frame is not None:
            return
        # A new page is a cut: it starts on the whole screen, whatever the last one was zoomed to.
        self._cut(WHOLE)
        drawing = asyncio.ensure_future(self._show_quietly())
        self._drawing.add(drawing)
        drawing.add_done_callback(self._drawing.discard)

    async def _show_quietly(self) -> None:
        # A page that is gone before it is drawn needs drawing no more: the one that replaced it is
        # drawn in its turn. A page that cannot be drawn on fails the next step that draws.
        with contextlib.suppress(PlaywrightError):
            await self._on_page("screen => window.__demo.show(screen)", self._screen)

    async def _drawn(self) -> None:
        """Wait for the pages the lesson went to to be drawn."""

        await asyncio.gather(*self._drawing, return_exceptions=True)

    async def card(self, spec: Mapping[str, Any] | None, hold_ms: float = 0) -> None:
        """A title card over the page, with the product's mark unless ``spec`` names one; ``None`` lifts it.

        ``spec`` holds a ``kicker``, ``title`` and ``sub``, and may hold ``points``: a short list drawn
        under them, numbered, or ticked with ``checks``. ``"mark": ""`` draws the card with no mark.
        ``picture`` names one of ``Lesson.pictures`` to draw beside the words; the card is up, with its
        picture ready to paint, before this returns.
        """

        if spec is not None and self.lesson.mark is not None and "mark" not in spec:
            spec = {**spec, "mark": self.lesson.mark.url}
        picture = spec.get("picture") if spec is not None else None
        if spec is not None and picture:
            spec = {**spec, "picture": self._picture(picture)}
        if spec is not None:
            self._cut(WHOLE)
        self._card = spec
        await self._show()
        if picture:
            await self._pictured(picture)
        await self.sleep(hold_ms)

    def _picture(self, name: str) -> str:
        """The picture ``Lesson.pictures`` holds by ``name``, as the ``data:`` address a card draws it from."""

        if name not in self._pictures:
            self._pictures[name] = picture_address(self.lesson, name)
        return self._pictures[name]

    async def _pictured(self, name: str) -> None:
        """Wait until the card's picture is ready to paint, and stop the lesson if the page cannot draw it.

        A page load can cut the question off, as it can a drawing (``_on_page``); the page that
        replaced it has the card, and is asked in its turn.
        """

        for attempt in range(1, DRAW_ATTEMPTS + 1):
            try:
                drawn = await self.page.evaluate("() => window.__demo.pictured()")
                break
            except PlaywrightError:
                if attempt == DRAW_ATTEMPTS or self.page.is_closed():
                    raise
        if not drawn:
            raise RuntimeError(
                f"The card's picture {name!r} ({self.lesson.pictures[name]}) was not drawn on {self.page.url}: "
                "a picture reaches the page as a data: address, so its Content-Security-Policy has to allow "
                "img-src data:, and the file has to be the picture its suffix says."
            )

    async def tell(
        self, spec: Mapping[str, Any], key: str, extra_ms: float = 0, at: Sequence[float | str] = ()
    ) -> None:
        """A card whose points come up one at a time while ``key`` is spoken over it, as a list is read out.

        The first point is up as the line starts, and each next one where ``at`` says (by default, an
        equal share of the line apart), so a line that names the points in order shows each as it is
        said. An entry of ``at`` is a share of the line, or a phrase of its written words: the point is
        up as the phrase's first word is said, by the voice's own word times. With no voice (a rehearsal,
        or an unspoken line) every point is up at once.
        """

        points = list(spec.get("points") or [])
        clip = self.clips.get(key)
        if clip is None or len(points) < 2:
            await self.card(spec)
            await self.voice(key, extra_ms)
            return
        shares = [
            clip.at(where) / clip.seconds if isinstance(where, str) else where
            for where in (list(at) or [index / len(points) for index in range(len(points))])
        ]
        if len(shares) != len(points):
            raise ValueError(f"tell({key!r}): {len(points)} points, but {len(shares)} shares of the line in at")
        await self._voice_free()
        start = self.clock() + VOICE_LEAD
        text = self.lesson.narration[key]["text"]
        self.spoken_only.append(timeline.Cue(start, start + clip.seconds + 0.3, text, said(text, clip, start)))
        length = self._speak(clip)
        shown = 0.0
        for count, share in enumerate(shares, start=1):
            moment = VOICE_LEAD + share * clip.seconds
            if moment > shown:
                await self._wait(moment - shown)
                shown = moment
            await self.card({**spec, "points": points[:count]})
        await self._wait(max(0.0, length - shown))
        await self.sleep(extra_ms)

    async def chapter(self, title: str | None) -> None:
        """The label on screen, and a chapter of the video from here on.

        With ``Lesson.label_seconds``, the label comes down that long after, on whatever page the
        lesson is on by then, unless the next chapter has started.
        """

        if title:
            self.marks.append(timeline.Mark(self.clock(), title))
        self.label = title
        await self._show()
        if self._label_down is not None:
            self._label_down.cancel()
            self._label_down = None
        if title and self.lesson.label_seconds:
            self._label_down = asyncio.ensure_future(self._label_after(title, self.lesson.label_seconds))

    async def _label_after(self, title: str, seconds: float) -> None:
        """Take the label ``title`` down after ``seconds``, from this page and every page after.

        In seconds of film, in a rehearsal too: no step waits for it.
        """

        await self.film.seconds(seconds)
        if self.label != title:
            return
        self.label = None
        # As for a page drawn as it loads: a page that cannot be drawn on fails the next step that draws.
        with contextlib.suppress(PlaywrightError):
            await self._show()

    async def _voice_free(self) -> None:
        """Never two voices at once: a line waits for the one before it, and a breath after."""

        busy = self.voice_until - self.clock()
        if busy > 0:
            await self._wait(busy + VOICE_GAP)

    def _speak(self, clip: narrate.Clip) -> float:
        """Start a clip now; how long to wait for it, and the breath after."""

        self.spoken.append((self.clock() + VOICE_LEAD, clip.file))
        self.voice_until = self.clock() + VOICE_LEAD + clip.seconds
        self.voiced.append((self.clock() + VOICE_LEAD, self.voice_until))
        return VOICE_LEAD + clip.seconds + VOICE_GAP

    def _close_caption(self) -> None:
        if self.captions and self.captions[-1].end is None:
            self.captions[-1].end = self.clock()

    async def say(self, key_or_text: str, hold_ms: float | None = None) -> None:
        """A caption, by its narration key or as text.

        Spoken, it is held as long as its voice; unspoken, long enough to read, about 60 ms a
        character and never under 2.4 s. A shorter ``hold_ms`` lets the voice run on under
        the steps that follow.
        """

        line = self.lesson.narration.get(key_or_text)
        text = line["text"] if line else key_or_text
        clip = self.clips.get(key_or_text) if line else None
        if clip:
            await self._voice_free()
        self._close_caption()
        caption = _Caption(self.clock(), text)
        if clip:
            caption.words = said(text, clip, self.clock() + VOICE_LEAD)
        self.captions.append(caption)
        self._caption = text
        await self._show()
        natural = self._speak(clip) if clip else timeline.reading_seconds(text)
        if clip:
            caption.spoken = natural
        await self._wait(natural if hold_ms is None else hold_ms / 1000)

    async def voice(self, key: str, extra_ms: float = 0) -> None:
        """A line spoken over a card, with no caption on screen; the captions file still has it."""

        clip = self.clips.get(key)
        if clip:
            await self._voice_free()
            start = self.clock() + VOICE_LEAD
            text = self.lesson.narration[key]["text"]
            self.spoken_only.append(timeline.Cue(start, start + clip.seconds + 0.3, text, said(text, clip, start)))
            await self._wait(self._speak(clip))
        await self.sleep(extra_ms)

    async def quiet(self) -> None:
        self._close_caption()
        self._caption = None
        await self._show()

    async def _scroll_to(self, locator: Locator, pause_ms: float) -> FloatRect | None:
        """Scroll smoothly until ``locator`` is in the middle of the page, unless it is in view
        already (``IN_VIEW``); its box once it is still.

        A smooth scroll takes longer the further it goes, so once ``pause_ms`` has passed, its box
        is read every ``SETTLE_POLL`` until two reads in a row agree, and at most until
        ``SETTLE_CAP`` after the scroll began: a short scroll is over by the pause, and the pointer
        goes to where a long one ends, not to where the element was on its way there. An element in
        view is not scrolled to: the page would move under the pointer for nothing, and a control
        in a sticky top bar would scroll the page under the bar.
        """

        if not await locator.evaluate(IN_VIEW, self.lesson.screen.band):
            await locator.evaluate("el => el.scrollIntoView({ block: 'center', behavior: 'smooth' })")
        # The page's time, which a cut leaves running: frames painted, not the video's seconds.
        until = self.film.count + round(SETTLE_CAP * FPS)
        await self.sleep(pause_ms - SETTLE_POLL * 1000)
        box = await locator.bounding_box()
        while True:
            await self.film.seconds(SETTLE_POLL)
            then, box = box, await locator.bounding_box()
            if _held(then, box) or self.film.count >= until:
                return box

    async def spot(self, locator: Locator | None, padding: float = 8, zoom: float | None = None) -> None:
        """Dim the page around ``locator``, scrolled into view; ``None`` lifts the spotlight.

        A spotlight already up on another element is taken down before the page scrolls to one out
        of view, rather than trailing its element off the screen and sliding across to the new one;
        the new one comes up where it lands. With ``Lesson.zoom``, or ``zoom`` for this one, the
        camera moves in on it (``camera.framing``), and it moves back out when the spotlight lifts
        or the page has to scroll to the next: on the landscape screen, the only one it zooms on.
        """

        if zoom is not None and zoom > 1 and not self.lesson.screen.landscape:
            raise ValueError("The camera zooms on the landscape screen only: spot() takes no zoom on this one.")
        if locator is None:
            await self._on_page("() => window.__demo.spot(null)")
            await self._look(WHOLE)
            return
        if not await locator.evaluate(IN_VIEW, self.lesson.screen.band):
            await self._look(WHOLE, wait=True)
            if await self.page.evaluate("() => window.__demo.spot(null)"):
                await self.sleep(SPOT_FADE * 1000)
        box = await self._scroll_to(locator, 550)
        await locator.evaluate("(el, padding) => window.__demo.spot(el, padding)", padding)
        most = self.lesson.zoom if zoom is None else zoom
        if box is not None and most > 1:
            framed = (box["x"] - padding, box["y"] - padding, box["width"] + 2 * padding, box["height"] + 2 * padding)
            await self._look(camera.framing(framed, most, band=self.lesson.screen.band))
        await self.sleep(450)

    async def _transitioned(self) -> None:
        """Wait out a view transition the page is in, as a person does: until it ends, the page takes
        no clicks (it hit-tests as ``<html>``). One still running after ``TRANSITION_FRAMES`` is skipped."""

        for _ in range(TRANSITION_FRAMES):
            if not await self.page.evaluate("() => !!(window.__demo && window.__demo.transitioning())"):
                return
            await self.film.frames(1)
        await self.page.evaluate("() => window.__demo && window.__demo.skipTransition()")

    async def glide(self, locator: Locator) -> None:
        """Move the cursor to the middle of ``locator`` as a hand would, not in one jump, once the
        page has stopped scrolling to it, and once a view transition the page is in is over."""

        await self._transitioned()
        if not await locator.evaluate(IN_VIEW, self.lesson.screen.band):
            # The page is about to scroll under the camera: back out to the whole screen first.
            await self._look(WHOLE, wait=True)
        box = await self._scroll_to(locator, 450)
        if box is None:
            raise RuntimeError(f"{locator} is not on the page")
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        if not self._view_at(self.film.hooked + 1).holds(x, y, margin=24):
            await self._look(WHOLE, wait=True)
        await self._reach((x, y))
        # A click here may go to another page, which draws the pointer here from its first frame.
        await self._carry()
        await self.sleep(220)

    async def _reach(self, end: tuple[float, float]) -> None:
        """Move the pointer to ``end`` along ``camera.path``, a point a frame, then the mouse itself.

        The points are drawn by the overlay, frame by frame (``_frame``); the page sees one mouse
        move, at the end, so a menu that opens on hover does not flicker open on the pointer's way.
        """

        points = camera.path(self.mouse, end, FPS)
        # The first point is drawn in the first frame whose drawing has not begun.
        first = self.film.hooked
        self._reaching = (points, first)
        try:
            await self.film.until(first + len(points))
        finally:
            self._reaching = None
        await self.page.mouse.move(*end)
        self.mouse = end

    async def click(self, locator: Locator) -> None:
        """Glide to ``locator`` and click it, where it is when the mouse goes down.

        A page can move an element while the pointer is on its way to it (a banner coming in
        above it, a list laid out again), and a press at the middle it had when the pointer set
        off lands on whatever is there now. So its box is read again before the press, and the
        pointer goes on to its middle first if it moved, as a hand corrects its aim.
        """

        await self.glide(locator)
        box = await locator.bounding_box()
        if box is not None:
            aim = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            if math.dist(aim, self.mouse) > AIM:
                if not self._view_at(self.film.hooked + 1).holds(*aim, margin=24):
                    await self._look(WHOLE, wait=True)
                await self._reach(aim)
                await self.sleep(120)
        self.clicks.append(self.clock())
        await self.page.mouse.down()
        await self.sleep(70)
        await self.page.mouse.up()
        await self.sleep(350)

    async def arrive(self, url: str | Pattern[str] | Callable[[str], bool]) -> None:
        """Wait for the page a step went to, loaded, with what was on screen drawn on it.

        ``url`` is where the step goes, as Playwright's ``wait_for_url`` takes it: the address, a
        glob such as ``"**/checkout/done"``, a regular expression, or a function of the address.
        Every page the lesson goes to is drawn as it loads, whether a lesson arrives there or not;
        this is for the step after, so it does not start on the page before.
        """

        await self.page.wait_for_url(url)
        await self._show()

    @contextlib.asynccontextmanager
    async def cut(self) -> AsyncIterator[None]:
        """Leave out of the video what the steps inside take, as an edit cuts a wait: a payment
        processing, a page that takes its time.

        The page's time runs on, and the video goes from the frame before to the frame after, its
        captions, voice and clicks where they were. A line said inside goes on under the frame after;
        hold none there.
        """

        self.film.cutting = True
        try:
            yield
        finally:
            self.film.cutting = False

    async def thumbnail(self) -> None:
        """Choose the frame on screen now as the YouTube thumbnail's picture (``Lesson.thumbnail``).

        Only a recording whose frames hold no caption takes it: the YouTube cut, or the lesson's own
        recording where the lesson draws none (``Lesson.captions_drawn``). A rehearsal, and a recording
        that draws its captions, take none. Where the camera has moved in on a spotlight, the picture is
        that view.
        """

        if self.rehearsal or self.captions_drawn or not self.film.rolling:
            return
        # The frame after this one shows what the step before drew.
        await self.film.frames(2)
        if self.film.last_file is not None:
            still(self.film.last_file, self.work / THUMBNAIL_SHOT)

    async def terminal(self, title: str = "Terminal", where: str = "~") -> None:
        """Leave the app's page for the terminal, where shell() runs commands, and put the pointer away."""

        self.where = where
        # Whole before the page changes: a zoomed frame's screenshot cannot be taken of a page going away.
        self._cut(WHOLE)
        await self.film.frames(1)
        await self.page.goto(self.terminal_url)
        await self.page.wait_for_function("() => window.__term && window.__demo && window.__demo.ready()")
        await self.page.evaluate(
            "([title, where]) => { window.__term.title(title); window.__term.prompt(where);"
            " window.__demo.pointer(false); }",
            [title, where],
        )
        await self._show()

    async def shell(self, command: str, delay_ms: float = 45) -> int:
        """Type a command at the prompt, run it for real in a shell of its own, and show what it prints as it prints it.

        It runs in the work folder, with the app's environment and the lesson's stand-in commands on
        the PATH. Its exit status is returned.
        """

        await self.page.evaluate("([text, delay]) => window.__term.type(text, delay)", [command, delay_ms])
        await self.sleep(400)
        await self.page.evaluate("() => window.__term.enter()")
        process = await asyncio.create_subprocess_shell(
            command,
            cwd=self.work,
            env=dict(self.shell_env),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        if process.stdout is not None:
            while line := await process.stdout.readline():
                await self.page.evaluate(
                    "text => window.__term.write(text)", line.decode("utf-8", "replace").rstrip("\n")
                )
        status = await process.wait()
        await self.page.evaluate("where => window.__term.prompt(where)", self.where)
        return status

    async def type(self, locator: Locator, text: str, delay_ms: float = 28) -> None:
        """Type as a person does. A new line is Shift+Enter, since Enter often sends."""

        await locator.focus()
        each = max(1, round(delay_ms / 1000 * FPS))
        first, typed = self.film.count, 0
        for index, line in enumerate(text.split("\n")):
            for key in (["Shift+Enter"] if index else []) + list(line):
                if key == "Shift+Enter":
                    await self.page.keyboard.press(key)
                else:
                    await self.page.keyboard.type(key)
                typed += 1
                self.keys.append(self.clock())
                await self.film.until(first + typed * each)

    async def paste(self, locator: Locator, text: str) -> None:
        """Put ``text`` in at once, as a paste does: for words too long to watch being typed.

        The page hears it as typing (an ``input`` event), so a form that saves or counts as you type
        does so; a new line is a new line, in a box that keeps one.
        """

        await locator.focus()
        await self.page.keyboard.insert_text(text)
        await self.sleep(300)


async def set_screen(film: Film, screen: Screen) -> None:
    """Give the page ``screen``: its size in CSS pixels, at the browser's own scale.

    The headless shell opens every page in a window of the same size, whatever ``--window-size``
    says, so the page's screen is set on the page itself. ``deviceScaleFactor`` 0 keeps the scale
    the browser paints at, which an emulated one would not: frames would be painted at CSS pixels.
    A page is laid out for the screen's width, as a phone's narrow screen lays out one written for
    it. It is not a phone in Chromium's device mode, where a page wider than the screen widens the
    viewport the overlay is drawn in and takes the captions off the screen.
    """

    await film.cdp.send(
        "Emulation.setDeviceMetricsOverride",
        {
            "width": screen.width,
            "height": screen.height,
            "deviceScaleFactor": 0,
            "mobile": False,
            "screenWidth": screen.width,
            "screenHeight": screen.height,
        },
    )


@contextlib.asynccontextmanager
async def _staged(
    lesson: Lesson,
    out: Path,
    work: Path,
    chromium: str | None,
    clips: Mapping[str, narrate.Clip],
    *,
    frames: Path | None = None,
    rehearsal: bool = False,
    captions_drawn: bool = True,
) -> AsyncIterator[Studio]:
    """The lesson's app started, its page open in Chromium's headless shell under the overlay, the
    film painting its frames (into ``frames`` once it rolls, if given), the lesson's setup run on it,
    and the studio that drives it.

    A step that fails, in the setup or in what the caller runs, keeps the page as ``failure.png`` in
    ``out``; one an earlier run left there is removed first.
    """

    failure = out / "failure.png"
    failure.unlink(missing_ok=True)
    screen = lesson.screen
    served = {"/": HERE / "terminal.html", "/thumbnail": HERE / "thumbnail.html", "/shot.jpg": work / THUMBNAIL_SHOT}
    if lesson.mark is not None and lesson.mark.url.startswith("/"):
        served[lesson.mark.url] = lesson.mark.file
    running: Running = lesson.app.start(work, apps.environment(work, lesson.commands))
    files = ThreadingHTTPServer(("127.0.0.1", 0), _files(served))
    threading.Thread(target=files.serve_forever, daemon=True).start()
    try:
        async with async_playwright() as playwright:
            # The scale is the browser's own, not an emulated one: only then are frames painted at
            # device pixels (1920x1080, or 2560x1440 for the YouTube cut) rather than CSS pixels (1280x720).
            browser = await playwright.chromium.launch(
                executable_path=chromium, args=[*FLAGS, f"--force-device-scale-factor={screen.scale:g}"]
            )
            context = await browser.new_context(viewport=None, color_scheme=lesson.color_scheme)
            if not lesson.pointer:
                # Said before the overlay's own script, which runs after it in every document and frame,
                # so none draws a pointer even for the frame it starts in.
                await context.add_init_script(script=f"window.__demoOptions = {json.dumps({'pointer': False})};")
            # Pageant's own faces, in every document before its first frame, ahead of the overlay that names them.
            await context.add_init_script(script=typeface.script())
            await context.add_init_script(path=HERE / "overlay.js")
            page = await context.new_page()
            page.set_default_timeout(WAIT_SECONDS * 1000)
            # The film paints from before the first page loads: a page loads only as frames are painted.
            film = Film(await context.new_cdp_session(page), frames, screen=screen)
            await set_screen(film, screen)
            # A caption is drawn into the picture unless the YouTube cut leaves it out, or the lesson does.
            studio = Studio(
                page,
                lesson,
                clips,
                work,
                film,
                rehearsal=rehearsal,
                captions_drawn=captions_drawn and lesson.captions_drawn,
            )
            film.before = studio._frame
            studio.terminal_url = f"http://127.0.0.1:{files.server_address[1]}/"
            studio.shell_env = {**running.env, "PYTHONUNBUFFERED": "1", "TERM": "xterm-256color"}
            try:
                await film.start()
                await page.goto(running.address)
                await page.wait_for_function("() => window.__demo && window.__demo.ready()")
                if running.ready:
                    await page.locator(running.ready).wait_for(state="visible")
                if lesson.setup is not None:
                    await lesson.setup(studio)
                    # Setup is not part of the video: nothing it did is on its timeline.
                    studio.captions.clear()
                    studio.clicks.clear()
                    studio.keys.clear()
                    studio.marks.clear()
                    studio.spoken.clear()
                    studio.spoken_only.clear()
                yield studio
            except Exception:
                # The page as the step that failed left it, painted by the film (Chromium's own screenshot
                # can wait for ever on a page with nothing moving), unless the film has stopped too.
                with contextlib.suppress(Exception):
                    picture = await asyncio.wait_for(film.picture(), 30)
                    if picture:
                        failure.write_bytes(picture)
                raise
            finally:
                if studio._label_down is not None:
                    # A label still to come down when the lesson ends comes down with the page.
                    studio._label_down.cancel()
                    await asyncio.gather(studio._label_down, return_exceptions=True)
                await studio._drawn()
                # A failure of the film's own fails the step that waited on it, which is what is raised.
                with contextlib.suppress(Exception):
                    await film.stop()
                await context.close()
                await browser.close()
    finally:
        files.shutdown()
        running.stop()


def picture_address(lesson: Lesson, name: str) -> str:
    """The picture ``lesson.pictures`` holds by ``name``, as a ``data:`` address: how a card and the
    thumbnail are handed it, whatever the app serves."""

    file = lesson.pictures.get(name)
    if file is None:
        held = ", ".join(repr(known) for known in sorted(lesson.pictures)) or "none"
        raise ValueError(f"A card names the picture {name!r}; Lesson.pictures holds {held}.")
    return data_address(Path(file))


def data_address(file: Path) -> str:
    """A picture's file as a ``data:`` address, of the type its suffix names (``PICTURE_TYPES``)."""

    kind = PICTURE_TYPES[file.suffix.lower()]
    return f"data:{kind};base64,{base64.b64encode(file.read_bytes()).decode('ascii')}"


async def _open(studio: Studio) -> None:
    """The lesson's first moments, before its video starts: the pointer put in the middle of the screen and
    the title card up for the next 0.7 s, each unless the lesson does without it (``Lesson.pointer``,
    ``Lesson.title_card``). A page with no pointer sees no mouse until a step moves it."""

    lesson = studio.lesson
    if lesson.pointer:
        await studio.page.mouse.move(*studio.mouse)
    if lesson.title_card:
        await studio.card(lesson.title, 700)


def _headline(lesson: Lesson) -> str:
    """What the video is called in its file and its report: the title card's kicker and title with a colon
    between, or whichever of them the lesson gave, since a film with no card may have no kicker."""

    return ": ".join(part for part in (lesson.title.get("kicker"), lesson.title.get("title")) if part)


def _has_sound(lesson: Lesson, *, ticks: bool = False) -> bool:
    """Whether the lesson's video has sound: lines to speak, a click or a key typed to hear (``ticks``), or
    music of its own. A lesson with none of it, and the bed it has unless it says, has none, as it always
    had; ``None`` is no music, and a lesson's clicks and typing are heard without it."""

    return bool(lesson.narration) or ticks or (lesson.music is not None and lesson.music is not music.compose)


def _speaker(lesson: Lesson) -> narrate.Speaker:
    """The voice a lesson is spoken in: its own object, or Kokoro's voice or blend in its language."""

    if isinstance(lesson.voice, str | Mapping):
        return narrate.Voice(lesson.voice, speed=lesson.speed, lang=lesson.language)
    return lesson.voice


async def _capture(
    lesson: Lesson, out: Path, work: Path, chromium: str | None, *, captions_drawn: bool = True
) -> tuple[Studio, float]:
    """Record the lesson's frames into its work folder, and its poster into its folder ``out``; the
    studio's log of it, and how long the video is, in seconds."""

    clips = (
        narrate.speak(lesson.narration, _speaker(lesson), lesson.pronounce, speed=lesson.speed)
        if lesson.narration
        else {}
    )
    frames = work / "frames"
    frames.mkdir()
    async with _staged(lesson, out, work, chromium, clips, frames=frames, captions_drawn=captions_drawn) as studio:
        film = studio.film
        await _open(studio)
        await studio._begin()
        # The poster is the first frame the film keeps: the title card, where the lesson opens on one.
        if film.last_file is None:
            raise RuntimeError("The film kept no first frame, so there is no poster.")
        still(film.last_file, out / bundle.COVER)
        await lesson.run(studio)
        await studio.quiet()
        await film.seconds(max(0.4, studio.voice_until - studio.clock() + 0.4))
        film.rolling = False
        stopped = studio.clock()
        if lesson.thumbnail is not None and (work / THUMBNAIL_SHOT).is_file():
            await _thumbnail(studio, out)
    return studio, stopped


async def _thumbnail(studio: Studio, folder: Path) -> None:
    """Compose the lesson's YouTube thumbnail on Pageant's own page and keep it as ``thumbnail.jpg``.

    The film has stopped rolling, so nothing here reaches the video. What is on screen is cleared
    first: the end card and the pointer would otherwise be drawn again over the thumbnail's page.
    """

    lesson = studio.lesson
    words = dict(lesson.thumbnail or {})
    if not words.get("title"):
        raise ValueError("A lesson's thumbnail needs a title: Lesson(thumbnail={'title': ...}).")
    studio.label, studio._caption, studio._card = None, None, None
    studio._cut(WHOLE)
    await studio.film.frames(1)
    await studio.page.goto(studio.terminal_url + "thumbnail")
    await studio.page.wait_for_function("() => typeof window.thumbnail === 'function' && window.__demo")
    await studio.page.evaluate("() => window.__demo.pointer(false)")
    ready = await studio.page.evaluate(
        "(words) => window.thumbnail(words)",
        {
            "title": words["title"],
            "kicker": words.get("kicker", lesson.title.get("kicker", "")),
            "brand": words.get("brand", ""),
            "mark": lesson.mark.url if lesson.mark is not None else "",
            "shot": "/shot.jpg",
            "picture": picture_address(lesson, words["picture"]) if words.get("picture") else "",
        },
    )
    if words.get("picture") and not ready:
        raise RuntimeError(
            f"The thumbnail's picture {words['picture']!r} ({lesson.pictures[words['picture']]}) was not drawn: "
            "the file has to be the picture its suffix says."
        )
    picture = await studio.film.picture()
    if picture is None:
        raise RuntimeError("Chromium painted no picture of the thumbnail.")
    drawn = studio.work / "thumbnail.png"
    drawn.write_bytes(picture)
    keep_thumbnail(drawn, folder / bundle.THUMBNAIL)


def still(frame: Path, out: Path) -> None:
    """A JPEG of a kept frame, encoded from its PNG: the cover, and the frame a thumbnail is composed over."""

    mixdown.ffmpeg("-i", str(frame), "-frames:v", "1", "-q:v", "2", str(out))


def keep_thumbnail(drawn: Path, out: Path, most: int = THUMBNAIL_BYTES) -> None:
    """``drawn`` as the JPEG ``out``, at the best quality that keeps it within YouTube's ``most`` bytes."""

    for quality in range(2, 32):
        mixdown.ffmpeg("-i", str(drawn), "-q:v", str(quality), str(out))
        if out.stat().st_size <= most:
            return
    raise RuntimeError(f"The thumbnail is over {most:,} bytes at every quality: {out}.")


async def record(
    lesson: Lesson, out: Path, *, chromium: str | None = None, keep_work: bool = False, youtube: bool = False
) -> dict[str, Any]:
    """Record ``lesson`` into a folder of its own in ``out``, its bundle, and say what was made.

    ``youtube`` records its YouTube cut instead, into ``out/youtube/<folder>/``
    (``bundle.YOUTUBE_CUT``): the same lesson with no caption drawn into the picture, since YouTube
    shows the ``captions.vtt`` written beside it, which a viewer can turn off or have translated; and
    at 2560x1440 (``camera.YOUTUBE``), the same page laid out the same but painted at 2, as YouTube
    serves 1440p in a codec that keeps small text. The lesson's own recording, whose captions are part
    of the picture, is what a learning site plays, at 1920x1080.
    A lesson on a phone's screen has no YouTube cut: a vertical video is watched with its captions
    in the picture.

    A film that is not a tutorial says so in its lesson: it may open with no title card, draw no pointer
    and no captions, play music of its own, duck it less, speak in a blend of voices, and have its page
    drawn frame by frame by a clock of its own (``Lesson``). A lesson with none of it records as it always did.
    """

    if youtube and lesson.screen.upright:
        raise ValueError(
            "A lesson on a phone's screen keeps its captions in the picture, as a vertical video is watched: "
            "its own recording is the one to upload."
        )
    if isinstance(lesson.music, str | os.PathLike) and not Path(lesson.music).is_file():
        raise FileNotFoundError(f"There is no file for the lesson's music at {lesson.music}.")
    if youtube:
        lesson = replace(lesson, screen=camera.YOUTUBE)
    folder = out / bundle.YOUTUBE_CUT / lesson.slug if youtube else out / lesson.slug
    folder.mkdir(parents=True, exist_ok=True)
    # A thumbnail an earlier take left there is not this one's.
    (folder / bundle.THUMBNAIL).unlink(missing_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"{lesson.slug}-", dir=out))
    studio, stopped = await _capture(lesson, folder, work, chromium, captions_drawn=not youtube)
    shots = studio.film.shots
    if not shots:
        raise RuntimeError("The film kept no frames, so there is nothing to encode.")

    # The film's clock is the video's: each kept frame is 1/FPS of a second, and the studio's times
    # are counted from the first of them.
    seconds = sum(shot.frames for shot in shots) / FPS
    # Every frame of the video is the frame the film kept for it: the list names a file for each frame and
    # is read at FPS (``film.concat``).
    (work / "frames.txt").write_text(concat(shots), encoding="utf-8")
    mp4 = folder / bundle.VIDEO
    sound = _has_sound(lesson, ticks=bool(studio.clicks or studio.keys))
    # Where the recording plays decides its level, unless the lesson chose one (``loudness.target``).
    level = loudness.target(lesson.loudness, youtube=youtube, upright=lesson.screen.upright)
    picture = work / "picture.mp4" if sound else mp4
    width, height = lesson.screen.frame
    mixdown.ffmpeg(
        *("-r", str(FPS)),
        *("-f", "concat", "-safe", "0", "-i", str(work / "frames.txt")),
        # A zoomed frame is taken a few pixels larger than the frame (``film.SPARE``): its top-left is the frame.
        *("-vf", f"crop={width}:{height}:0:0,{PICTURE_FILTER}", "-fps_mode", "cfr", "-r", str(FPS)),
        *(*ENCODER, "-movflags", "+faststart", str(picture)),
    )
    bed = None
    if sound:
        bed = mixdown.mix(
            list(studio.spoken),
            list(studio.clicks),
            seconds,
            picture,
            mp4,
            work,
            level,
            music=lesson.music.named(lesson.slug) if isinstance(lesson.music, music.Seeded) else lesson.music,
            duck=lesson.duck,
            level=lesson.music_level,
            keys=list(studio.keys),
            voiced=list(studio.voiced),
        )

    captions = [
        timeline.Cue(caption.start, stopped if caption.end is None else caption.end, caption.text, caption.words)
        for caption in studio.captions
    ]
    captions += list(studio.spoken_only)
    # Cut to the phrase, a cue at most two lines of 42 characters (``timeline.phrases``).
    captions = [phrase for cue in captions for phrase in timeline.phrases(cue)]
    (folder / bundle.CAPTIONS).write_text(timeline.webvtt(captions), encoding="utf-8")

    parts = timeline.chapters(list(studio.marks), seconds)
    chaptered: tuple[str, ...] = ()
    if parts:
        (folder / bundle.CHAPTERS).write_text(timeline.webvtt(parts), encoding="utf-8")
        (folder / bundle.YOUTUBE_CHAPTERS).write_text(timeline.youtube_chapters(parts), encoding="utf-8")
        metadata = work / "chapters.ffmeta"
        metadata.write_text(timeline.ffmetadata(_headline(lesson), parts), "utf-8")
        chaptered = ("-i", str(metadata), "-map_metadata", "1", "-map_chapters", "1")
    # The voice's track is tagged with the lesson's language, chapters or none.
    language = ("-metadata:s:a:0", f"language={narrate.track_language(lesson.language)}") if lesson.narration else ()
    if chaptered or language:
        marked = work / "marked.mp4"
        mixdown.ffmpeg(
            *("-i", str(mp4), *chaptered[:2], "-map", "0", *chaptered[2:]),
            *("-c", "copy", *language, "-movflags", "+faststart", str(marked)),
        )
        marked.replace(mp4)
    lines = [
        report.Line(caption.start, stopped if caption.end is None else caption.end, caption.text, caption.spoken)
        for caption in studio.captions
    ]
    quality = report.build(
        seconds=seconds,
        fps=FPS,
        size=(width, height),
        lines=lines,
        voiced=studio.voiced,
        runs=[shot.frames for shot in shots],
        chapters=[(part.start, part.text) for part in parts],
        loudness=report.measure_loudness(mp4) if sound else None,
        target=level if sound else None,
        music=({"level": lesson.music_level, **bed._asdict()} if bed is not None else None),
        timed={key: clip.timed for key, clip in studio.clips.items()},
        encoding=report.measure_picture(mp4),
        cues=captions,
    )
    report.write(folder, quality, _headline(lesson))
    bundle.write_page(lesson.page, folder)
    if not keep_work:
        shutil.rmtree(work)
    return {
        "bundle": str(folder),
        "video": str(mp4),
        "seconds": round(seconds, 1),
        "frames": round(seconds * FPS),
        "captions": len(captions),
        "spoken": len(studio.spoken),
        "clicks": len(studio.clicks),
        "keys": len(studio.keys),
        "chapters": [f"{timeline.clock_time(part.start)} {part.text}" for part in parts],
        "report": str(folder / report.MARKDOWN),
        **({"thumbnail": str(folder / bundle.THUMBNAIL)} if (folder / bundle.THUMBNAIL).is_file() else {}),
        "to look at": quality["findings"],
    }


async def rehearse(
    lesson: Lesson, out: Path, *, chromium: str | None = None, keep_work: bool = False
) -> dict[str, Any]:
    """Run ``lesson`` as ``record`` does, as a rehearsal, and say what it went through.

    Its app starts, and its setup and its steps run on its page in Chromium as a recording's do, but
    nothing is spoken and no frame is kept, and no wait is longer than ``REHEARSAL_WAIT``: a caption
    held as long as it takes to read, a pause the lesson asks for, a pause after a click. A scroll is
    still waited for until it stops, and a pointer moves its whole way, as a recording's do. A step
    the app no longer has stops it as it stops a recording, with the page kept as ``failure.png`` in
    the lesson's folder in ``out``, and nothing else is written there.
    """

    folder = out / lesson.slug
    folder.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"{lesson.slug}-", dir=out))
    began = time.monotonic()
    async with _staged(lesson, folder, work, chromium, {}, rehearsal=True) as studio:
        await _open(studio)
        await studio._begin()
        await lesson.run(studio)
        await studio.quiet()
    if not keep_work:
        shutil.rmtree(work)
    return {
        "rehearsed": lesson.slug,
        "seconds": round(time.monotonic() - began, 1),
        "captions": len(studio.captions),
        "clicks": len(studio.clicks),
        "chapters": [mark.title for mark in studio.marks],
    }


__all__ = ["Lesson", "Mark", "Studio", "record", "rehearse"]
