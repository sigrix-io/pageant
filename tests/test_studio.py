"""The studio's steps in a real Chromium: a lesson that goes from page to page keeps what is on
screen, and a click after a long scroll lands where it aims.

Each document a page loads starts the overlay afresh, so a click that goes to another page (a link,
a form post, a server redirect) used to leave the next page with no chapter label, no caption and
the pointer drawn at the middle of the screen; and ``glide`` read where its target was 450 ms into a
smooth scroll, which a long one is still in, so the click went where the target had been. These
hold that neither happens, by running lessons through ``studio.rehearse``, the studio ``record``
uses with nothing spoken or filmed, against a small app of their own. They also hold the chapter
label to its corner and its seconds on every page, the spotlight to coming up where its element is
and to being down while the page scrolls to the next, a step to scrolling only to what is not in
view (a control in a sticky top bar is, and Chromium would scroll the page under the bar for it),
and a paste to one input; and the film (``film.py``): the page's time moving a frame at a time, on
a page on another site as well, which Chromium starts a renderer for with its own clock, a frame
from another site drawn by its page's renderer, the pointer drawn along its path a point a frame,
the camera framing a spotlight and coming back out, a still screen held in one file, a zoomed frame
taken whole, and a click while zoomed that goes to another page not stopping it; and a phone's
screen, filmed upright with the overlay laid out for it.

And a lesson that is not a tutorial: its options for the title card, the pointer and the captions,
each on its own and the default drawing all of them; the music, the duck and the blended voice a
recording hands to the mix and the voice; and the page clock, a page drawn by the video's time from 0
a frame at a time, through a cut, on a page whose function turns up late or that goes to a page with
none, and one whose function fails or never answers. The frames of a film drawn by its clock are read
back from the video (``SCRIPTED`` paints each one's number), and what the options do to a recording
is read from the files it writes.

They drive the browser, so they take the record extra and a Chromium: Playwright's own
(``playwright install chromium``) or the one ``PAGEANT_CHROMIUM`` names. Where either is missing
they are skipped, unless ``PAGEANT_STUDIO_TESTS=required``, as CI's studio job sets it. The
thumbnail's test, and the ones that record a lesson, take ffmpeg on the ``PATH`` too, which encodes
it as a recording does.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import wave
from collections.abc import Awaitable, Callable, Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from pageant import bundle, camera, loudness
from pageant.apps import Running

REQUIRED = os.environ.get("PAGEANT_STUDIO_TESTS") == "required"

try:
    import numpy as np
    from playwright.async_api import Error as PlaywrightError
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError
    from playwright.async_api import async_playwright

    # The film and the studio drive Chromium through Playwright, and the voice takes numpy: only the
    # record extra installs either.
    from pageant import film, mixdown, music, narrate, report, studio
    from pageant.studio import Lesson, Studio
except ModuleNotFoundError as missing:
    if REQUIRED:
        raise
    pytest.skip(f"the studio's tests take the record extra; {missing.name} is not installed", allow_module_level=True)

#: What the overlay shows, read from the page: what a frame painted now would have on it.
READ = """() => {
  const root = [...document.documentElement.children].find((el) => el.style.zIndex === "2147483000");
  if (!root) return null;
  const [, , screen, pointer] = root.children;
  const [caption, label, card] = screen.children;
  // The card is its picture and its column of words: the mark, the kicker, the title, the sub, the points.
  const [, words] = card.children;
  const seen = (el) => {
    const style = getComputedStyle(el);
    return style.opacity === "1" && style.visibility !== "hidden" && style.display !== "none";
  };
  return {
    label: seen(label) ? label.textContent : null,
    caption: seen(caption) ? caption.textContent : null,
    card: seen(card) ? words.children[2].textContent : null,
    pointer: seen(pointer) ? pointer.style.transform : null,
    fading: document.getAnimations().filter((a) => a.effect && root.contains(a.effect.target)).length,
  };
}"""
#: Waits until nothing the overlay shows is fading in or out.
STILL = f"() => ({READ})().fading === 0"
#: Waits until the page has kept what its first frame showed, which can be after its load event.
PAINTED = "() => window.firstFrame !== undefined"
#: A card's picture as the page drew it (``Lesson.pictures``): its address, whether it shows and is ready
#: to paint, and its box beside the box of the card's words.
CARD_PICTURE = """() => {
  const root = [...document.documentElement.children].find((el) => el.style.zIndex === "2147483000");
  const [figure, words] = root.children[2].children[2].children;
  const box = (el) => {
    const r = el.getBoundingClientRect();
    return { left: r.left, right: r.right, top: r.top, bottom: r.bottom };
  };
  return {
    src: figure.getAttribute("src"),
    shown: getComputedStyle(figure).display !== "none",
    ready: figure.complete && figure.naturalWidth > 0,
    figure: box(figure),
    words: box(words),
  };
}"""
#: A picture a lesson holds: a figure in the brand's blue, 100 by 120.
FIGURE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 120" width="100" height="120">'
    '<rect x="10" y="10" width="80" height="100" rx="20" fill="#3d4dff"/></svg>'
)
#: The thumbnail's picture of the lesson's own (``Lesson.pictures``), as its page drew it: how wide it
#: decoded, and whether it shows.
FIGURE = """() => {
  const el = document.querySelector(".figure");
  return el ? { width: el.naturalWidth, shown: getComputedStyle(el).display !== "none" } : null;
}"""

HOME = """<!doctype html>
<html><head><meta charset="utf-8"><title>Home</title>
<style>@keyframes drift { from { transform: translateX(0) } to { transform: translateX(100px) } }</style>
</head>
<body style="margin:0;font:16px/1.4 sans-serif">
  <header style="height:240px;padding:24px">
    <a id="to-b" href="/b">To page B</a>
    <a id="to-stalled" href="/stalled">To a page still loading its script</a>
    <a id="through" href="/redirect">Through a redirect</a>
    <a id="slow" href="/slow">To a slow page</a>
    <form method="post" action="/post"><button id="post">Post the form</button></form>
    <button id="hero" type="button" onclick="window.clicked = (window.clicked || 0) + 1">Start selling</button>
    <button id="drifting" type="button" style="animation:drift 1s linear infinite">Never still</button>
  </header>
  <div style="height:6000px"></div>
  <section style="padding:24px"><button id="far" type="button">Work out the earnings</button></section>
</body></html>
"""


def _other(title: str, head: str = "") -> str:
    """A page other than the first, which keeps what the overlay showed in its first frame, read just
    before that frame was painted."""

    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title>{head}</head>
<body style="margin:0;padding:24px;font:16px/1.4 sans-serif">
  <h1>{title}</h1><a id="home" href="/">Home</a>
  <script>requestAnimationFrame(() => {{ window.firstFrame = ({READ})(); window.scriptBefore = !!window.stalled; }});</script>
</body></html>
"""


#: A page under a top bar that sticks as it scrolls, as many apps have: a cart in the bar, a line
#: far down the page, and a box to paste into.
BAR = """<!doctype html>
<html><head><meta charset="utf-8"><title>Under a sticky bar</title></head>
<body style="margin:0;font:16px/1.4 sans-serif">
  <nav style="position:sticky;top:0;height:56px;background:#eee;z-index:5;display:flex;justify-content:flex-end">
    <button id="cart" type="button" style="margin:12px 24px">Cart</button>
  </nav>
  <div style="height:1500px"></div>
  <p id="line" style="margin:0 0 0 640px;width:240px;height:40px">A line far down the page</p>
  <div style="height:1500px"></div>
  <textarea id="notes" style="margin:24px" oninput="window.inputs = (window.inputs || 0) + 1"></textarea>
</body></html>
"""

#: A page for a phone's screen: a line far down it, to put where a test wants it.
PHONE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>On a phone</title></head>
<body style="margin:0;font:16px/1.4 sans-serif">
  <div style="height:1500px"></div>
  <p id="line" style="margin:0 24px;height:40px">A line far down the page</p>
  <div style="height:1500px"></div>
</body></html>
"""

#: Two buttons, one under the other, and a banner that comes in above them when the page is told to:
#: what the press lands on shows whether a click went where its button was by then.
SHIFTING = """<!doctype html>
<html><head><meta charset="utf-8"><title>A page that moves</title></head>
<body style="margin:0;padding:24px;font:16px/1.4 sans-serif">
  <div id="slot"></div>
  <button id="target" type="button" style="display:block;width:200px;height:36px;margin-top:240px"
    onclick="window.clicked = this.id">Sales</button>
  <button id="below" type="button" style="display:block;width:200px;height:36px;margin-top:4px"
    onclick="window.clicked = this.id">Payouts</button>
  <script>
    window.shiftIn = (ms) => setTimeout(() => {
      const banner = document.createElement("div");
      banner.style.height = "40px";
      document.getElementById("slot").append(banner);
    }, ms);
  </script>
</body></html>
"""

#: A page that opens a request its server never answers while the test runs, as a stream or a long poll does.
HANGING = """<!doctype html>
<html><head><meta charset="utf-8"><title>A page that keeps a request open</title></head>
<body style="margin:0;padding:24px;font:16px/1.4 sans-serif">
  <p>Listening.</p>
  <script>fetch("/never").catch(() => {}); window.asked = true;</script>
</body></html>
"""


#: A page that is drawn only by the function a lesson's ``page_clock`` names, ``window.render(t)``: eight
#: cells, one for each bit of the number of the frame ``t`` is (``round(t * 60)``), white for a one, so the
#: frame a picture shows can be read back from it. Grey until it is first drawn, which no frame of a film
#: drawn by its clock may show. It keeps every time it was called with (``window.calls``), and its address
#: can ask it to fail from a time on (``?fail=0.1``), never to answer (``?stall``), or to have no function
#: until some milliseconds after it loads (``?late=300``).
SCRIPTED = """<!doctype html>
<html><head><meta charset="utf-8"><title>Drawn by its clock</title>
<style>
html, body { margin: 0; height: 100%; background: #808080; }
#cells { display: flex; height: 100%; }
#cells div { flex: 1; background: #808080; }
</style></head>
<body>
  <div id="cells"></div>
  <script>
    const cells = document.getElementById("cells");
    for (let bit = 0; bit < 8; bit++) cells.append(document.createElement("div"));
    window.calls = [];
    const asked = new URLSearchParams(location.search);
    const define = () => {
      window.render = async (t) => {
        window.calls.push(t);
        if (asked.has("fail") && t >= Number(asked.get("fail"))) throw new Error("the page cannot draw " + t);
        if (asked.has("stall")) await new Promise(() => {});
        const frame = Math.round(t * 60);
        [...cells.children].forEach((cell, bit) => {
          cell.style.background = (frame >> (7 - bit)) & 1 ? "#fff" : "#000";
        });
      };
    };
    if (asked.has("late")) setTimeout(define, Number(asked.get("late"))); else define();
  </script>
</body></html>
"""


#: A page that runs on its own time, as a tutorial's does: it counts the frames it is drawn
#: (``requestAnimationFrame``) and paints the count in ``SCRIPTED``'s eight cells, so nearly every frame the
#: film keeps is a shot of its own and each says which it is.
COUNTING = """<!doctype html>
<html><head><meta charset="utf-8"><title>Counting its frames</title>
<style>
html, body { margin: 0; height: 100%; background: #000; }
#cells { display: flex; height: 100%; }
#cells div { flex: 1; background: #000; }
</style></head>
<body>
  <div id="cells"></div>
  <script>
    const cells = document.getElementById("cells");
    for (let bit = 0; bit < 8; bit++) cells.append(document.createElement("div"));
    let frame = 0;
    const draw = () => {
      [...cells.children].forEach((cell, bit) => {
        cell.style.background = (frame >> (7 - bit)) & 1 ? "#fff" : "#000";
      });
      frame = (frame + 1) % 256;
      requestAnimationFrame(draw);
    };
    requestAnimationFrame(draw);
  </script>
</body></html>
"""


def _transitioning(name: str, seconds: float, body: str) -> str:
    """A page that changes to the next with a view transition lasting ``seconds``, as an app's can."""

    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{name}</title>
<style>@view-transition {{ navigation: auto; }}
::view-transition-group(*), ::view-transition-old(*), ::view-transition-new(*) {{ animation-duration: {seconds}s; }}</style>
</head><body style="margin:0;padding:24px;font:16px/1.4 sans-serif">{body}</body></html>
"""


#: Six colour patches, each a sixth of the width, the full height: where a colour that is out shows.
PATCHES = ("#00ff00", "#dc2626", "#059669", "#ffffff", "#000000", "#808080")
PATCH_PAGE = (
    "<!doctype html><title>Patches</title><body style='margin:0;display:flex;height:100vh;overflow:hidden'>"
    + "".join(f"<div style='flex:1;background:{colour}'></div>" for colour in PATCHES)
)

#: A page whose CSP allows no font, and the page its link goes to: a face fetched by address would be refused.
NO_FONT = (
    "<!doctype html><title>{}</title><body style='margin:0;font:16px sans-serif'>"
    "<a id='next' href='/nofont-b'>Next</a><p>{}</p>"
)

PAGES = {
    "/": HOME,
    "/patches": PATCH_PAGE,
    "/nofont": NO_FONT.format("No font", "A page with no font allowed."),
    "/nofont-b": NO_FONT.format("No font, next", "The page after it."),
    "/bar": BAR,
    "/phone": PHONE,
    "/shifting": SHIFTING,
    "/hanging": HANGING,
    "/scripted": SCRIPTED,
    "/counting": COUNTING,
    **{
        f"/fade-{seconds}": _transitioning("Before", seconds, f'<a id="go" href="/faded-{seconds}">Next</a>')
        for seconds in (1.4, 4)
    },
    **{
        f"/faded-{seconds}": _transitioning(
            "After",
            seconds,
            '<button id="hit" type="button" onclick="window.hits = (window.hits || 0) + 1">Hit</button>',
        )
        for seconds in (1.4, 4)
    },
    "/b": _other("Page B"),
    # A page whose CSP takes pictures from its own origin alone, so it draws no data: address.
    "/strict": _other("A strict page"),
    # A frame from another site (localhost is not 127.0.0.1) that asks for an agent cluster of its own, on
    # screen, as a payment form is: Stripe's Checkout page draws its card form in a frame from
    # js.stripe.com, and every frame of Stripe's answers Origin-Agent-Cluster: ?1.
    "/framed": _other(
        "A page with a frame from another site",
        "<script>addEventListener('DOMContentLoaded', () => {"
        " const frame = document.createElement('iframe'); frame.id = 'other';"
        " frame.style.cssText = 'width:600px;height:300px;border:0';"
        " frame.src = location.origin.replace('127.0.0.1', 'localhost') + '/own-cluster';"
        " document.body.append(frame); });</script>",
    ),
    "/own-cluster": _other("A page in an agent cluster of its own"),
    "/slow": _other("A slow page"),
    "/done": _other("Posted"),
    # Painted well before its DOMContentLoaded, which waits for a deferred script that is slow to come.
    "/stalled": _other("A page still loading its script", '<script src="/stall.js" defer></script>'),
}


class _Pages(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/redirect":
            self._redirect(302, "/b")
            return
        if path in {"/slow", "/stall.js"}:
            # Long enough for the steps after the click to run while it loads.
            time.sleep(0.6)
        if path == "/never":
            # Longer than the test that asked for it runs; the server's threads are daemons.
            time.sleep(60)
        body = "window.stalled = true;\n" if path == "/stall.js" else PAGES.get(path)
        if body is None:
            self.send_error(404)
            return
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/javascript" if path.endswith(".js") else "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if path == "/own-cluster":
            self.send_header("Origin-Agent-Cluster", "?1")
        if path == "/strict":
            self.send_header("Content-Security-Policy", "img-src 'self'")
        if path.startswith("/nofont"):
            self.send_header("Content-Security-Policy", "font-src 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._redirect(303, "/done")

    def _redirect(self, status: int, to: str) -> None:
        self.send_response(status)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        return


class _Site:
    """The app these lessons film: pages, a form that posts, and redirects, as a product has.

    The page it opens on is its home, or ``path`` on it (``"scripted?late=300"``).
    """

    def __init__(self, path: str = "") -> None:
        self.path = path

    def start(self, work: Path, env: Mapping[str, str]) -> Running:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Pages)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def stop() -> None:
            server.shutdown()
            server.server_close()

        address = f"http://127.0.0.1:{server.server_address[1]}/{self.path}"
        return Running(address=address, env=dict(env), ready=None, stop=stop)


FOLDER = "studio-steps"
PAGE = bundle.Page(
    folder=FOLDER, slug="studio-steps", title="The studio's steps", summary="Steps in Chromium.", body="## Steps\n"
)


@pytest.fixture(scope="module")
def chromium() -> Iterator[str | None]:
    """The Chromium the studio drives here, once it is known to start."""

    path = os.environ.get("PAGEANT_CHROMIUM")

    async def starts() -> None:
        async with async_playwright() as playwright:
            await (await playwright.chromium.launch(executable_path=path)).close()

    try:
        asyncio.run(starts())
    except PlaywrightError as missing:
        if REQUIRED:
            raise
        pytest.skip(f"no Chromium to drive: {missing.message.splitlines()[0]}")
    yield path


def _rehearse(
    out: Path, run: Callable[[Studio], Awaitable[None]], chromium: str | None, **lesson: Any
) -> dict[str, Any]:
    """``run`` rehearsed as a lesson's steps against the site, the lesson's other fields as ``lesson`` says."""

    staged = Lesson(
        **{
            "page": PAGE,
            "title": {"kicker": "Pageant", "title": "The studio's steps", "sub": ""},
            "narration": {},
            "run": run,
            "app": _Site(),
            **lesson,
        }
    )
    return asyncio.run(studio.rehearse(staged, out, chromium=chromium))


def _pointer(shown: Mapping[str, Any]) -> tuple[float, float] | None:
    """Where the drawn pointer points: its tip is drawn 4 px left of the mouse and 2 px above it."""

    if shown["pointer"] is None:
        return None
    x, y = re.findall(r"-?\d+(?:\.\d+)?", shown["pointer"])
    return float(x) + 4, float(y) + 2


def _first_frame(tmp_path: Path, chromium: str | None) -> dict[str, Any]:
    """What a page's first frame showed, painted before its DOMContentLoaded, after a click on the
    link to it with a label and a caption up."""

    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.chapter("1 · Sell")
        await s.say("Open the next page.", 0)
        await s.click(s.page.locator("#to-stalled"))
        # Not arrive(), which draws: this is what the page drew as it loaded.
        await s.page.wait_for_url("**/stalled")
        await s.page.wait_for_function(PAINTED)
        seen.update(await s.page.evaluate("window.firstFrame"), mouse=s.mouse)
        seen["its script had run"] = await s.page.evaluate("window.scriptBefore")

    _rehearse(tmp_path, run, chromium)
    return seen


def test_the_youtube_cut_draws_no_caption_into_the_picture_and_logs_each_one(
    tmp_path: Path, chromium: str | None
) -> None:
    """``record(youtube=True)`` films the lesson for YouTube, which shows its ``captions.vtt`` itself."""

    seen: dict[str, Any] = {}
    staged = Lesson(
        page=PAGE,
        title={"kicker": "", "title": "", "sub": ""},
        narration={},
        run=lambda s: asyncio.sleep(0),
        app=_Site(),
    )
    work = tmp_path / "work"
    work.mkdir()

    async def go() -> None:
        async with studio._staged(staged, tmp_path, work, chromium, {}, captions_drawn=False) as s:
            await s.card(None)
            await s.chapter("1 · Sell")
            await s.say("A line YouTube shows itself.", 0)
            await s.page.wait_for_function(STILL)
            seen.update(await s.page.evaluate(READ))
            seen["logged"] = [caption.text for caption in s.captions]

    asyncio.run(go())

    assert seen["caption"] is None, "no caption is drawn into the picture"
    assert seen["label"] == "1 · Sell", "what else is on screen still is"
    assert seen["logged"] == ["A line YouTube shows itself."], "the captions file still has the line"


#: Widths of a text set in Pageant's family, in a reference face made here from the shipped file's bytes, and in the
#: browser's own sans: what the family on the page has to equal, and not equal.
WIDTHS = """async ([text, font, bytes]) => {
  const raw = atob(bytes), data = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) data[i] = raw.charCodeAt(i);
  document.fonts.add(new FontFace("Reference", data.buffer, { weight: "100 900" }));
  const width = (family) => {
    const probe = document.createElement("span");
    probe.style.cssText = "position:absolute;white-space:nowrap;visibility:hidden;font:" + font + " " + family;
    probe.textContent = text;
    document.body.append(probe);
    const wide = probe.getBoundingClientRect().width;
    probe.remove();
    return wide;
  };
  return { pageant: width('"Pageant Sans"'), shipped: width('"Reference"'), fallback: width("monospace") };
}"""
#: The width of the caption's own text, and whether the family is loaded.
CAPTION_WIDTH = """() => {
  const root = [...document.documentElement.children].find((el) => el.style.zIndex === "2147483000");
  const caption = root.children[2].children[0];
  const range = document.createRange();
  range.selectNodeContents(caption);
  return {
    text: caption.textContent,
    width: range.getBoundingClientRect().width,
    font: getComputedStyle(caption).font,
    loaded: document.fonts.check('500 23px "Pageant Sans"'),
    faces: [...document.fonts].filter((face) => face.family.includes("Pageant")).map((face) => face.status),
  };
}"""


def _shipped(name: str) -> str:
    return base64.b64encode((Path(studio.__file__).parent / "fonts" / name).read_bytes()).decode()


def test_pageants_face_is_loaded_on_a_page_whose_csp_allows_no_font_and_on_the_next_page_from_its_first_frame(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}
    line = "A caption in Pageant's own face."
    staged = _lesson(app=_Site("nofont"))
    work = tmp_path / "work"
    work.mkdir()

    async def measured(s: Studio) -> dict[str, Any]:
        found = await s.page.evaluate(CAPTION_WIDTH)
        found["reference"] = await s.page.evaluate(WIDTHS, [line, "500 23px / 1.38", _shipped("Inter.woff2")])
        return found

    async def go() -> None:
        async with studio._staged(staged, tmp_path, work, chromium, {}) as s:
            await s.card(None)
            await s.say(line, 0)
            await s.page.wait_for_function(STILL)
            seen["here"] = await measured(s)
            await s.click(s.page.locator("#next"))
            await s.page.wait_for_url("**/nofont-b")
            # Straight after the navigation: what the new document drew before anything else ran.
            seen["next"] = await measured(s)

    asyncio.run(go())

    for where in ("here", "next"):
        found = seen[where]
        assert found["text"] == line, where
        assert found["loaded"] and set(found["faces"]) == {"loaded"}, (where, found)
        assert found["reference"]["fallback"] != found["reference"]["shipped"], "the stand-in is another width"
        assert found["reference"]["pageant"] == pytest.approx(found["reference"]["shipped"], abs=0.01), where
        assert found["width"] == pytest.approx(found["reference"]["shipped"], abs=0.5), (where, found)


def _thumbnailed(
    tmp_path: Path, chromium: str | None, *, captions_drawn: bool, lesson_draws: bool = True, **lesson: Any
) -> dict[str, Any]:
    """A lesson that chooses its thumbnail's frame with a caption up, filmed as one cut or the other:
    ``captions_drawn`` is the cut's (``False`` for the YouTube cut), ``lesson_draws`` the lesson's own
    (``Lesson.captions_drawn``), and its other fields as ``lesson`` says."""

    seen: dict[str, Any] = {}
    staged = Lesson(
        **{
            "page": PAGE,
            "title": {"kicker": "Notebook · lesson 1", "title": "Your first note", "sub": ""},
            "narration": {},
            "run": lambda s: asyncio.sleep(0),
            "app": _Site(),
            "thumbnail": {"title": "Find *a note* fast", "brand": "Notebook"},
            "captions_drawn": lesson_draws,
            **lesson,
        }
    )
    frames, work = tmp_path / "frames", tmp_path / "work"
    frames.mkdir()
    work.mkdir()

    async def go() -> None:
        async with studio._staged(
            staged, tmp_path, work, chromium, {}, frames=frames, captions_drawn=captions_drawn
        ) as s:
            seen["requests"] = requests = []
            s.page.on("request", lambda request: requests.append(request.url))
            await s.card(None)
            s.film.roll()
            s.started = s.film.clock()
            await s.say("The line on screen as the frame is chosen.", 0)
            await s.page.wait_for_function(STILL)
            seen["on screen"] = await s.page.evaluate(READ)
            await s.thumbnail()
            s.film.rolling = False
            seen["chosen"] = (work / studio.THUMBNAIL_SHOT).is_file()
            if seen["chosen"]:
                await studio._thumbnail(s, tmp_path)
                seen["title"] = await s.page.locator(".title").inner_html()
                font = await s.page.evaluate(
                    "() => { const c = getComputedStyle(document.querySelector('.title'));"
                    " return c.fontWeight + ' ' + c.fontSize + ' / 1'; }"
                )
                seen["title face"] = await s.page.evaluate(
                    WIDTHS, [await s.page.locator(".title").text_content(), font, _shipped("Inter.woff2")]
                )
                seen["title family"] = await s.page.evaluate(
                    "() => getComputedStyle(document.querySelector('.title')).fontFamily"
                )
                seen["kicker"] = await s.page.locator(".kicker").text_content()
                seen["brand"] = await s.page.locator(".brand").text_content()
                seen["picture"] = await s.page.evaluate("() => document.querySelector('.shot').naturalWidth")
                seen["figure"] = await s.page.evaluate(FIGURE)
                seen["overlay"] = await s.page.evaluate(READ)

    asyncio.run(go())
    return seen


def test_a_thumbnail_is_composed_with_no_request_to_the_network_and_its_title_set_in_the_shipped_face(
    tmp_path: Path, chromium: str | None
) -> None:
    seen = _thumbnailed(tmp_path, chromium, captions_drawn=False)

    assert [url for url in seen["requests"] if not url.startswith(("http://127.0.0.1", "data:", "blob:"))] == []
    assert seen["title family"].startswith('"Pageant Sans"')
    face = seen["title face"]
    assert face["fallback"] != face["shipped"]
    assert face["pageant"] == pytest.approx(face["shipped"], abs=0.01)


def test_the_youtube_cut_composes_its_thumbnail_from_its_words_and_the_frame_it_chose(
    tmp_path: Path, chromium: str | None
) -> None:
    seen = _thumbnailed(tmp_path, chromium, captions_drawn=False)

    assert seen["chosen"], "the frame on screen was kept"
    assert seen["title"] == "Find <em>a note</em> fast", "a starred part is drawn in the accent colour"
    assert (seen["kicker"], seen["brand"]) == ("Notebook · lesson 1", "Notebook"), "the title card's kicker by default"
    assert seen["picture"] == 1920, "the chosen frame, as the film kept it"
    # Nothing of the lesson's screen is drawn over it: no card, no caption, no pointer.
    assert (seen["overlay"]["card"], seen["overlay"]["caption"], seen["overlay"]["pointer"]) == (None, None, None)
    made = (tmp_path / bundle.THUMBNAIL).read_bytes()
    assert _jpeg_size(made) == (1920, 1080)
    assert len(made) < 2_000_000, "YouTube takes a thumbnail of 2 MB at most"


def _pictures(folder: Path) -> dict[str, Path]:
    """The pictures a lesson holds, written into ``folder``: ``wave``, an SVG."""

    wave = folder / "wave.svg"
    wave.write_text(FIGURE_SVG, encoding="utf-8", newline="\n")
    return {"wave": wave}


def test_the_thumbnail_draws_the_lessons_picture_in_front_of_its_frame_when_its_words_name_one(
    tmp_path: Path, chromium: str | None
) -> None:
    for folder in ("named", "unnamed"):
        (tmp_path / folder).mkdir()
    named = _thumbnailed(
        tmp_path / "named",
        chromium,
        captions_drawn=False,
        pictures=_pictures(tmp_path),
        thumbnail={"title": "Find *a note* fast", "picture": "wave"},
    )
    unnamed = _thumbnailed(tmp_path / "unnamed", chromium, captions_drawn=False, pictures=_pictures(tmp_path))

    assert named["figure"] == {"width": 100, "shown": True}, "the picture, decoded at its own size"
    assert unnamed["figure"] == {"width": 0, "shown": False}, "a thumbnail whose words name none draws none"
    assert named["picture"] == unnamed["picture"] == 1920, "the frame is drawn either way"


def test_a_thumbnail_whose_picture_cannot_be_drawn_is_not_made(tmp_path: Path, chromium: str | None) -> None:
    broken = tmp_path / "wave.png"
    broken.write_bytes(b"words, not a picture")
    (tmp_path / "out").mkdir()

    with pytest.raises(RuntimeError, match="thumbnail's picture 'wave' .* was not drawn"):
        _thumbnailed(
            tmp_path / "out",
            chromium,
            captions_drawn=False,
            pictures={"wave": broken},
            thumbnail={"title": "Find *a note* fast", "picture": "wave"},
        )
    assert not (tmp_path / "out" / bundle.THUMBNAIL).exists()


def test_a_card_draws_its_picture_beside_its_words_and_one_without_is_the_card_it_always_was(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card({"kicker": "Notebook", "title": "Your first note", "sub": "In a minute.", "picture": "wave"})
        # Read at once: the picture is ready to paint before the card's step returns.
        seen["with"] = await s.page.evaluate(CARD_PICTURE)
        seen["screen"] = s._screen()["card"]
        await s.card({"kicker": "Notebook", "title": "Your first note", "sub": "In a minute."})
        seen["without"] = await s.page.evaluate(CARD_PICTURE)
        await s.card(None)

    _rehearse(tmp_path, run, chromium, pictures=_pictures(tmp_path))

    pictured = seen["with"]
    assert pictured["src"].startswith("data:image/svg+xml;base64,"), "handed to the page as a data: address"
    assert pictured["src"] == seen["screen"]["picture"], "the address every next page is handed"
    assert (pictured["shown"], pictured["ready"]) == (True, True)
    assert pictured["figure"]["right"] < pictured["words"]["left"], "to the left of the words"
    assert pictured["figure"]["bottom"] - pictured["figure"]["top"] == 340
    plain = seen["without"]
    assert (plain["src"], plain["shown"]) == (None, False)
    assert (plain["words"]["left"], plain["words"]["right"]) == (0, 1280), "the words across the card, as before"


def test_a_card_on_a_phones_screen_draws_its_picture_above_its_words(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card({"kicker": "Notebook", "title": "Your first note", "sub": "", "picture": "wave"})
        seen["with"] = await s.page.evaluate(CARD_PICTURE)
        await s.card(None)

    _rehearse(tmp_path, run, chromium, pictures=_pictures(tmp_path), screen=camera.PHONE, app=_Site("phone"))

    pictured = seen["with"]
    assert (pictured["shown"], pictured["ready"]) == (True, True)
    assert pictured["figure"]["bottom"] < pictured["words"]["top"], "above the words"
    middle = (pictured["figure"]["left"] + pictured["figure"]["right"]) / 2
    assert middle == pytest.approx(180, abs=1), "in the middle of the screen, as the words are"


def test_a_cards_picture_is_drawn_again_on_the_page_a_step_goes_to(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card({"kicker": "Next", "title": "A page loaded under the card", "sub": "", "picture": "wave"})
        await s.page.goto(home + "b")
        await s.page.wait_for_function(f"() => ({CARD_PICTURE})().ready")
        seen["there"] = await s.page.evaluate(CARD_PICTURE)
        seen["card"] = await s.page.evaluate(READ)
        await s.card(None)

    _rehearse(tmp_path, run, chromium, pictures=_pictures(tmp_path))

    assert seen["card"]["card"] == "A page loaded under the card"
    assert seen["there"]["shown"] and seen["there"]["src"].startswith("data:image/svg+xml;base64,")


def test_a_card_whose_picture_the_page_will_not_draw_stops_the_lesson(tmp_path: Path, chromium: str | None) -> None:
    async def run(s: Studio) -> None:
        await s.card({"kicker": "Next", "title": "On a strict page", "sub": "", "picture": "wave"})

    with pytest.raises(RuntimeError, match="picture 'wave' .* was not drawn on .*/strict: .*img-src data:"):
        _rehearse(tmp_path, run, chromium, pictures=_pictures(tmp_path), app=_Site("strict"))


def test_a_card_whose_picture_is_not_a_picture_stops_the_lesson(tmp_path: Path, chromium: str | None) -> None:
    broken = tmp_path / "wave.png"
    broken.write_bytes(b"words, not a picture")

    async def run(s: Studio) -> None:
        await s.card({"kicker": "Next", "title": "A broken picture", "sub": "", "picture": "wave"})

    with pytest.raises(RuntimeError, match="picture 'wave' .*wave.png.* was not drawn"):
        _rehearse(tmp_path, run, chromium, pictures={"wave": broken})


def test_a_card_naming_a_picture_the_lesson_does_not_hold_stops_the_lesson(
    tmp_path: Path, chromium: str | None
) -> None:
    async def run(s: Studio) -> None:
        await s.card({"kicker": "Next", "title": "A picture never given", "sub": "", "picture": "bow"})

    with pytest.raises(ValueError, match="names the picture 'bow'; Lesson.pictures holds 'wave'"):
        _rehearse(tmp_path, run, chromium, pictures=_pictures(tmp_path))


def test_the_lessons_own_recording_chooses_no_thumbnail_frame(tmp_path: Path, chromium: str | None) -> None:
    # Its frames have the captions in the picture; the thumbnail is the YouTube cut's.
    seen = _thumbnailed(tmp_path, chromium, captions_drawn=True)

    assert seen["chosen"] is False
    assert seen["on screen"]["caption"] == "The line on screen as the frame is chosen.", "its frames hold it"
    assert not (tmp_path / bundle.THUMBNAIL).exists()


def test_a_lesson_that_draws_no_captions_chooses_its_thumbnail_frame_in_its_own_recording(
    tmp_path: Path, chromium: str | None
) -> None:
    # Its frames hold no caption, as the YouTube cut's hold none, so the frame it chose is clear of one.
    seen = _thumbnailed(tmp_path, chromium, captions_drawn=True, lesson_draws=False)

    assert seen["on screen"]["caption"] is None, "the line is logged, not drawn"
    assert seen["chosen"], "the frame on screen was kept"
    assert _jpeg_size((tmp_path / bundle.THUMBNAIL).read_bytes()) == (1920, 1080)


def test_the_page_a_link_goes_to_has_the_label_the_caption_and_the_pointer_in_its_first_frame(
    tmp_path: Path, chromium: str | None
) -> None:
    first = _first_frame(tmp_path, chromium)

    # The film's clock waits for what a page fetches, so the page's first frame shows it loaded, its
    # deferred script run, rather than half drawn: what is on screen is in that frame all the same.
    assert first["its script had run"] is True, "painted once the page had what it fetched"
    assert (first["label"], first["caption"]) == ("1 · Sell", "Open the next page.")
    assert _pointer(first) == pytest.approx(first["mouse"], abs=0.5), "where the click was, not the middle"
    assert first["fading"] == 0, "drawn at once, with no fade in"


def test_the_next_document_draws_what_was_on_screen_as_it_starts_by_itself(
    tmp_path: Path, chromium: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # With no drawing as the page loads, only the script that starts each document draws it.
    monkeypatch.setattr(Studio, "_went", lambda self, frame: None)

    first = _first_frame(tmp_path, chromium)

    assert (first["label"], first["caption"]) == ("1 · Sell", "Open the next page.")
    assert _pointer(first) == pytest.approx(first["mouse"], abs=0.5)
    assert first["fading"] == 0


def test_a_page_given_nothing_draws_no_pointer_and_what_is_shown_later_comes_at_once(
    tmp_path: Path, chromium: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nothing(self: Studio) -> None:
        return None

    # Nothing handed to the next document, and nothing drawn as it loads.
    monkeypatch.setattr(Studio, "_carry", nothing)
    monkeypatch.setattr(Studio, "_went", lambda self, frame: None)
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.chapter("5 · Later")
        await s.say("Shown once the page has loaded.", 0)
        await s.click(s.page.locator("#to-b"))
        await s.page.wait_for_url("**/b")
        seen["loaded"] = await s.page.evaluate(READ)
        await s.arrive("**/b")
        seen["arrived"] = await s.page.evaluate(READ)

    _rehearse(tmp_path, run, chromium)

    loaded = seen["loaded"]
    assert (loaded["label"], loaded["caption"], loaded["pointer"]) == (None, None, None), "not a pointer at the middle"
    arrived = seen["arrived"]
    assert (arrived["label"], arrived["caption"], arrived["fading"]) == (
        "5 · Later",
        "Shown once the page has loaded.",
        0,
    )
    assert arrived["pointer"] is not None


def test_a_form_post_a_redirect_and_a_title_card_keep_what_is_on_screen(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card(None)
        await s.chapter("2 · Pay")
        await s.say("Post the form.", 0)
        await s.click(s.page.locator("#post"))
        await s.arrive("**/done")
        seen["after a post and a 303"] = await s.page.evaluate(READ)
        seen["mouse there"] = s.mouse

        await s.page.goto(home)
        await s.say("Go through a redirect.", 0)
        await s.click(s.page.locator("#through"))
        await s.arrive(re.compile(r"/b$"))
        seen["after a 302"] = await s.page.evaluate(READ)

        await s.card({"kicker": "Next", "title": "A page loaded under the card", "sub": ""})
        await s.page.goto(home)
        seen["under the card"] = await s.page.evaluate(READ)
        await s.card(None)
        await s.sleep(600)
        seen["the card lifted"] = await s.page.evaluate(READ)

    _rehearse(tmp_path, run, chromium)

    posted = seen["after a post and a 303"]
    assert (posted["label"], posted["caption"]) == ("2 · Pay", "Post the form.")
    assert _pointer(posted) == pytest.approx(seen["mouse there"], abs=0.5)
    redirected = seen["after a 302"]
    assert (redirected["label"], redirected["caption"]) == ("2 · Pay", "Go through a redirect.")
    under = seen["under the card"]
    assert (under["card"], under["pointer"]) == ("A page loaded under the card", None), "the pointer is under the card"
    lifted = seen["the card lifted"]
    assert (lifted["card"], lifted["label"]) == (None, "2 · Pay")
    assert lifted["pointer"] is not None


def test_a_step_that_runs_while_the_next_page_loads_ends_up_on_it(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.chapter("Before")
        # The app answers 0.6 s later. Chromium runs nothing on the page being left until the next
        # one starts, and then fails what it held, so these are drawn on the next page instead.
        await s.click(s.page.locator("#slow"))
        await s.chapter("3 · Wait")
        await s.say("Still loading.", 0)
        await s.arrive("**/slow")
        await s.page.wait_for_function(STILL)
        seen["arrived"] = await s.page.evaluate(READ)

    _rehearse(tmp_path, run, chromium)

    assert (seen["arrived"]["label"], seen["arrived"]["caption"]) == ("3 · Wait", "Still loading.")


def test_a_page_is_drawn_again_as_it_loads_for_a_change_its_first_frame_missed(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card(None)
        await s.chapter("Before")
        # As if a step changed what is on screen as the next document started, too late for the
        # script that hands it over: that script still says "Before".
        s.label = "After"
        await s.page.goto(home + "b")
        await s._drawn()
        await s.page.wait_for_function(STILL)
        seen["loaded"] = await s.page.evaluate(READ)

    _rehearse(tmp_path, run, chromium)

    assert seen["loaded"]["label"] == "After", "drawn again as it loaded"


def test_a_draw_a_page_load_cuts_off_is_made_again_on_the_page_that_replaced_it(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}
    # On the first page it goes to page B and never answers, so only a second try on page B returns.
    goes_and_hangs = (
        "() => location.pathname === '/' ? (location.assign('/b'), new Promise(() => {}))"
        " : (window.drawnOn = location.pathname)"
    )

    async def run(s: Studio) -> None:
        await s.card(None)
        await s._on_page(goes_and_hangs)
        seen["drawn on"] = await s.page.evaluate("window.drawnOn")

    _rehearse(tmp_path, run, chromium)

    assert seen["drawn on"] == "/b"


def test_a_draw_that_fails_on_a_page_that_stays_fails_its_step(tmp_path: Path, chromium: str | None) -> None:
    async def run(s: Studio) -> None:
        await s.card(None)
        await s._on_page("() => { throw new Error('the overlay broke'); }")

    with pytest.raises(PlaywrightError, match="the overlay broke"):
        _rehearse(tmp_path, run, chromium)


def test_the_terminal_keeps_the_label_and_the_caption_and_puts_the_pointer_away(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.chapter("4 · A terminal")
        await s.say("Now a terminal.", 0)
        await s.terminal("Terminal", "~/work")
        seen["terminal"] = await s.page.evaluate(READ)

    _rehearse(tmp_path, run, chromium)

    shown = seen["terminal"]
    assert (shown["label"], shown["caption"], shown["pointer"]) == ("4 · A terminal", "Now a terminal.", None)


def test_a_click_after_a_long_scroll_lands_on_its_target(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}
    under = "([x, y]) => { const el = document.elementFromPoint(x, y); return el && el.id; }"

    async def run(s: Studio) -> None:
        await s.card(None)
        # Down 6000 px to the calculator, then all the way back up to the button at the top: a
        # smooth scroll that long is still moving after the 450 ms glide used to wait.
        await s.glide(s.page.locator("#far"))
        seen["down there"] = await s.page.evaluate(under, list(s.mouse))
        await s.click(s.page.locator("#hero"))
        seen["back up"] = await s.page.evaluate(under, list(s.mouse))
        seen["clicked"] = await s.page.evaluate("window.clicked")
        seen["drawn at"] = _pointer(await s.page.evaluate(READ))
        seen["mouse"] = s.mouse

    _rehearse(tmp_path, run, chromium)

    assert (seen["down there"], seen["back up"], seen["clicked"]) == ("far", "hero", 1)
    # Drawn where the page saw the mouse move, which Chromium gives in whole pixels.
    assert seen["drawn at"] == pytest.approx(seen["mouse"], abs=1)


def test_glide_moves_on_from_a_target_that_never_holds_still(
    tmp_path: Path, chromium: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(studio, "SETTLE_CAP", 0.8)
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        began = s.film.clock()
        # Bounded here, so a glide that waits for ever fails this rather than stalling the suite.
        await asyncio.wait_for(s.glide(s.page.locator("#drifting")), timeout=30)
        seen["took"] = s.film.clock() - began

    _rehearse(tmp_path, run, chromium)

    assert 0.8 <= seen["took"] < 2.5


def test_a_rehearsal_cuts_its_waits_short_writes_nothing_and_says_what_it_went_through(
    tmp_path: Path, chromium: str | None
) -> None:
    folder = tmp_path / FOLDER
    folder.mkdir()
    (folder / "failure.png").write_bytes(b"where an earlier run stopped")

    async def run(s: Studio) -> None:
        await s.card(None, 5000)
        await s.chapter("Waiting")
        # Held about 5 s in a recording: 60 ms a character.
        await s.say("A line long enough to take a while to read, held as long as reading it takes, in a recording.")
        await s.sleep(10_000)
        await s.click(s.page.locator("#hero"))
        await s.quiet()

    made = _rehearse(tmp_path, run, chromium)

    # A recording would wait over 20 s in those steps alone.
    assert made.pop("seconds") < 10
    assert made == {"rehearsed": FOLDER, "captions": 1, "clicks": 1, "chapters": ["Waiting"]}
    assert [path.name for path in tmp_path.iterdir()] == [FOLDER], "its work folder is gone"
    assert list(folder.iterdir()) == [], "nothing is written, and an earlier run's failure.png is gone"


def test_a_rehearsal_stops_at_a_step_the_app_no_longer_has_and_keeps_the_page(
    tmp_path: Path, chromium: str | None
) -> None:
    async def run(s: Studio) -> None:
        await s.card(None)
        s.page.set_default_timeout(1000)
        await s.click(s.page.get_by_role("button", name="A button the app no longer has"))

    with pytest.raises(PlaywrightTimeoutError):
        _rehearse(tmp_path, run, chromium)

    assert (tmp_path / FOLDER / "failure.png").stat().st_size > 0


#: Where the chapter label is drawn: its text while it is up, and the side of the screen it is on.
LABEL = """() => {
  const root = [...document.documentElement.children].find((el) => el.style.zIndex === "2147483000");
  const label = root.children[2].children[1];
  const box = label.getBoundingClientRect();
  return { text: getComputedStyle(label).opacity === "1" ? label.textContent : null,
    side: box.left + box.width / 2 < innerWidth / 2 ? "left" : "right" };
}"""


def test_the_label_sits_in_its_corner_and_is_on_every_page_until_its_seconds_are_up(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.chapter("1 · Sell")
        await s.page.wait_for_function(STILL)
        seen["up"] = await s.page.evaluate(LABEL)
        await s.click(s.page.locator("#to-b"))
        await s.arrive("**/b")
        await s.page.wait_for_function(STILL)
        seen["on the next page"] = await s.page.evaluate(LABEL)

    _rehearse(tmp_path, run, chromium, label_corner="top-left", label_seconds=30)

    assert seen["up"] == {"text": "1 · Sell", "side": "left"}
    assert seen["on the next page"] == {"text": "1 · Sell", "side": "left"}


def test_the_label_comes_down_when_its_seconds_are_up_and_no_page_after_draws_it(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card(None)
        await s.chapter("1 · Sell")
        await s.say("Still speaking.", 0)
        await s.film.seconds(1.5)
        await s.page.wait_for_function(STILL)
        seen["after its seconds"] = await s.page.evaluate(READ)
        await s.page.goto(home + "b")
        await s.arrive("**/b")
        await s.page.wait_for_function(PAINTED)
        seen["first frame after"] = await s.page.evaluate("window.firstFrame")
        # Read once it has faded in, which is well inside its second.
        await s.chapter("2 · Get paid")
        await s.page.wait_for_function(STILL)
        seen["the next chapter"] = await s.page.evaluate(READ)

    _rehearse(tmp_path, run, chromium, label_seconds=1.0)

    assert (seen["after its seconds"]["label"], seen["after its seconds"]["caption"]) == (None, "Still speaking.")
    assert seen["first frame after"]["label"] is None
    assert seen["the next chapter"]["label"] == "2 · Get paid"


def test_the_label_stays_up_until_the_next_chapter_unless_the_lesson_says(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.chapter("1 · Sell")
        await s.film.seconds(0.8)
        await s.page.wait_for_function(STILL)
        seen["later"] = await s.page.evaluate(LABEL)

    _rehearse(tmp_path, run, chromium)

    assert seen["later"] == {"text": "1 · Sell", "side": "right"}


def test_the_spotlight_comes_up_where_its_element_is_rather_than_sliding_there(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}
    # The spotlight in the first frame after it is put on the line, against the line's own box.
    spot_and_read = """(el) => new Promise((done) => {
      window.__demo.spot(el, 8);
      requestAnimationFrame(() => {
        const root = [...document.documentElement.children].find((e) => e.style.zIndex === "2147483000");
        const spot = getComputedStyle(root.children[0]), box = el.getBoundingClientRect();
        done({ left: parseFloat(spot.left), top: parseFloat(spot.top), boxLeft: box.left - 8, boxTop: box.top - 8 });
      });
    })"""

    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card(None)
        await s.page.goto(home + "bar")
        await s.arrive("**/bar")
        line = s.page.locator("#line")
        await line.evaluate("el => el.scrollIntoView({ block: 'center' })")
        seen["on a page just opened"] = await line.evaluate(spot_and_read)

    _rehearse(tmp_path, run, chromium)

    first = seen["on a page just opened"]
    assert first["left"] == pytest.approx(first["boxLeft"], abs=1), "not from the screen's corner"
    assert first["top"] == pytest.approx(first["boxTop"], abs=1)


def test_a_step_does_not_scroll_to_what_is_in_view_and_scrolls_to_what_the_bar_or_the_captions_cover(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}
    middle = "() => { const r = document.querySelector('#line').getBoundingClientRect(); return r.top + r.height / 2; }"

    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card(None)
        await s.page.goto(home + "bar")
        await s.arrive("**/bar")
        line = s.page.locator("#line")
        await line.evaluate("el => el.scrollIntoView({ block: 'center' })")
        seen["before"] = await s.page.evaluate("scrollY")
        # In the bar, which Chromium would scroll the page under to bring nearer.
        await s.glide(s.page.locator("#cart"))
        seen["after the cart"] = await s.page.evaluate("scrollY")
        await s.spot(line)
        seen["after the line, in view"] = await s.page.evaluate("scrollY")
        await s.spot(None)
        # Under the bar, then in the band at the foot of the screen that captions cover.
        for where, top in (("under the bar", "20"), ("under the captions", "innerHeight - 70")):
            await line.evaluate(f"el => window.scrollTo(0, el.offsetTop - ({top}))")
            await s.glide(line)
            seen[where] = await s.page.evaluate(middle)
        seen["height"] = await s.page.evaluate("innerHeight")

    _rehearse(tmp_path, run, chromium)

    assert seen["after the cart"] == seen["before"], "a control in a sticky bar does not scroll the page"
    assert seen["after the line, in view"] == seen["before"]
    assert seen["under the bar"] == pytest.approx(seen["height"] / 2, abs=4), "scrolled to the middle"
    assert seen["under the captions"] == pytest.approx(seen["height"] / 2, abs=4)


def test_paste_puts_the_text_in_at_once_and_keeps_its_new_lines(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}
    line = "A line as long as a buyer's message would be, pasted rather than typed out key by key."
    lines = "A line pasted in.\nAnd a second one, on a line of its own."

    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card(None)
        await s.page.goto(home + "bar")
        await s.arrive("**/bar")
        notes = s.page.locator("#notes")
        await s.paste(notes, line)
        seen["one line"] = (await notes.input_value(), await s.page.evaluate("window.inputs"))
        await notes.fill("")
        await s.paste(notes, lines)
        seen["two lines"] = await notes.input_value()

    _rehearse(tmp_path, run, chromium)

    assert seen["one line"] == (line, 1), "one input, where typing it is one a key"
    assert seen["two lines"] == lines


def test_a_spotlight_moving_to_an_element_out_of_view_is_down_while_the_page_scrolls_there(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}
    # On every scroll event, whether the spotlight is up or on its way down.
    watch = """() => {
      const root = [...document.documentElement.children].find((e) => e.style.zIndex === "2147483000");
      window.spotWhileScrolling = [];
      addEventListener("scroll", () => window.spotWhileScrolling.push(root.children[0].style.opacity));
    }"""
    landed = """() => {
      const root = [...document.documentElement.children].find((e) => e.style.zIndex === "2147483000");
      const spot = root.children[0], box = document.querySelector("#line").getBoundingClientRect();
      return { up: spot.style.opacity, left: parseFloat(getComputedStyle(spot).left) - (box.left - 8),
        top: parseFloat(getComputedStyle(spot).top) - (box.top - 8) };
    }"""

    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card(None)
        await s.page.goto(home + "bar")
        await s.arrive("**/bar")
        await s.spot(s.page.locator("#cart"))
        await s.page.evaluate(watch)
        await s.spot(s.page.locator("#line"))
        seen["while scrolling"] = set(await s.page.evaluate("window.spotWhileScrolling"))
        seen["landed"] = await s.page.evaluate(landed)

    _rehearse(tmp_path, run, chromium)

    assert seen["while scrolling"] == {"0"}, "down before the page moved, not trailing the cart"
    assert seen["landed"] == {"up": "1", "left": pytest.approx(0, abs=1), "top": pytest.approx(0, abs=1)}


def _png_size(data: bytes) -> tuple[int, int]:
    """A PNG's width and height, read from its header."""

    assert data[:8] == b"\x89PNG\r\n\x1a\n", "a lossless frame is a PNG"
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _jpeg_size(data: bytes) -> tuple[int, int]:
    """A JPEG's width and height, read from its frame header."""

    at = 2
    while at < len(data):
        marker, length = data[at + 1], int.from_bytes(data[at + 2 : at + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[at + 7 : at + 9], "big"), int.from_bytes(data[at + 5 : at + 7], "big")
        at += 2 + length
    raise ValueError("no frame header")


def _filmed(tmp_path: Path, run: Callable[[Studio], Awaitable[None]], chromium: str | None, **lesson: Any) -> list[Any]:
    """``run`` on a rolling film that keeps its frames, as a recording's does; the film's shots."""

    staged = Lesson(
        **{
            "page": PAGE,
            "title": {"kicker": "", "title": "", "sub": ""},
            "narration": {},
            "run": run,
            "app": _Site(),
            **lesson,
        }
    )
    frames, work = tmp_path / "frames", tmp_path / "work"
    frames.mkdir()
    work.mkdir()

    async def go() -> list[Any]:
        async with studio._staged(staged, tmp_path, work, chromium, {}, frames=frames) as s:
            s.film.roll()
            s.started = s.film.clock()
            await run(s)
            s.film.rolling = False
            return list(s.film.shots)

    return asyncio.run(go())


#: A card's points, read from the page: each row's mark and its words.
POINTS = """() => {
  const root = [...document.documentElement.children].find((el) => el.style.zIndex === "2147483000");
  const list = root.children[2].children[2].children[1].children[4];
  return getComputedStyle(list).display === "none"
    ? [] : [...list.children].map((row) => [row.children[0].textContent, row.children[1].textContent]);
}"""


def test_a_click_lands_on_its_element_when_the_page_moves_it_while_the_pointer_is_on_its_way(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.page.goto(s.page.url + "shifting")
        await s.page.wait_for_load_state("load")
        before = await s.page.locator("#target").bounding_box()
        # In the page's time, a little after the glide has read the button's box and set off.
        await s.page.evaluate("window.shiftIn(650)")
        await s.click(s.page.locator("#target"))
        after = await s.page.locator("#target").bounding_box()
        seen.update(clicked=await s.page.evaluate("window.clicked || null"), moved=after["y"] - before["y"])
        seen["mouse"], seen["middle"] = s.mouse, (after["x"] + after["width"] / 2, after["y"] + after["height"] / 2)

    _filmed(tmp_path, run, chromium)

    assert seen["moved"] == pytest.approx(40, abs=0.5), "the banner came in while the pointer was on its way"
    assert seen["clicked"] == "target"
    assert seen["mouse"] == pytest.approx(seen["middle"], abs=0.5)


def test_a_page_on_another_site_keeps_the_films_time_however_far_the_machines_clock_has_run_ahead(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}
    # #drifting moves 100 px a second, over and over.
    where = "() => new DOMMatrix(getComputedStyle(document.querySelector('#drifting')).transform).m41"

    async def run(s: Studio) -> None:
        await s.card(None)
        # The machine's clock runs on while the film's stands still, as it does while a recording
        # paints its frames; then the page goes to another site (localhost is not 127.0.0.1), which
        # Chromium draws with a renderer of its own, its time started on the machine's clock.
        time.sleep(3)
        await s.page.goto(s.page.url.replace("127.0.0.1", "localhost"))
        await s.page.wait_for_load_state("load")
        await s.film.frames(10)
        before, first = s.film.count, await s.page.evaluate(where)
        await s.film.frames(15)
        second, after = await s.page.evaluate(where), s.film.count
        seen.update(moved=(second - first) % 100, frames=after - before)

    _filmed(tmp_path, run, chromium)

    # Moved as far as the frames take it, not held at its first keyframe until the frames catch up
    # with the page's time three seconds later.
    assert seen["moved"] == pytest.approx(seen["frames"] * 100 / 60, abs=2 * 100 / 60)


def test_a_frame_that_asks_for_an_agent_cluster_of_its_own_is_drawn_by_its_pages_renderer(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.page.goto(s.page.url + "framed")
        await s.page.frame_locator("#other").locator("h1").wait_for()
        inner = next(frame for frame in s.page.frames if frame.url.startswith("http://localhost:"))
        seen["origin keyed"] = await inner.evaluate("() => window.originAgentCluster")
        # Playwright drives a frame drawn by a renderer of its own through a session of its own.
        try:
            await s.page.context.new_cdp_session(inner)
            seen["own renderer"] = True
        except PlaywrightError as error:
            assert "does not have a separate CDP session" in str(error)
            seen["own renderer"] = False
        await s.film.frames(30)

    _filmed(tmp_path, run, chromium)

    # It asked for one, and has it: the header reached Chromium.
    assert seen["origin keyed"] is True
    # Yet the page's renderer draws it, so the frame is painted when the film paints the page.
    assert seen["own renderer"] is False


def test_a_request_that_never_ends_costs_the_film_one_wait_rather_than_one_a_frame(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.page.goto(s.page.url + "hanging")
        await s.page.wait_for_function("window.asked === true")
        started = time.monotonic()
        await s.film.frames(30)
        seen.update(took=time.monotonic() - started, stuck=s.film.stuck())

    _filmed(tmp_path, run, chromium)

    assert seen["stuck"], "the request was still open"
    # One wait of STUCK for the frame that first held it, then frames at the film's own pace; one wait
    # a frame would be a minute.
    assert seen["took"] < film.STUCK + 4


@pytest.mark.parametrize("seconds", [1.4, 4], ids=["waited out", "skipped"])
def test_a_step_on_a_page_still_in_its_view_transition_waits_for_it_or_skips_it(
    tmp_path: Path, chromium: str | None, seconds: float
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        home = s.page.url
        # Now and then Chromium starts no transition for the change (``pagereveal`` hands the new page
        # none), about one change in ten here; the change is made again then.
        for _ in range(3):
            await s.page.goto(f"{home}fade-{seconds}")
            await s.click(s.page.locator("#go"))
            await s.arrive(f"**/faded-{seconds}")
            seen["in it"] = await s.page.evaluate("() => document.documentElement.matches(':active-view-transition')")
            if seen["in it"]:
                break
        before = s.film.count
        await s.click(s.page.locator("#hit"))
        seen.update(hit=await s.page.evaluate("window.hits || 0"), frames=s.film.count - before)

    _filmed(tmp_path, run, chromium)

    assert seen["in it"], "the page arrived in its transition, which takes no clicks"
    assert seen["hit"] == 1
    if seconds == 4:
        # Skipped once the step had waited TRANSITION_FRAMES for it, well short of its four seconds.
        assert seen["frames"] < 4 * 60


def test_a_cards_points_come_up_one_at_a_time_as_its_line_says_them(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}
    points = ["Find it", "Check it", "Buy it"]

    async def run(s: Studio) -> None:
        # A line 1.2 s long; nothing plays it while the film rolls, so no file is needed.
        s.lesson.narration["learn"] = {"text": "Find it, check it, and buy it."}
        s.clips["learn"] = narrate.Clip(file=tmp_path / "learn.wav", seconds=1.2)
        card, calls = s.card, []

        async def counting(spec: Mapping[str, Any] | None, hold_ms: float = 0) -> None:
            calls.append((s.clock(), len((spec or {}).get("points") or [])))
            await card(spec, hold_ms)

        s.card = counting  # type: ignore[method-assign]
        start = s.clock()
        await s.tell({"kicker": "In this lesson", "title": "Buying", "points": points}, "learn")
        seen["calls"] = [(at - start, count) for at, count in calls]
        seen["ended"] = s.clock() - start
        seen["rows"] = await s.page.evaluate(POINTS)
        s.card = card  # type: ignore[method-assign]
        await s.card({"kicker": "Recap", "title": "Bought", "points": points[:2], "checks": True})
        seen["ticked"] = await s.page.evaluate(POINTS)
        await s.card({"kicker": "Next", "title": "No points"})
        seen["none"] = await s.page.evaluate(POINTS)

    _filmed(tmp_path, run, chromium)

    # The first as the voice starts (its lead), then a third of the line apart, in the line's order.
    assert [count for _at, count in seen["calls"]] == [1, 2, 3]
    assert [at for at, _count in seen["calls"]] == pytest.approx([0.25, 0.65, 1.05], abs=1.5 / 60)
    # Then the rest of the line and the breath after it: 0.25 + 1.2 + 0.45.
    assert seen["ended"] == pytest.approx(1.9, abs=2 / 60)
    assert seen["rows"] == [["1", "Find it"], ["2", "Check it"], ["3", "Buy it"]]
    assert seen["ticked"] == [["✓", "Find it"], ["✓", "Check it"]], "a recap's points are ticked, and one fewer goes"
    assert seen["none"] == []


def test_a_cards_point_comes_up_as_the_first_word_of_its_phrase_is_said(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}
    points = ["Find it", "Check it", "Buy it"]

    async def run(s: Studio) -> None:
        s.lesson.narration["learn"] = {"text": "Find it, check it, and buy it."}
        words = [("Find", 0.0, 0.2), ("it,", 0.2, 0.3), ("check", 0.5, 0.7), ("it,", 0.7, 0.8)]
        words += [("and", 0.8, 0.9), ("buy", 1.0, 1.1), ("it.", 1.1, 1.2)]
        s.clips["learn"] = narrate.Clip(
            file=tmp_path / "learn.wav", seconds=1.2, words=tuple(narrate.Word(*word) for word in words)
        )
        card, calls = s.card, []

        async def counting(spec: Mapping[str, Any] | None, hold_ms: float = 0) -> None:
            calls.append((s.clock(), len((spec or {}).get("points") or [])))
            await card(spec, hold_ms)

        s.card = counting  # type: ignore[method-assign]
        start = s.clock()
        # A phrase and a share mixed: each point as its words are said, or at its share of the line.
        await s.tell({"title": "Buying", "points": points}, "learn", at=[0, "Check it", "buy IT"])
        seen["calls"] = [(at - start, count) for at, count in calls]
        with pytest.raises(ValueError, match="does not say 'sell it'"):
            await s.tell({"title": "Buying", "points": points}, "learn", at=[0, "check", "sell it"])
        s.card = card  # type: ignore[method-assign]

    _filmed(tmp_path, run, chromium)

    # The voice's lead, then each phrase's first word's own start.
    assert [count for _at, count in seen["calls"]] == [1, 2, 3]
    assert [at for at, _count in seen["calls"]] == pytest.approx([0.25, 0.75, 1.25], abs=1.5 / 60)


def test_the_page_keeps_the_films_time_a_frame_at_a_time(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}
    # #drifting moves 100 px a second, over and over.
    where = "() => new DOMMatrix(getComputedStyle(document.querySelector('#drifting')).transform).m41"

    async def run(s: Studio) -> None:
        await s.card(None)
        before, first = s.film.count, await s.page.evaluate(where)
        await s.film.frames(15)
        second, after = await s.page.evaluate(where), s.film.count
        seen.update(moved=(second - first) % 100, frames=(after - before))

    _rehearse(tmp_path, run, chromium)

    # As far as the frames painted between the two reads take it, give or take the frame each read fell in.
    assert seen["moved"] == pytest.approx(seen["frames"] * 100 / 60, abs=2 * 100 / 60)
    assert 15 <= seen["frames"] <= 17


def test_the_pointer_is_drawn_along_its_path_a_point_a_frame(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}
    trail = """() => {
      const root = [...document.documentElement.children].find((e) => e.style.zIndex === "2147483000");
      const pointer = root.children[3];
      window.trail = [];
      const note = () => { window.trail.push(pointer.style.transform); requestAnimationFrame(note); };
      requestAnimationFrame(note);
    }"""

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.page.evaluate(trail)
        seen["from"] = s.mouse
        await s.glide(s.page.locator("#hero"))
        seen["to"] = s.mouse
        seen["trail"] = await s.page.evaluate("window.trail")

    _rehearse(tmp_path, run, chromium)

    drawn = []
    for transform in seen["trail"]:
        x, y = (float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", transform))
        point = (x + 4, y + 2)
        if not drawn or point != drawn[-1]:
            drawn.append(point)
    expected = camera.path(seen["from"], seen["to"], studio.FPS)
    first = next(index for index, point in enumerate(drawn) if math.dist(point, expected[0]) < 0.01)
    # The path's points, then the page's own mouse move to its end, which it reports in whole pixels.
    moves = drawn[first : first + len(expected)]
    assert len(moves) == len(expected), "one point a frame, none twice and none skipped"
    for got, want in zip(moves, expected, strict=True):
        assert got == pytest.approx(want, abs=0.01)
    assert all(math.dist(point, seen["to"]) < 1 for point in drawn[first + len(expected) :])


def test_the_camera_frames_a_spotlight_and_comes_back_when_it_lifts_or_the_pointer_leaves(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}
    layer = """() => [...document.documentElement.children].find((e) => e.style.zIndex === "2147483000")
      .children[2].style.transform"""

    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card(None)
        await s.page.goto(home + "bar")
        await s.arrive("**/bar")
        line = s.page.locator("#line")
        await s.spot(line)
        await s.film.seconds(camera.MOVE_SECONDS + 0.1)
        box = await line.bounding_box()
        assert box is not None
        seen["box"] = box
        seen["scroll"] = await s.page.evaluate("[scrollX, scrollY]")
        seen["zoomed clip"] = s.film.clip
        seen["zoomed layer"] = await s.page.evaluate(layer)
        await s.spot(None)
        await s.film.seconds(camera.MOVE_SECONDS + 0.1)
        seen["lifted clip"], seen["lifted layer"] = s.film.clip, await s.page.evaluate(layer)
        await s.spot(line)
        await s.film.seconds(camera.MOVE_SECONDS + 0.1)
        seen["again"] = s.film.clip
        await s.glide(s.page.locator("#cart"))
        seen["after the pointer left"] = s.film.clip

    _rehearse(tmp_path, run, chromium, zoom=2.0)

    box, (left, top) = seen["box"], seen["scroll"]
    view = camera.framing(
        (box["x"] - 8, box["y"] - 8, box["width"] + 16, box["height"] + 16), 2.0, band=studio.CAPTION_BAND
    )
    assert view.scale == pytest.approx(2.0)
    assert seen["zoomed clip"] == pytest.approx(
        {"x": view.x + left, "y": view.y + top, "width": view.width, "height": view.height}
    )
    x, y, scale = (float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", seen["zoomed layer"]))
    assert (x, y, scale) == pytest.approx((view.x, view.y, 0.5)), "the captions drawn into the view, at half size"
    assert (seen["lifted clip"], seen["lifted layer"]) == (None, "")
    assert seen["again"] is not None
    assert seen["after the pointer left"] is None, "out to the whole screen before going to the cart"


@pytest.mark.parametrize("screen", [camera.LANDSCAPE, camera.YOUTUBE], ids=["1080p", "the YouTube cut's 1440p"])
def test_a_film_holds_a_still_frame_and_keeps_a_zoomed_one_whole_sized(
    tmp_path: Path, chromium: str | None, screen: camera.Screen
) -> None:
    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card(None)
        # A page with nothing moving on it (the first page's #drifting never stops).
        await s.page.goto(home + "bar")
        await s.arrive("**/bar")
        await s.film.frames(40)
        await s.spot(s.page.locator("#cart"), zoom=2.0)
        await s.film.seconds(camera.MOVE_SECONDS + 0.3)

    shots = _filmed(tmp_path, run, chromium, zoom=2.0, screen=screen)

    assert max(shot.frames for shot in shots) >= 30, "a still screen is one file, held"
    sizes = {_png_size(shot.file.read_bytes()) for shot in shots}
    # Whole frames exactly the screen's; zoomed ones a few pixels over, which the encoder crops off.
    width, height = screen.frame
    assert (width, height) in sizes
    assert all(width <= w <= width + film.SPARE + 1 and height <= h <= height + film.SPARE + 1 for w, h in sizes), sizes
    assert len(sizes) > 1, "some frames zoomed"
    assert sum(shot.frames for shot in shots) >= 40 + camera.frames_for(camera.MOVE_SECONDS, studio.FPS)


def test_a_click_while_zoomed_that_goes_to_another_page_does_not_stop_the_film(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        link = s.page.locator("#to-b")
        await s.spot(link, zoom=2.0)
        await s.film.seconds(camera.MOVE_SECONDS)
        seen["zoomed"] = s.film.clip is not None
        # The link is in the view, so the camera stays as the pointer goes to it and clicks.
        await s.click(link)
        await s.arrive("**/b")
        before = s.film.count
        await s.film.frames(10)
        seen["frames after"] = s.film.count - before
        seen["view after"] = s.film.clip

    shots = _filmed(tmp_path, run, chromium, zoom=2.0)

    assert seen["zoomed"] is True
    assert seen["frames after"] >= 10, "the film paints on through the page that replaced the zoomed one"
    assert seen["view after"] is None, "a new page starts on the whole screen"
    assert sum(shot.frames for shot in shots) > 0


def _png_size(data: bytes) -> tuple[int, int]:
    """A PNG's width and height, from its header."""

    assert data[:8] == b"\x89PNG\r\n\x1a\n", "a PNG"
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def test_a_rehearsal_that_stops_on_a_still_page_keeps_that_page_too(tmp_path: Path, chromium: str | None) -> None:
    async def run(s: Studio) -> None:
        home = s.page.url
        await s.card(None)
        # Nothing moves on this page, so no frame of it has anything new to paint.
        await s.page.goto(home + "bar")
        await s.arrive("**/bar")
        await s.film.frames(30)
        s.page.set_default_timeout(1000)
        await s.click(s.page.get_by_role("button", name="A button the app no longer has"))

    with pytest.raises(PlaywrightTimeoutError):
        _rehearse(tmp_path, run, chromium)

    assert _png_size((tmp_path / FOLDER / "failure.png").read_bytes()) == (1920, 1080)


#: Where the caption is on the screen, read from the page.
CAPTION_BOX = """() => {
  const root = [...document.documentElement.children].find((el) => el.style.zIndex === "2147483000");
  const r = root.children[2].children[0].getBoundingClientRect();
  return { top: r.top, bottom: r.bottom, left: r.left, right: r.right };
}"""


def test_a_phones_screen_is_filmed_upright_with_the_overlay_laid_out_for_it(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}
    middle = "() => { const r = document.querySelector('#line').getBoundingClientRect(); return r.top + r.height / 2; }"

    async def run(s: Studio) -> None:
        seen["screen"] = await s.page.evaluate("[innerWidth, innerHeight, devicePixelRatio]")
        seen["mouse"] = s.mouse
        home = s.page.url
        await s.card(None)
        await s.page.goto(home + "phone")
        await s.arrive("**/phone")
        await s.say("A caption long enough to take two lines on a phone's screen.", 0)
        await s.page.wait_for_function(STILL)
        seen["caption"] = await s.page.evaluate(CAPTION_BOX)
        line = s.page.locator("#line")
        # Its foot above the phone's captions, then in the band they cover, which on a computer's
        # screen is clear of them: the page is scrolled for the second only.
        for where, top in (("above the captions", 330), ("over the captions", 430)):
            await line.evaluate(f"el => window.scrollTo(0, el.offsetTop - {top})")
            await s.glide(line)
            seen[where] = await s.page.evaluate(middle)
        seen["pointer"] = (await s.page.evaluate(READ))["pointer"]
        seen["at"] = s.mouse
        with pytest.raises(ValueError, match="zooms on the landscape screen only"):
            await s.spot(line, zoom=2.0)

    shots = _filmed(tmp_path, run, chromium, screen=camera.PHONE)

    assert seen["screen"] == [360, 640, 3]
    assert seen["mouse"] == (180, 320), "the pointer starts in the middle of the phone's screen"
    assert {_png_size(shot.file.read_bytes()) for shot in shots} == {(1080, 1920)}
    caption = seen["caption"]
    assert caption["bottom"] == pytest.approx(640 - 140, abs=1), "above the foot a vertical video's player covers"
    assert caption["top"] >= 640 - camera.PHONE.band, "in the band a step keeps what it points at above"
    assert 0 < caption["left"] < caption["right"] < 360
    assert seen["above the captions"] == pytest.approx(330 + 20, abs=1), "in view: not scrolled to"
    assert seen["over the captions"] == pytest.approx(320, abs=4), "scrolled to the middle"
    x, y = (float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", seen["pointer"]))
    assert (x + 17, y + 17) == pytest.approx(seen["at"], abs=1), "a fingertip, drawn round its point"


def test_a_phones_screen_takes_no_zoom_no_thumbnail_and_no_youtube_cut(tmp_path: Path) -> None:
    async def run(s: Studio) -> None:
        return None

    lesson: dict[str, Any] = {"page": PAGE, "title": {"title": ""}, "narration": {}, "run": run, "app": _Site()}

    with pytest.raises(ValueError, match="zooms on the landscape screen only"):
        Lesson(**lesson, screen=camera.PHONE, zoom=2.0)
    with pytest.raises(ValueError, match="thumbnail is composed for a lesson on the landscape screen only"):
        Lesson(**lesson, screen=camera.PHONE, thumbnail={"title": "Your first note"})
    phone = Lesson(**lesson, screen=camera.PHONE)
    with pytest.raises(ValueError, match="keeps its captions in the picture"):
        asyncio.run(studio.record(phone, tmp_path, youtube=True))
    assert not list(tmp_path.iterdir()), "refused before anything is written"
    assert Lesson(**lesson, zoom=2.0, thumbnail={"title": "Your first note"}).screen == camera.LANDSCAPE


def test_a_cut_leaves_out_of_the_video_what_its_steps_take_while_the_page_runs_on(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.sleep(500)
        seen["page before"] = await s.page.evaluate("performance.now()")
        before = s.clock()
        async with s.cut():
            await s.sleep(3000)
        seen["through the cut"] = s.clock() - before
        seen["page after"] = await s.page.evaluate("performance.now()")
        await s.sleep(500)
        seen["clock"] = s.clock()

    shots = _filmed(tmp_path, run, chromium)

    video = sum(shot.frames for shot in shots) / studio.FPS
    assert seen["through the cut"] == pytest.approx(0, abs=0.05), "the video's clock stands still through it"
    assert seen["page after"] - seen["page before"] == pytest.approx(3000, abs=50), "the page's time ran on through it"
    assert video == pytest.approx(seen["clock"], abs=0.05), "the video is as long as its clock says"
    assert video < 2.0


class _LosingCDP:
    """A page whose time moves on but whose answers are lost, as when it goes to another page mid-frame:
    the answer to the first ``lost`` asks for the page's time to move on never comes."""

    def __init__(self, lost: int) -> None:
        self.lost = lost
        self.policies: list[str] = []
        self.waiting: list[Callable[[Any], None]] = []

    def once(self, event: str, handler: Callable[[Any], None]) -> None:
        self.waiting.append(handler)

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "HeadlessExperimental.beginFrame":
            await asyncio.Event().wait()
        assert params is not None
        self.policies.append(params["policy"])
        if len(self.policies) > self.lost:
            asyncio.get_running_loop().call_soon(lambda: [handler(None) for handler in self.waiting])
        return {"virtualTimeTicksBase": 1000.0}


@pytest.mark.parametrize(
    ("stuck", "lost", "policies"),
    [
        (False, 2, ["pauseIfNetworkFetchesPending", "advance", "advance"]),
        (False, 99, ["pauseIfNetworkFetchesPending"] + ["advance"] * (1 + film.ASKS)),
        (True, 1, ["advance", "advance"]),
        (True, 99, ["advance"] * (1 + film.ASKS)),
    ],
    ids=["answered late", "never answered", "stuck, answered late", "stuck, never answered"],
)
def test_a_frame_whose_answer_is_lost_asks_again_and_never_waits_for_ever(
    monkeypatch: pytest.MonkeyPatch, stuck: bool, lost: int, policies: list[str]
) -> None:
    monkeypatch.setattr(film, "STUCK", 0.05)
    cdp = _LosingCDP(lost)
    painting = film.Film(cdp)  # type: ignore[arg-type]
    if stuck:
        # A request open longer than STUCK: a stream, which the page's time runs on past.
        painting._open["stream"] = time.monotonic() - 10

    asyncio.run(asyncio.wait_for(painting._advance(), 5))

    assert cdp.policies == policies


def test_a_frame_chromium_never_paints_stops_the_film_with_that_said(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(film, "PAINT_SECONDS", 0.05)
    painting = film.Film(_LosingCDP(0))  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match="Chromium painted no frame in 0.05 s of asking"):
        asyncio.run(asyncio.wait_for(painting._begin({"interval": 1000 / 60}), 5))


def _lesson(**fields: Any) -> Lesson:
    """A lesson with nothing to film, its fields as ``fields`` says."""

    async def run(s: Studio) -> None:
        return None

    return Lesson(
        **{
            "page": PAGE,
            "title": {"kicker": "Pageant", "title": "A film", "sub": ""},
            "narration": {},
            "run": run,
            "app": _Site(),
            **fields,
        }
    )


def test_a_lesson_with_none_of_the_options_of_a_film_is_the_tutorial_it_always_was() -> None:
    lesson = _lesson()

    assert (lesson.title_card, lesson.pointer, lesson.captions_drawn) == (True, True, True)
    assert lesson.music is music.compose, "the bed it always had"
    assert lesson.duck == mixdown.DUCK == 1.0
    assert lesson.page_clock is None
    assert lesson.voice == "af_heart"
    assert not studio._has_sound(lesson), "a lesson that says nothing has no sound, as it always had none"


@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        ({"voice": {}}, "needs a voice with a weight above zero"),
        ({"voice": {"am_onyx": 0.0}}, "needs a voice with a weight above zero"),
        ({"voice": {"am_onyx": -1.0}}, "weight of am_onyx in a blend is a number of zero or more"),
        ({"voice": {"am_onyx": float("nan")}}, "weight of am_onyx in a blend is a number of zero or more"),
        ({"duck": 6.5}, "ducked from 0 .* to 6 times"),
        ({"duck": -0.5}, "ducked from 0 .* to 6 times"),
        ({"duck": float("nan")}, "ducked from 0 .* to 6 times"),
        ({"page_clock": ""}, "page_clock is the name of a function"),
        ({"page_clock": "   "}, "page_clock is the name of a function"),
        ({"page_clock": 3}, "page_clock is the name of a function"),
    ],
    ids=[
        "no voice",
        "no weight",
        "a negative weight",
        "a weight that is not a number",
        "too deep a duck",
        "a duck under 0",
        "a duck that is not a number",
        "no page clock",
        "a blank page clock",
        "a page clock that is not a name",
    ],
)
def test_a_lesson_is_refused_what_the_voice_the_mix_and_the_page_cannot_take(
    fields: dict[str, Any], problem: str
) -> None:
    with pytest.raises(ValueError, match=problem):
        _lesson(**fields)


@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        ({"pictures": {"wave": Path("wave.gif")}}, r"pictures\['wave'\] is wave.gif: a picture is an SVG, PNG"),
        ({"pictures": {"wave": Path("wave")}}, r"pictures\['wave'\] is wave: a picture is an SVG, PNG"),
        (
            {"title": {"kicker": "", "title": "A card", "sub": "", "picture": "bow"}},
            "The title card names the picture 'bow', which Lesson.pictures does not hold",
        ),
        (
            {"thumbnail": {"title": "A *thumbnail*", "picture": "bow"}},
            "The thumbnail names the picture 'bow', which Lesson.pictures does not hold",
        ),
    ],
    ids=["a gif", "no suffix", "a title card's unknown picture", "a thumbnail's unknown picture"],
)
def test_a_lesson_is_refused_a_picture_it_cannot_show(fields: dict[str, Any], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        _lesson(**{"pictures": {"wave": Path("wave.svg")}, **fields})


def test_a_lessons_pictures_are_looked_for_when_a_card_draws_one_not_when_it_is_made() -> None:
    lesson = _lesson(
        pictures={"wave": Path("not-there.SVG"), "bow": Path("bow.jpeg")},
        title={"kicker": "", "title": "A card", "sub": "", "picture": "wave"},
        thumbnail={"title": "A *thumbnail*", "picture": "bow"},
    )
    assert set(lesson.pictures) == {"wave", "bow"}, "a suffix in capitals is the same suffix"


def test_a_picture_is_handed_over_as_a_data_address_of_its_own_type(tmp_path: Path) -> None:
    for name, kind in (
        ("a.svg", "image/svg+xml"),
        ("b.PNG", "image/png"),
        ("c.jpg", "image/jpeg"),
        ("d.webp", "image/webp"),
    ):
        (tmp_path / name).write_bytes(b"picture")
        lesson = _lesson(pictures={"it": tmp_path / name})
        assert studio.picture_address(lesson, "it") == f"data:{kind};base64,cGljdHVyZQ=="


@pytest.mark.parametrize("given", [3, ["track.wav"], b"track.wav", {"file": "track.wav"}])
def test_a_lessons_music_is_refused_unless_it_is_none_a_path_or_a_function(given: object) -> None:
    with pytest.raises(TypeError, match="music is None, the path of an audio file, or a function of a length"):
        _lesson(music=given)


def test_a_lessons_music_voice_and_clock_are_taken_as_they_are_given(tmp_path: Path) -> None:
    def score(seconds: float) -> np.ndarray:
        return np.zeros((int(seconds * 48_000), 2))

    for given in (None, "track.wav", tmp_path / "track.wav", score, music.compose):
        assert _lesson(music=given).music is given, "a path is looked for when the lesson is recorded, not made"
    blend = {"am_onyx": 0.6, "am_michael": 0.4}
    lesson = _lesson(voice=blend, duck=0.5, page_clock="window.scene.render")
    assert (lesson.voice, lesson.duck, lesson.page_clock) == (blend, 0.5, "window.scene.render")


def test_a_music_file_that_is_not_there_is_refused_before_anything_is_recorded(tmp_path: Path) -> None:
    gone = tmp_path / "gone.wav"

    for given in (gone, str(gone)):
        with pytest.raises(FileNotFoundError, match="There is no file for the lesson's music at .*gone.wav"):
            asyncio.run(studio.record(_lesson(music=given), tmp_path))
    assert not list(tmp_path.iterdir()), "no folder, no work folder, no browser"


@pytest.mark.parametrize(
    ("title", "headline"),
    [
        (
            {"kicker": "Notebook · lesson 1", "title": "Your first note", "sub": ""},
            "Notebook · lesson 1: Your first note",
        ),
        ({"kicker": "", "title": "A film"}, "A film"),
        ({"title": "A film"}, "A film"),
        ({"kicker": "Notebook"}, "Notebook"),
        ({}, ""),
    ],
    ids=["a tutorial's", "no kicker", "no kicker given", "no title", "neither"],
)
def test_the_video_is_named_by_its_cards_kicker_and_title_or_whichever_the_lesson_gave(
    title: dict[str, str], headline: str
) -> None:
    assert studio._headline(_lesson(title=title)) == headline


@pytest.mark.parametrize(
    ("narrated", "given", "sound"),
    [
        (False, music.compose, False),
        (True, music.compose, True),
        (True, None, True),
        (False, None, False),
        (False, lambda seconds: np.zeros((int(seconds * 48_000), 2)), True),
        (False, "track.wav", True),
        (True, "track.wav", True),
    ],
    ids=[
        "no lines and the bed: silent, as ever",
        "lines and the bed",
        "lines and no music",
        "no lines and no music",
        "music of its own and no lines",
        "a music file and no lines",
        "a music file and lines",
    ],
)
def test_a_film_has_sound_when_it_has_lines_to_speak_or_music_of_its_own(
    narrated: bool, given: music.Score, sound: bool
) -> None:
    narration = {"intro": {"text": "A line."}} if narrated else {}

    assert studio._has_sound(_lesson(narration=narration, music=given)) is sound


@pytest.mark.parametrize("given", [music.compose, None, music.Seeded()], ids=["the bed", "no music", "a seeded bed"])
def test_a_film_with_no_lines_has_sound_for_its_clicks_and_its_typing(given: music.Score) -> None:
    lesson = _lesson(music=given)

    assert studio._has_sound(lesson, ticks=True), "a click or a key typed is heard, whatever plays under it"


def _calls_of(seen: dict[str, Any]) -> list[float]:
    """The times the page was drawn at, in the order it was called with them."""

    calls: list[float] = seen["calls"]
    return calls


def test_the_page_is_drawn_for_every_frame_of_the_video_from_time_0_by_the_lessons_clock(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.film.frames(40)
        seen["calls"] = await s.page.evaluate("window.calls")

    _rehearse(tmp_path, run, chromium, app=_Site("scripted"), page_clock="window.render")

    calls = _calls_of(seen)
    assert len(calls) >= 40
    # One call a frame, from 0, a sixtieth of a second apart: nothing drawn for a time before the video.
    assert calls == [n / 60 for n in range(len(calls))]


def test_a_page_with_no_clock_is_never_called(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.film.frames(20)
        seen["calls"] = await s.page.evaluate("window.calls")

    _rehearse(tmp_path, run, chromium, app=_Site("scripted"))

    assert seen["calls"] == [], "the page runs on the film's time, as a product's does"


def test_a_cut_holds_the_pages_time_and_the_frame_after_it_goes_on_from_the_one_before(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.film.frames(10)
        async with s.cut():
            await s.film.frames(20)
        await s.film.frames(10)
        seen["calls"] = await s.page.evaluate("window.calls")

    _rehearse(tmp_path, run, chromium, app=_Site("scripted"), page_clock="window.render")

    calls = _calls_of(seen)
    times = sorted(set(calls))
    assert calls == sorted(calls), "the time never goes back"
    assert times == [n / 60 for n in range(len(times))], "and never jumps: the video has no frame for a cut's seconds"
    assert len(calls) - len(times) >= 18, "the frames of the cut drew the time it stood at, over and over"


def test_the_video_waits_for_a_page_whose_function_is_not_there_yet(tmp_path: Path, chromium: str | None) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        seen["page time"] = await s.page.evaluate("performance.now()")
        await s.film.frames(10)
        seen["calls"] = await s.page.evaluate("window.calls")

    # The page defines window.render 300 ms after it loads, in the page's time, which is the film's frames.
    _rehearse(tmp_path, run, chromium, app=_Site("scripted?late=300"), page_clock="window.render", title_card=False)

    assert seen["page time"] >= 300, "the video started once there was a function to draw it with"
    calls = _calls_of(seen)
    assert calls[0] == 0, "and its first frame is time 0, not the time the function turned up at"
    assert calls == [n / 60 for n in range(len(calls))]


def test_a_page_that_never_has_the_function_stops_the_recording_with_that_said(
    tmp_path: Path, chromium: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(studio, "WAIT_SECONDS", 1)

    async def run(s: Studio) -> None:
        raise AssertionError("the video never starts, so no step runs")

    # A page drawn by window.render, named as window.rendr: the lesson's steps would film an undrawn page.
    with pytest.raises(RuntimeError, match=r"The page has no function window\.rendr 1 s after it loaded"):
        _rehearse(tmp_path, run, chromium, app=_Site("scripted"), page_clock="window.rendr")


def test_a_page_that_has_no_such_function_is_left_as_it_is_until_the_film_is_on_one_that_has(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        home = s.page.url.rsplit("/", 1)[0] + "/"
        await s.film.frames(10)
        await s.page.goto(home + "b")
        await s.film.frames(20)
        seen["elsewhere"] = await s.page.evaluate("typeof window.render")
        await s.page.goto(home + "scripted")
        await s.film.frames(10)
        seen["calls"] = await s.page.evaluate("window.calls")
        seen["clock"] = s.clock()

    _rehearse(tmp_path, run, chromium, app=_Site("scripted"), page_clock="window.render")

    assert seen["elsewhere"] == "undefined", "no function there, and no failure for it"
    calls = _calls_of(seen)
    assert calls, "drawn again on the page that has the function"
    first = round(calls[0] * 60)
    assert first >= 30, "at the film's time by then, not from 0 again"
    assert calls == [(first + n) / 60 for n in range(len(calls))]
    assert calls[-1] == pytest.approx(seen["clock"], abs=2 / 60)


def test_a_clock_that_throws_stops_the_recording_with_what_it_said_and_when(
    tmp_path: Path, chromium: str | None
) -> None:
    async def run(s: Studio) -> None:
        await s.film.frames(60)

    with pytest.raises(
        RuntimeError, match=r"The page's clock, window\.render, failed at 0\.1 s: .*the page cannot draw 0\.1"
    ):
        _rehearse(tmp_path, run, chromium, app=_Site("scripted?fail=0.1"), page_clock="window.render")


def test_a_clock_that_never_answers_stops_the_recording_with_that_said(
    tmp_path: Path, chromium: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(studio, "PAINT_SECONDS", 0.5)

    async def run(s: Studio) -> None:
        await s.film.frames(60)

    with pytest.raises(RuntimeError, match=r"The page did not answer its clock, window\.render, in 0\.5 s"):
        _rehearse(tmp_path, run, chromium, app=_Site("scripted?stall"), page_clock="window.render")


@pytest.mark.parametrize("title_card", [True, False], ids=["opens on its card", "opens on the page"])
def test_a_lesson_opens_on_its_title_card_unless_it_says_otherwise(
    tmp_path: Path, chromium: str | None, title_card: bool
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.page.wait_for_function(STILL)
        seen["card"] = (await s.page.evaluate(READ))["card"]

    _rehearse(tmp_path, run, chromium, title_card=title_card)

    assert seen["card"] == ("The studio's steps" if title_card else None)


#: Counts the ripples the overlay draws for a click from now on, as it draws each: by an animation of its own.
COUNT_RIPPLES = """() => {
  const root = [...document.documentElement.children].find((el) => el.style.zIndex === "2147483000");
  const ripple = root.children[1];
  const animate = ripple.animate;
  window.ripples = 0;
  ripple.animate = function (...args) { window.ripples += 1; return animate.apply(this, args); };
}"""


@pytest.mark.parametrize("pointer", [True, False], ids=["draws the pointer", "draws none"])
def test_a_lesson_draws_the_pointer_and_a_clicks_ripple_unless_it_says_otherwise(
    tmp_path: Path, chromium: str | None, pointer: bool
) -> None:
    seen: dict[str, Any] = {}

    async def setup(s: Studio) -> None:
        # What the page hears of the mouse from here on, the studio's own moves included.
        await s.page.evaluate("window.moves = 0; addEventListener('mousemove', () => { window.moves += 1; })")

    async def run(s: Studio) -> None:
        seen["moves before the first step"] = await s.page.evaluate("window.moves")
        await s.card(None)
        await s.page.evaluate(COUNT_RIPPLES)
        await s.click(s.page.locator("#hero"))
        await s.page.wait_for_function(STILL)
        seen["pointer"] = (await s.page.evaluate(READ))["pointer"]
        seen["ripples"] = await s.page.evaluate("window.ripples")
        seen["clicked"] = await s.page.evaluate("window.clicked")
        seen["moves after"] = await s.page.evaluate("window.moves")
        await s.click(s.page.locator("#to-b"))
        await s.arrive("**/b")
        await s.page.wait_for_function(STILL)
        seen["pointer on the next page"] = (await s.page.evaluate(READ))["pointer"]

    _rehearse(tmp_path, run, chromium, pointer=pointer, setup=setup)

    assert seen["clicked"] == 1, "the click goes to the page, drawn or not"
    assert seen["moves after"] > 0, "and so does the mouse, as the step moves it"
    assert (seen["pointer"] is not None, seen["pointer on the next page"] is not None) == (pointer, pointer)
    assert seen["ripples"] == (1 if pointer else 0)
    assert (seen["moves before the first step"] > 0) is pointer, (
        "the pointer is put in the middle, or the mouse left alone"
    )


def test_a_lesson_that_draws_no_captions_still_logs_each_line_and_draws_the_rest(
    tmp_path: Path, chromium: str | None
) -> None:
    seen: dict[str, Any] = {}

    async def run(s: Studio) -> None:
        await s.card(None)
        await s.chapter("1 · Sell")
        await s.say("A line the page does not draw.", 0)
        await s.page.wait_for_function(STILL)
        seen.update(await s.page.evaluate(READ))
        seen["logged"] = [caption.text for caption in s.captions]

    _rehearse(tmp_path, run, chromium, captions_drawn=False)

    assert seen["caption"] is None, "none is drawn into the picture"
    assert seen["label"] == "1 · Sell", "what else is on screen still is"
    assert seen["logged"] == ["A line the page does not draw."], "the captions file has the line all the same"


class _PaintingCDP:
    """A page that paints what it is asked to: each frame's picture says which frame it is, and each move of the
    page's time on is answered at once, as Chromium's budget running out."""

    def __init__(self) -> None:
        self.painted = 0
        self.waiting: list[Callable[[Any], None]] = []

    def on(self, event: str, handler: Callable[[Any], None]) -> None:
        return None

    def once(self, event: str, handler: Callable[[Any], None]) -> None:
        self.waiting.append(handler)

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "Emulation.setVirtualTimePolicy":
            assert params is not None
            if params["policy"] != "pause":
                waiting, self.waiting = self.waiting, []
                asyncio.get_running_loop().call_soon(lambda: [handler(None) for handler in waiting])
            return {"virtualTimeTicksBase": 1000.0}
        if method == "HeadlessExperimental.beginFrame":
            self.painted += 1
            return {"screenshotData": base64.b64encode(f"frame {self.painted}".encode()).decode()}
        return {}


async def _rolled(folder: Path, *, inside: bool) -> dict[str, Any]:
    """A film rolled after its fourth frame, from inside the hook of the fifth, or from a step that waited for the
    fourth: the first frame it kept, and whether the film was rolling as that frame was drawn (as its hook ran)."""

    folder.mkdir()
    painting = film.Film(_PaintingCDP(), folder)  # type: ignore[arg-type]
    rolling: dict[int, bool] = {}

    async def before(number: int) -> None:
        if inside and number == 5:
            painting.roll()
        rolling[number] = painting.rolling

    painting.before = before
    await painting.start()
    try:
        await painting.until(4)
        if not inside:
            painting.roll()
        await painting.until(8)
    finally:
        await painting.stop()
    first = int(painting.shots[0].file.read_bytes().split()[1])
    return {"first kept": first, "drawn while rolling": rolling[first], "kept": len(painting.shots)}


def test_a_film_rolled_inside_its_hook_keeps_first_the_frame_drawn_after_it_rolled(tmp_path: Path) -> None:
    # Called from a hook, ``roll`` keeps the frame that hook is for, and the hook goes on to draw the page for it.
    inside = asyncio.run(_rolled(tmp_path / "inside", inside=True))

    assert inside["first kept"] == 5
    assert inside["drawn while rolling"] is True


def test_a_film_rolled_from_a_step_keeps_first_the_frame_already_drawn_before_it_rolled(tmp_path: Path) -> None:
    # Called from a step, it keeps the frame in flight, whose hook has run: a page drawn by its time shows the
    # time before the first one, as the first frame of the video. This is why the studio starts its video in the hook.
    outside = asyncio.run(_rolled(tmp_path / "outside", inside=False))

    assert outside["first kept"] == 5
    assert outside["drawn while rolling"] is False


def _ffmpeg_read(*arguments: str) -> bytes:
    """What ffmpeg writes to its standard output for ``arguments``: raw pictures, as ``-f rawvideo`` makes them."""

    done = subprocess.run(  # noqa: S603 -- ffmpeg, with arguments this test spells
        ["ffmpeg", "-v", "error", *arguments, "-f", "rawvideo", "-"],  # noqa: S607
        capture_output=True,
        check=True,
    )
    return done.stdout


def _frame_codes(picture: Path) -> list[int]:
    """The number each frame of ``picture`` (a video, or a poster) shows, read back from ``SCRIPTED``'s eight cells:
    -1 for a frame whose cells are not all black or white, as a page not yet drawn leaves them grey."""

    cells = _ffmpeg_read("-i", str(picture), "-vf", "scale=8:1:flags=area,format=gray")
    codes = []
    for at in range(0, len(cells), 8):
        frame = cells[at : at + 8]
        if any(64 < cell < 192 for cell in frame):
            codes.append(-1)
        else:
            codes.append(sum(int(cell >= 192) << (7 - bit) for bit, cell in enumerate(frame)))
    return codes


def _brightness(picture: Path) -> int:
    """How light the first frame of ``picture`` is on average, from 0 (black) to 255."""

    return _ffmpeg_read("-i", str(picture), "-vf", "scale=1:1:flags=area,format=gray", "-frames:v", "1")[0]


def _has_audio(video: Path) -> bool:
    """Whether ``video`` has a sound track."""

    done = subprocess.run(  # noqa: S603 -- ffmpeg, with arguments this test spells
        ["ffmpeg", "-hide_banner", "-i", str(video)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return "Audio:" in done.stderr


def _score(seconds: float) -> np.ndarray:
    """Music of a lesson's own: a steady stereo tone near full scale, as long as it is asked to be."""

    t = np.arange(int(seconds * 48_000)) / 48_000
    tone = np.sin(2 * np.pi * 220 * t) * 0.9
    return np.stack([tone, tone], axis=1)


def _work_of(out: Path) -> Path:
    """The work folder a recording kept in ``out`` (``keep_work``)."""

    [work] = [folder for folder in out.iterdir() if folder.name.startswith("studio-steps-")]
    return work


def test_the_list_a_video_is_encoded_from_names_a_file_once_for_each_frame_it_is_held(tmp_path: Path) -> None:
    a, b = tmp_path / "a.jpg", tmp_path / "b.jpg"

    listed = film.concat([film.Shot(a), film.Shot(b, 3), film.Shot(a, 2)])

    assert listed == f"file '{a}'\n" + f"file '{b}'\n" * 3 + f"file '{a}'\n" * 2, "no time, and no frame more"


needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None and not REQUIRED, reason="a recording is encoded by ffmpeg, which is not on the PATH"
)


@needs_ffmpeg
def _colours_read_as_bt709(video: Path) -> list[tuple[int, int, int]]:
    """The first frame's colour at the middle of each of ``PATCHES``, decoded as BT.709 in TV range whatever the
    file is tagged: as HD is wherever a player reads no tag."""

    frame = _ffmpeg_read(
        *("-i", str(video), "-vf", "scale=in_color_matrix=bt709:in_range=tv:out_range=pc,format=rgb24"),
        *("-frames:v", "1"),
    )
    width = 1920
    return [tuple(frame[(540 * width + width * (2 * at + 1) // 12) * 3 :][:3]) for at in range(len(PATCHES))]  # type: ignore[misc]


@needs_ffmpeg
def test_a_page_of_colour_patches_reads_back_within_3_of_255_decoded_as_bt709_and_is_tagged_so(
    tmp_path: Path, chromium: str | None
) -> None:
    async def run(s: Studio) -> None:
        await s.sleep(600)

    staged = _lesson(
        run=run,
        app=_Site("patches"),
        title_card=False,
        pointer=False,
        music=None,
        captions_drawn=False,
    )

    made = asyncio.run(studio.record(staged, tmp_path, chromium=chromium))

    for read, patch in zip(_colours_read_as_bt709(Path(made["video"])), PATCHES, strict=True):
        wanted = tuple(int(patch[at : at + 2], 16) for at in (1, 3, 5))
        assert max(abs(a - b) for a, b in zip(read, wanted, strict=True)) <= 3, (patch, read)
    quality = json.loads((Path(made["bundle"]) / report.JSON).read_text(encoding="utf-8"))["encoding"]
    assert [quality[key] for key in ("color_space", "color_primaries", "color_transfer", "color_range")] == [
        "bt709",
        "bt709",
        "bt709",
        "tv",
    ]
    assert quality["level"] == "4.2"
    assert quality["longest_keyframe_gap"] <= 2.0


@needs_ffmpeg
def test_a_film_drawn_by_its_pages_clock_has_the_page_at_n_over_60_in_its_frame_n(
    tmp_path: Path, chromium: str | None
) -> None:
    async def run(s: Studio) -> None:
        await s.say("A line for the captions file only.", 500)
        # The page's time runs on through a cut; the video's does not, and the page is drawn by the video's.
        async with s.cut():
            await s.sleep(400)
        await s.sleep(500)

    staged = _lesson(
        run=run,
        app=_Site("scripted"),
        title={"kicker": "", "title": "A page on a clock", "sub": ""},
        title_card=False,
        pointer=False,
        captions_drawn=False,
        music=None,
        page_clock="window.render",
    )

    made = asyncio.run(studio.record(staged, tmp_path, chromium=chromium, keep_work=True))

    video, folder = Path(made["video"]), Path(made["bundle"])
    assert "duration" not in (_work_of(tmp_path) / "frames.txt").read_text(), "encoded a file for each frame"
    codes = _frame_codes(video)
    assert len(codes) == made["frames"] > 60
    # Not one frame grey (the page before it was drawn), repeated or dropped: frame n of the video is the page at n/60.
    assert codes == list(range(len(codes)))
    assert _frame_codes(folder / bundle.COVER) == [0], "the poster is the video's first frame, the page at time 0"
    assert not _has_audio(video), "no lines and no music of its own: no sound, as a tutorial with none has none"
    assert "A line for the captions file only." in (folder / bundle.CAPTIONS).read_text(encoding="utf-8")
    assert made["captions"] == 1
    # A film with no kicker is named by its title alone, in its report as in its file.
    assert (folder / report.MARKDOWN).read_text(encoding="utf-8").startswith("# A page on a clock\n")


def _listed_frames(frames_txt: Path) -> list[Path]:
    """The file of each frame of the video, as the list it was encoded from holds them, in either form the
    list has had: one line a frame, or a file and its seconds (the last file named again, with no seconds)."""

    files: list[Path] = []
    for line in frames_txt.read_text(encoding="utf-8").splitlines():
        if line.startswith("file "):
            files.append(Path(line[len("file '") : -1]))
        elif line.startswith("duration "):
            files[-1:] = files[-1:] * round(float(line.split()[1]) * film.FPS)
    if "duration " in frames_txt.read_text(encoding="utf-8"):
        files.pop()
    return files


@needs_ffmpeg
def test_a_tutorials_video_is_the_frames_its_film_kept_in_order(tmp_path: Path, chromium: str | None) -> None:
    async def run(s: Studio) -> None:
        await s.sleep(1500)

    staged = _lesson(
        run=run,
        app=_Site("counting"),
        title_card=False,
        pointer=False,
        captions_drawn=False,
        music=None,
    )
    assert staged.page_clock is None, "a tutorial: the page runs on its own time"

    made = asyncio.run(studio.record(staged, tmp_path, chromium=chromium, keep_work=True))

    kept = _listed_frames(_work_of(tmp_path) / "frames.txt")
    assert len(kept) == made["frames"] > 60
    shown = {file: _frame_codes(file)[0] for file in set(kept)}
    assert len(set(shown.values())) > 60, "a page in motion: most frames are a shot of their own"
    # Each frame of the video is the frame the film kept for it: none repeated, none skipped, none late.
    assert _frame_codes(Path(made["video"])) == [shown[file] for file in kept]


@needs_ffmpeg
@pytest.mark.parametrize(("title_card", "dark"), [(True, True), (False, False)], ids=["a tutorial's", "a film's"])
def test_a_recording_opens_on_its_title_card_and_has_it_for_its_poster_unless_the_lesson_says(
    tmp_path: Path, chromium: str | None, title_card: bool, dark: bool
) -> None:
    async def run(s: Studio) -> None:
        await s.sleep(300)

    made = asyncio.run(
        studio.record(_lesson(run=run, title_card=title_card), tmp_path, chromium=chromium, keep_work=True)
    )

    video, folder = Path(made["video"]), Path(made["bundle"])
    assert "duration " not in (_work_of(tmp_path) / "frames.txt").read_text(), "encoded a file for each frame"
    # The title card is dark; the page it covers is white.
    assert (_brightness(folder / bundle.COVER) < 100) is dark
    assert (_brightness(video) < 100) is dark, "the poster is the first frame of the video"
    assert not _has_audio(video), "a lesson with no lines and the bed it always had is silent, as ever"


@needs_ffmpeg
def test_a_film_with_no_voice_has_its_clicks_and_its_typing_for_its_sound(tmp_path: Path, chromium: str | None) -> None:
    async def run(s: Studio) -> None:
        await s.card(None)
        await s.page.goto(s.page.url + "bar")
        await s.arrive("**/bar")
        await s.type(s.page.locator("#notes"), "abc")
        await s.sleep(500)

    staged = _lesson(run=run, music=None)

    made = asyncio.run(studio.record(staged, tmp_path, chromium=chromium))

    video = Path(made["video"])
    assert (made["keys"], _has_audio(video)) == (3, True), "an audio stream with the ticks in it, and no music"
    assert report.measure_loudness(video).true_peak > -6, "a few ticks, raised as far as their peak leaves room"


@needs_ffmpeg
def test_a_film_with_music_of_its_own_and_no_voice_has_that_music_for_its_sound(
    tmp_path: Path, chromium: str | None
) -> None:
    asked: list[float] = []

    def score(seconds: float) -> np.ndarray:
        asked.append(seconds)
        return _score(seconds)

    async def run(s: Studio) -> None:
        await s.sleep(800)

    staged = _lesson(run=run, music=score)

    made = asyncio.run(studio.record(staged, tmp_path, chromium=chromium))

    video = Path(made["video"])
    assert asked == [pytest.approx(made["frames"] / 60 + 1)], "asked once, for the video and a second more"
    assert _has_audio(video)
    assert report.measure_loudness(video).integrated == pytest.approx(loudness.WEB, abs=1.0)


@needs_ffmpeg
def test_a_voiced_film_is_spoken_in_its_blend_and_mixed_with_the_music_and_the_duck_its_lesson_names(
    tmp_path: Path, chromium: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    voices: list[narrate.Voice] = []

    def speak(
        lines: Mapping[str, Mapping[str, str]], voice: narrate.Voice, pronounce: Any = None, **_: Any
    ) -> dict[str, Any]:
        # Kokoro's model is not needed to see who is asked to speak, or what is done with the words.
        voices.append(voice)
        clips = {}
        for key in lines:
            clip = tmp_path / f"{key}.wav"
            t = np.arange(24_000) / 24_000
            with wave.open(str(clip), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(24_000)
                out.writeframes((np.sin(2 * np.pi * 300 * t) * 0.5 * 32767).astype("<i2").tobytes())
            clips[key] = narrate.Clip(clip, 1.0)
        return clips

    mixes: list[dict[str, Any]] = []
    mix = mixdown.mix

    def mixing(*args: Any, **options: Any) -> None:
        mixes.append(options)
        mix(*args, **options)

    monkeypatch.setattr(narrate, "speak", speak)
    monkeypatch.setattr(mixdown, "mix", mixing)

    async def run(s: Studio) -> None:
        await s.say("intro")

    blend = {"am_onyx": 0.6, "am_michael": 0.4}
    staged = _lesson(run=run, narration={"intro": {"text": "A line, spoken."}}, voice=blend, music=_score, duck=0.5)

    made = asyncio.run(studio.record(staged, tmp_path / "out", chromium=chromium))

    assert [voice.shares for voice in voices] == [{"am_michael": 0.4, "am_onyx": 0.6}], (
        "the lines are spoken in the blend"
    )
    [given] = mixes
    assert (given["music"], given["duck"], given["level"]) == (_score, 0.5, mixdown.MUSIC_LEVEL), (
        "the mix is given the music, the duck and the level the lesson names"
    )
    assert (made["spoken"], _has_audio(Path(made["video"]))) == (1, True)


def _video_size(video: Path) -> tuple[int, int, str]:
    """``video``'s frame size and frame rate, as ffmpeg reads them."""

    done = subprocess.run(  # noqa: S603 -- ffmpeg, with arguments this test spells
        ["ffmpeg", "-hide_banner", "-i", str(video)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    found = re.search(r"Video: .*?, (\d+)x(\d+)[ ,].*?, (\d+(?:\.\d+)?) fps", done.stderr)
    assert found, done.stderr
    return int(found[1]), int(found[2]), found[3]


@needs_ffmpeg
@pytest.mark.parametrize(("chosen", "own", "cut"), [(None, loudness.WEB, loudness.YOUTUBE), (-18.0, -18.0, -18.0)])
def test_each_recording_is_mixed_for_where_it_plays_unless_the_lesson_chose_a_level(
    tmp_path: Path, chromium: str | None, chosen: float | None, own: float, cut: float
) -> None:
    async def run(s: Studio) -> None:
        await s.sleep(800)

    staged = _lesson(run=run, music=_score, loudness=chosen)

    made = {
        name: asyncio.run(studio.record(staged, tmp_path / "out", chromium=chromium, youtube=name == "cut"))
        for name in ("own", "cut")
    }

    for name, target in (("own", own), ("cut", cut)):
        quality = json.loads((Path(made[name]["bundle"]) / report.JSON).read_text(encoding="utf-8"))
        assert quality["loudness"]["target"] == target
        assert report.measure_loudness(Path(made[name]["video"])).integrated == pytest.approx(target, abs=1.0)


@needs_ffmpeg
def test_the_youtube_cut_is_1440p_and_the_lessons_own_recording_1080p(tmp_path: Path, chromium: str | None) -> None:
    async def run(s: Studio) -> None:
        await s.card(None)
        await s.page.goto(s.page.url + "bar")
        await s.arrive("**/bar")
        await s.spot(s.page.locator("#cart"), zoom=2.0)
        await s.film.seconds(camera.MOVE_SECONDS + 0.2)

    staged = _lesson(run=run, zoom=2.0, music=None)

    own = asyncio.run(studio.record(staged, tmp_path / "out", chromium=chromium))
    cut = asyncio.run(studio.record(staged, tmp_path / "out", chromium=chromium, youtube=True))

    assert _video_size(Path(own["video"])) == (1920, 1080, "60")
    assert _video_size(Path(cut["video"])) == (2560, 1440, "60")
    assert Path(cut["video"]).parent.parent.name == "youtube"
    quality = json.loads((Path(cut["bundle"]) / report.JSON).read_text(encoding="utf-8"))
    assert quality["size"] == "2560x1440"


def test_a_screen_painted_at_another_scale_is_still_the_landscape_screen() -> None:
    assert camera.YOUTUBE.landscape and camera.LANDSCAPE.landscape and not camera.PHONE.landscape
    assert camera.YOUTUBE.frame == (2560, 1440)
    assert film.crop(camera.YOUTUBE) == "crop=2560:1440:0:0" and film.crop(camera.LANDSCAPE) == film.CROP
    # A lesson filmed on it may zoom, and have a thumbnail, as one on the landscape screen may.
    _lesson(screen=camera.YOUTUBE, zoom=2.0, thumbnail={"title": "A *film*"})


@needs_ffmpeg
def test_a_thumbnail_is_kept_in_the_best_quality_within_youtubes_limit(tmp_path: Path) -> None:
    drawn = tmp_path / "thumbnail.png"
    noise = np.random.default_rng(1).integers(0, 255, (360, 640, 3), dtype=np.uint8)
    subprocess.run(  # noqa: S603 -- ffmpeg, with arguments this test spells
        ["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "640x360", "-i", "-", str(drawn)],  # noqa: S607
        input=noise.tobytes(),
        check=True,
    )
    out = tmp_path / "thumbnail.jpg"

    studio.keep_thumbnail(drawn, out, most=10**9)
    best = out.stat().st_size
    studio.keep_thumbnail(drawn, out, most=best // 2)

    assert out.stat().st_size <= best // 2 < best, "a lesser quality, as far as the limit takes it"
    with pytest.raises(RuntimeError, match="over 1,000 bytes at every quality"):
        studio.keep_thumbnail(drawn, out, most=1000)


class _Tone:
    """A product's own voice, as ``narrate.Speaker``: a tone, each word a tenth of a second a letter."""

    def __init__(self) -> None:
        self.said: list[tuple[str, float]] = []

    def identity(self, speed: float) -> str:
        return f"tone|{speed}"

    def say(self, words: str, path: Path, speed: float) -> narrate.Said:
        self.said.append((words, speed))
        times, at = [], 0.0
        for word in words.split():
            times.append((word, at, at + 0.1 * len(word) / speed))
            at += 0.1 * (len(word) + 1) / speed
        t = np.arange(round(at * 24_000)) / 24_000
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(24_000)
            out.writeframes((np.sin(2 * np.pi * 220 * t) * 0.4 * 32767).astype("<i2").tobytes())
        return narrate.Said(tuple(times), True)


@needs_ffmpeg
def test_a_voice_a_lesson_brings_speaks_it_in_its_language_with_kokoro_never_loaded(
    tmp_path: Path, chromium: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The voice's cache only: XDG_CACHE_HOME is where Playwright finds its browser on Linux.
    monkeypatch.setattr(narrate, "cache_folder", lambda: tmp_path / "cache" / "pageant")

    def never(self: narrate.Voice) -> Any:
        raise AssertionError("Kokoro was loaded")

    monkeypatch.setattr(narrate.Voice, "kokoro", never)
    tone = _Tone()

    async def run(s: Studio) -> None:
        await s.say("intro")

    staged = _lesson(
        run=run,
        narration={"intro": {"text": "Bonjour à tous.", "speed": 1.2}},
        voice=tone,
        speed=0.9,
        language="fr-fr",
        music=None,
    )

    made = asyncio.run(studio.record(staged, tmp_path / "out", chromium=chromium))

    assert tone.said == [("Bonjour à tous.", 1.2)], "the line's own speed over the lesson's"
    assert made["spoken"] == 1
    probe = subprocess.run(  # noqa: S603 -- ffmpeg, with arguments this test spells
        ["ffmpeg", "-hide_banner", "-i", made["video"]],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    assert re.search(r"Stream #0:\d(\[0x\w+\])?\(fra\): Audio", probe.stderr), probe.stderr
    quality = json.loads((Path(made["bundle"]) / report.JSON).read_text(encoding="utf-8"))
    assert quality["voice"]["words_timed"] == ["intro"]


@needs_ffmpeg
def test_a_long_spoken_line_is_cut_to_the_phrase_in_captions_vtt_each_cue_timed_by_its_words(
    tmp_path: Path, chromium: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(narrate, "cache_folder", lambda: tmp_path / "cache" / "pageant")
    line = "Sigrix is a marketplace for AI work: prompts, assistants, agents and more. You list what you built, and buyers pay for it."

    async def run(s: Studio) -> None:
        await s.say("long")

    staged = _lesson(run=run, narration={"long": {"text": line}}, voice=_Tone(), music=None)
    made = asyncio.run(studio.record(staged, tmp_path / "out", chromium=chromium))

    written = (Path(made["bundle"]) / "captions.vtt").read_text(encoding="utf-8")
    cues = [block.strip().split("\n")[2:] for block in written.split("\n\n")[1:] if block.strip()]
    assert len(cues) == 2
    assert all(len(row) <= 42 for cue in cues for row in cue) and all(len(cue) <= 2 for cue in cues)
    assert " ".join(row for cue in cues for row in cue) == line
    quality = json.loads((Path(made["bundle"]) / report.JSON).read_text(encoding="utf-8"))
    assert quality["captions"]["longest_cue"]["characters"] <= 84
    assert quality["captions"]["fastest_cue"]["characters_a_second"] > 0
    first, second = (block.split("\n")[1] for block in written.split("\n\n")[1:3])
    assert first.split(" --> ")[1] == second.split(" --> ")[0], "a cue ends as the next starts"


@pytest.mark.parametrize(
    ("fields", "says"),
    [
        ({"speed": 2.5}, "A lesson's speed is from 0.5 to 2"),
        ({"narration": {"a": {"text": "Hi.", "speed": 0.2}}}, "The line 'a''s speed is from 0.5 to 2"),
        ({"narration": {"a": {"text": "Hi.", "file": "no/such/take.wav"}}}, "names the file no/such/take.wav"),
        ({"voice": 7}, "A lesson's voice is a Kokoro voice's name, a blend of them, or a narrate.Speaker"),
    ],
    ids=["speed", "a line's speed", "a missing take", "not a voice"],
)
def test_a_lesson_refuses_a_voice_it_cannot_speak_in_as_it_is_made(fields: dict[str, Any], says: str) -> None:
    with pytest.raises((ValueError, TypeError), match=re.escape(says)):
        _lesson(**fields)
