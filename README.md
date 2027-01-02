# Pageant

Record a product's video lessons from the app itself, as code.

A lesson is a Python file: a table of everything it says, and its steps, each a highlight, a click,
a line typed or a command run. `pageant record` starts the product, drives its real page in
Chromium with a cursor, a spotlight and captions drawn over it, paints every frame of the video
itself, 60 a second, zooming in on what a step points at if the lesson asks, speaks every line with
a voice that runs on your computer over music made there, and writes a folder of the lesson's own:

| File | What it is |
| --- | --- |
| `video.mp4` | the video: 1080p, 60 fps, H.264 and AAC, with its chapters as markers desktop players show; each of its frames is the frame the film kept for it, in order (`pageant.film.concat`) |
| `cover.jpg` | its poster, which is the title card (the video's first frame, for a film with none) |
| `captions.vtt` | its captions: every line spoken, including those over a card |
| `chapters.vtt` | its chapters, for a web page's video player |
| `chapters.txt` | its chapters as lines for a YouTube description, which YouTube turns into chapters |
| `lesson.json` | its page on a learning site |

Because a lesson is code, it is recorded again in a few minutes when the product changes, and a
step the product no longer has (a button that moved, a label that changed) stops the recording
with an error, and a screenshot of the page, rather than letting a stale video out.

Pageant came out of [Bailey](https://github.com/sigrix-io/bailey)'s `lessons/`, which recorded
Bailey's four video lessons on [sigrix.io](https://sigrix.io/learn/tag/bailey) with this engine.

## Try it

You need Python 3.11 or later and ffmpeg on the `PATH`.

```bash
pip install "pageant[record] @ git+https://github.com/sigrix-io/pageant"
```

Pageant is not on PyPI yet (0.1.0 is unreleased), so `pip install "pageant[record]"` finds
nothing; this installs it from GitHub, and `pageant @ git+https://github.com/sigrix-io/pageant`
alone leaves the `record` extra out (below).

```bash
playwright install chromium
```

(which installs Chromium's headless shell too, what Pageant records with)

```bash
pageant example notebook
```

```bash
pageant record notebook/lesson.py
```

`pageant example` writes the example lesson into `notebook/`: Notebook, a one-page app the package
ships, filmed in three chapters. Recording it takes a minute or two and writes
`notebook/out/first-note/`. The first recording fetches the voice,
[Kokoro](https://github.com/thewh1teagle/kokoro-onnx) (Apache-2.0, about 190 MB with its voices), from that
project's release on GitHub, checks it against the SHA-256 in `narrate.py`, and keeps it in
`~/.cache/pageant/` with every line it speaks, so a lesson recorded again speaks nothing it has
spoken before.

`import pageant` needs only the standard library: a project that packs its lessons or writes
their YouTube text installs `pageant` alone, and only recording takes the `record` extra
(Playwright, Kokoro and numpy).

## A lesson

```python
from pathlib import Path

import pages

from pageant.apps import StaticSite
from pageant.studio import Lesson, Mark, Studio

SITE = Path(__file__).resolve().parent / "site"

NARRATION = {
    "title": {"text": "Notebook, lesson one: your first note."},
    "page": {"text": "This is Notebook: a box to write a note in, and the notes you have kept."},
    "add": {"text": "Then add it."},
}


async def run(s: Studio) -> None:
    await s.voice("title", 300)  # spoken over the title card
    await s.card(None, 700)  # lift it
    await s.chapter("The page")  # a label on screen, and a chapter of the video
    await s.say("page")  # a caption, held as long as its voice
    await s.spot(s.page.locator("#notes"))  # dim everything else
    await s.click(s.page.get_by_role("button", name="Add note"))


LESSON = Lesson(
    page=pages.FIRST_NOTE,
    title={"kicker": "Notebook · lesson 1", "title": "Your first note", "sub": "Pageant's example lesson"},
    narration=NARRATION,
    run=run,
    app=StaticSite(SITE, ready="#notes"),
    mark=Mark("/mark.svg", SITE / "mark.svg"),
)
```

`pageant record` loads the file as running it would, with its own folder first on the import
path, so a lesson imports the pages beside it, and records the lesson it names as `LESSON`.

A `Lesson` holds:

| Field | What it is |
| --- | --- |
| `page` | its page (below), which names the folder it records into |
| `title` | the title card, which is also the poster: `kicker`, `title` and `sub`; the video's name in its file and its report, whether it opens on a card or not |
| `narration` | every line, by key: `text` is the caption, and `spoken` what the voice says instead, if anything; `speed`, the line's own; `file`, a recording a person made, played in its place (below) |
| `run` | its steps |
| `app` | the product it films, and how to start it (below) |
| `voice` | Kokoro's voice, `af_heart` unless it says; or a blend of several, a mapping of voices to weights such as `{"am_onyx": 0.6, "am_michael": 0.4}`, spoken in the weighted mean of their styles; or a voice of another engine, any object that keeps `narrate.Speaker` (below) |
| `speed` | how fast the voice speaks, 1 unless it says, from 0.5 to 2 |
| `language` | the narration's language, `en-us` unless it says: what Kokoro speaks in, and the audio track's language tag |
| `color_scheme` | `light` or `dark`, as the browser asks the page for |
| `setup` | steps on the page before the recording starts, so a lesson starts where the one before left off |
| `commands` | stand-in programs put first on the app's `PATH` and the terminal's, each a name and the script this Python runs |
| `mark` | the product's mark on the title cards: the address its app serves it at, and the file |
| `pictures` | pictures a card or the thumbnail may show beside its words, by name: each an SVG, PNG, JPEG or WebP file, such as a mascot in a pose for each card (below) |
| `label_corner` | where the chapter label sits: `top-right`, or `top-left` for an app whose controls are on the right |
| `label_seconds` | how long the chapter label shows after its chapter starts; unset, it stays up until the next one |
| `pronounce` | words the voice says differently from how they are written, respelled in every line it speaks while the captions keep the written form: `{"example.io": "example dot eye oh"}` |
| `loudness` | the mix's loudness in LUFS, set in two passes. Unset, each recording is mixed for where it plays: -14, what YouTube plays every video at, for the YouTube cut and a vertical video, and -16, what web players expect, for the lesson's own recording on a computer's screen. A number is used for every recording the lesson makes |
| `zoom` | how far the camera may zoom in on what a spotlight shows: 1, the default, never zooms; 2 shows it up to twice as large (below) |
| `title_card` | whether the video opens on the title card: `True`; `False` opens on the page, and the poster is the video's first frame (below) |
| `pointer` | whether the pointer is drawn, and the ripple a click makes: `True`; `False` draws neither, and the mouse is not moved until a step moves it (below) |
| `captions_drawn` | whether captions are drawn into the picture: `True`; `False` draws none, and `captions.vtt` still has every line (below) |
| `music` | what plays under the voice: Pageant's own bed unless it says; `None` for none; `music.Seeded()`, a bed in another key and tempo drawn from the lesson's folder; the path of an audio file; or a function of a length in seconds that returns the track, an array of shape `(samples, 2)` at 48 kHz (below) |
| `music_level` | how much of the music's track the mix keeps: 0.14 unless it says, over 0 and up to 1; the report says how far under the voice it sat (below) |
| `duck` | how far the voice presses the music down, as a multiple of a tutorial's: 1 unless it says; 0.5 about half as far; 0 not at all; up to 6 (below) |
| `page_clock` | a function on the page, such as `"window.render"`, that the film calls with the video's time before every frame, so a page drawn from its time is filmed frame by frame; unset, the page runs on the film's time as a product's does (below) |

A lesson's steps call the studio, `s`:

| Step | What it does |
| --- | --- |
| `s.card(spec, ms)`, `s.card(None)` | a title card over the page, with the product's mark; `None` lifts it (a lesson with `title_card=False` opens with none up). `spec`'s `points` are a short list under the title, numbered, or ticked with `"checks": True` for a recap; `"mark": ""` draws it with no mark; `"picture"` names one of the lesson's `pictures` to draw beside the words |
| `s.tell(spec, key, ms, at)` | a card whose points come up one at a time while the line `key` is spoken over it: the first as the voice starts, each next where `at` says, as a share of the line or a phrase of it, up as the phrase's first word is said (evenly, if none), so a line that names them in order shows each as it is said |
| `s.chapter(title)` | the label on screen, and a chapter of the video from here on |
| `s.say(key_or_text, ms)` | a caption, held as long as its voice, or long enough to read; a shorter `ms` lets the voice run on under the steps that follow. With `captions_drawn=False` none is drawn, and `captions.vtt` has it all the same |
| `s.voice(key, ms)` | a line spoken with no caption on screen, as over a card; the captions file still has it |
| `s.quiet()` | takes the caption down |
| `s.spot(locator)`, `s.spot(None)` | dims the page around an element, once a scroll to it has stopped; the spotlight comes up where the element is, and one already up is taken down while the page scrolls there. With the lesson's `zoom`, or `zoom=` for this one, the camera moves in on it |
| `s.glide(locator)`, `s.click(locator)` | moves the cursor there (drawn unless the lesson has `pointer=False`, which leaves the mouse moving and clicking all the same) as a hand would, along a gently curved path that speeds up and slows down, a point a frame, once the page has stopped scrolling to it and once a view transition it is in is over, and clicks, with a sound, where the element is when the mouse goes down |
| `s.arrive(url)` | waits for the page a step went to, loaded: `url` is its address, a glob such as `"**/checkout/done"`, a regular expression, or a function of the address |
| `s.type(locator, text)` | types as a person does, a key every frame or more |
| `s.paste(locator, text)` | puts text in at once, as a paste does, for words too long to watch being typed |
| `s.terminal(title, where)` | leaves the page for a terminal |
| `s.shell(command)` | types a command at the terminal's prompt, runs it for real, and shows what it prints as it prints it |
| `s.sleep(ms)` | waits |
| `s.clock()` | the seconds of the video so far, to the frame: what a lesson's `page_clock` is called with |
| `async with s.cut():` | leaves out of the video what the steps inside take, as an edit cuts a wait (a payment processing, a slow page): the page's time runs on, and the video goes from the frame before to the frame after, its captions, voice and clicks where they were |
| `s.thumbnail()` | chooses the frame on screen as the YouTube thumbnail's picture (below); in the lesson's own recording too, where it has `captions_drawn=False`, as no caption is in the frame |
| `s.page` | the Playwright page itself, for anything else |

A step that goes to another page (a link, a form post, a server redirect such as a checkout's)
loads a new document, and the overlay starts afresh in each one. So the studio keeps the chapter
label, the caption, the title card and where the pointer is, and hands them to every page the
lesson goes to as that page starts, so its first frame has them; what a step changes while the
page loads is drawn on it too. `s.arrive(url)` is for the step after such a click, so that it does
not start on the page before, as it could with a button both pages have:

```python
await s.click(s.page.get_by_role("button", name="Pay"))
await s.arrive("**/checkout/done")
await s.say("paid")
```

Before the pointer moves to an element, the studio scrolls it to the middle of the page and waits
for the scroll to stop, until two reads of the element's box 120 ms apart agree, since a long
smooth scroll is still moving after a short one is over. It waits three seconds from the scroll's
start at most, for an element that never holds still. An element already in view is not scrolled
to: all of it on screen, and either in a bar that stays put as the page scrolls (fixed or sticky)
or clear of the captions at the foot of the screen with nothing drawn over its middle. Chromium
scrolls the page under a sticky top bar to bring a control in it nearer, so a lesson pointing at
an app's cart or account menu would otherwise move the page under the bar.

### Every frame, painted

Pageant does not film the screen as it goes; it paints the video a frame at a time
(`pageant.film`). Chromium's headless shell paints a frame only when asked, and the page's own
time, its timers, transitions, animations and smooth scrolls, moves on only when the film moves it,
1/60 of a second a frame. So every motion in the video is as even as the clock, on a slow computer
as on a fast one: a pointer's move, a scroll, a fade. The pointer is drawn along its path a point
a frame, and the page sees one mouse move, at its end, so a menu that opens on hover does not
flicker open on the way.

While a page fetches, its time waits for the answer, so a page loads in the video in the frames its
scripts take, not the seconds its server does; a fetch that never ends (a stream, a long poll) is
let run past after two seconds of waiting. A page on another site (a payment provider's checkout,
and the app it sends the buyer back to) gets a renderer of its own, whose clock Chromium starts at
the machine's time, far ahead of a recording's frames; the film moves its frames' times on to a
tenth of a second short of that page's, so its fades and menus run as they do anywhere else. A
frame the same as the one before is not written again.
Recording takes the headless shell, `chrome-headless-shell`, which `playwright install chromium`
installs beside Chromium; `--chromium` names one already installed. A Chromium that is not one
stops the recording with that said.

### The camera

A lesson with `zoom` above 1 has a camera (`pageant.camera`). When a step puts the spotlight on
an element, the camera moves in on it, over 0.7 s, until it fills as much of the room above the
captions as fits, no more than `zoom` times larger and never past the screen's edges; a zoom of
less than 1.18 times is not made. The page is painted at that size, not stretched: its text is as
sharp as at full screen. The captions, the chapter label and the cards keep their size and place.
The camera moves back out when the spotlight lifts, before the page scrolls, before the pointer
goes to something outside the view, and at once on a page change, the terminal or a card.
`s.spot(locator, zoom=1)` keeps one spotlight on the whole screen in a lesson that zooms.

The video's chapters follow YouTube's rules, since a video that breaks them shows none: the first
starts at 0:00 whenever the lesson marked it, and a chapter shorter than ten seconds runs on into
the one before it.

### A phone's screen

```python
from pageant.camera import PHONE

LESSON = Lesson(..., screen=PHONE)
```

films the lesson on a phone's screen held upright, 360×640 CSS pixels painted at 3, for a vertical
video of 1080×1920: YouTube Shorts and the like. The page is laid out for the screen's width, as a
phone lays out one written for it, and so is the overlay: the caption sits above the foot of the
screen that a vertical video's player covers with its own titles, everything is sized for a phone,
and the pointer is a fingertip that presses in on a tap. A step keeps what it points at above the
captions, which sit higher than a computer's. The page fills the frame at a phone's own size, so the
camera does not move: a lesson on a phone's screen takes no `zoom`, no thumbnail and no YouTube cut,
and keeps its captions in the picture, where a vertical video's viewers read them.

### Pictures on the cards

A card can show a picture beside its words: a mascot, say, in a pose for each card. The lesson holds
its pictures by name, and a card names one, the title card and the thumbnail's words as well:

```python
LESSON = Lesson(
    ...,
    title={"kicker": "Notebook · lesson 1", "title": "Your first note", "sub": "", "picture": "wave"},
    pictures={"wave": SITE / "mascot-wave.svg", "cheer": SITE / "mascot-cheer.svg"},
    thumbnail={"title": "Find *a note* fast", "picture": "cheer"},
)


async def run(s):
    ...
    await s.card({"kicker": "Recap", "title": "What you did", "points": POINTS, "checks": True, "picture": "cheer"})
```

On a computer's screen the picture stands to the left of the words, which are set left beside it; on
a phone's it is above them. A card with no picture is the column of words it always was. The picture
reaches the page as a `data:` address, so it is drawn whatever the app serves, but the app's
Content-Security-Policy has to allow that (`img-src data:`): a card whose picture the page does not
draw stops the lesson with that said, rather than filming the card without it. A card's step returns
once its picture is ready to paint, so the title card is the poster with its picture in it.

### A film that is not a tutorial

A lesson opens on its title card, draws a pointer and captions over the page, speaks in one voice
and plays Pageant's own calm bed under it, ducked as far as a tutorial's. Each is a field of the
lesson, and a lesson that is not a product's tutorial, such as an animated page with a score of its
own, says what it does without or instead. A lesson that says none of it records as it always did.

```python
LESSON = Lesson(
    ...,
    title_card=False,  # opens on the page, whose first frame is the poster
    pointer=False,  # no cursor, and no ripple where a step clicks
    captions_drawn=False,  # none drawn into the picture; captions.vtt still has every line
    music=Path(
        "score.wav"
    ),  # a file; None for none; Seeded() for a bed of its own; or a function of a length in seconds
    music_level=0.1,  # keep 0.1 of the track, not the 0.14 a tutorial's has
    duck=0.4,  # the voice presses the music 0.4 times as far down as a tutorial's
    voice={"am_onyx": 0.6, "am_michael": 0.4},  # a blend of two voices
    page_clock="window.render",  # the page is drawn from the video's time, a frame at a time
)
```

- **The title card, the pointer and the captions** are switched off one at a time. A lesson with no
  pointer moves no mouse until a step does, and its steps still click. A lesson with no title card
  opens on the page, so a step that wants a card calls `s.card` itself. `title` is still the video's
  name in its file and its report.
- **`music`** is mixed under the voice, from the video's start, at `music_level` of the track. A file is
  anything ffmpeg reads, looped to the video's length and faded out over its last four seconds (or half
  the video, if it is shorter). A function is called once, with the seconds the video lasts and a second
  more, and returns floats between -1 and 1 in an array of shape `(samples, 2)`, stereo at 48 kHz, made
  for that level as the bed is (near full scale), or the recording stops with what is wrong with it; a
  track shorter than the video plays once. `music=music.Seeded()` is Pageant's bed in another key (from five
  semitones under D major to six over it) and at another tempo (66 to 96 bpm), drawn from the lesson's
  folder: two lessons differ, and one lesson sounds the same each time it is recorded. `Seeded("words")` is
  drawn from those words instead. `music=None` is no music. Nothing but what `music.py` makes ships with
  Pageant, no recording and no sample, and **whose licence a file is under is the lesson's own business**.
- **`music_level`** is how much of the track the mix keeps, 0.14 unless it says (a full-scale track sits
  17 dB under full scale). The report's `music` says how far under the voice the music sat, in dB, while a
  line was spoken and between lines, as the mix heard it.
- **Typing and clicks.** Each key `Studio.type` types is a soft tick, made as a click is (synthesised, nothing
  sampled), and heard beside the clicks. A lesson with no narration is mixed too where it has a click or a
  key typed to hear, or music of its own: its clicks, its typing and its music. One with none of them has no
  sound, as it always had, and `music=None` with narration is the voice alone.
- **`duck`** is how far the voice presses the music down, as a multiple of a tutorial's: 1 takes a
  steady tone about 4 dB lower while a line is spoken, 0.5 about half as far, 0 not at all, and each
  more deepens it, to 6.
- **A blended `voice`** is the weighted mean of the voices' styles in Kokoro (`am_onyx` and
  `am_michael` above, 60 and 40 per cent): the weights are shares, so they need not add up to 1. A
  clip is kept in the voice cache under the blend it was spoken in, so a changed weight speaks the line
  again and a lesson with one voice keeps the clips it had. `python -m pageant.narrate` takes one voice
  by name.
- **Another `voice`.** Kokoro ships, and speaks on the recording computer for nothing a line. A
  product that wants another engine passes an object as `voice`, as it passes its app: one with
  `identity(speed)`, a string naming everything that changes how a line sounds (the engine, its model,
  the voice, the language), and `say(words, path, speed)`, which writes a 16-bit WAV file and returns a
  `narrate.Said` holding each word given with its start and end. Kokoro is then never loaded. A hosted
  voice reads its own key from the environment: nothing in Pageant holds one.
- **A line a person recorded**: `{"text": "Hi, I'm Bailey.", "file": "/path/to/takes/hook.wav"}` plays
  that file in place of the voice's, resampled and levelled with the lines round it as every clip is.
  A WAV file of 16-bit samples plays as it is; another format is converted once by ffmpeg. Its words
  share its time by their letters, and the report counts it among the lines shared.
- **`page_clock`** names a function on the page, as an expression (`"window.render"`; a method keeps
  its object), which the film calls with the video's time in seconds before it paints each frame, and
  waits for, whether it is `async` or not: frame `n` of the video is drawn by `render(n / 60)`, from
  `render(0)` for the first frame, whatever the machine takes to paint it. A page that is a function
  of its time is filmed exactly, where one that runs on timers is filmed as a product's is. The page's
  own timers do not run while the function is called. The video starts once the function is there (a
  page that never has it stops the recording, with that said), a page that does not have it later
  (another document) is left as it is until the film is on one that has, and a function that throws
  stops the recording with what it said, and at what time. A
  step's `cut()` holds the page's time, as it holds the video's.

A script that drives `pageant.film.Film` itself starts it rolling inside the `before` hook, ahead of the
call that draws time 0 (`film.roll()` documents it):

```python
starting, first = False, 0


async def before(number: int) -> None:
    global starting, first
    if starting:  # a step set it, to start the video with the next frame...
        starting, first = False, number
        film.roll()  # ...which is the first one kept...
    if film.rolling:  # ...and is drawn for time 0
        await film.cdp.send("Runtime.evaluate", {"expression": f"window.render({(number - first) / 60})"})


film.before = before
```

Rolling from a step that has waited for a frame instead keeps the frame being painted by then, whose
hook has already run: the page, drawn for a time before 0, is the video's first frame.

### A vertical video from files you have

A lesson films a product's page. A **storyboard** is a vertical video made of files: clips, pictures and
cards, each with a line. A scene may also show [stock footage](#stock-footage), found by search words.

```bash
pageant short notebook/short.py
```

renders the storyboard the file names as `STORYBOARD` into `notebook/out/notebook-short/`, a folder as
`pageant record` writes: `video.mp4` (1080×1920, 60 fps, H.264 and AAC), `cover.jpg` (its first frame),
`captions.vtt`, `report.md` and `report.json` (which lists each scene's first frame and length), and
`lesson.json`, its page. It takes the `record` extra and
ffmpeg, as recording does. `pageant example` writes one beside the example lesson, made of cards and a
picture of the example's page, with two lines in large over it.

```python
from pageant.storyboard import Card, Footage, Scene, Still, Storyboard

STORYBOARD = Storyboard(
    page=pages.NOTEBOOK_SHORT,
    mark="site/mark.svg",
    scenes=(
        Scene("Notes pile up.", Footage("desk.mp4", start=2, focus=(0.5, 0.4))),
        Scene("Notebook keeps them on one page.", Still("notebook.png"), join="fade"),
        Scene("Try it today.", Card("Notebook", sub="One page"), silent=True),
    ),
)
```

- **A scene is a line and what it shows.** `text` is the caption, and `spoken` what the voice says instead,
  if anything. Each line is spoken on its own, and its scene lasts as long as it does, with the lead and the
  breath a lesson's line has, so a picture stays on its own line. A `silent` line is shown and not spoken,
  for as long as it takes to read.
- **A line in large.** `Scene("Keep every note on *one page*.", Footage("desk.mp4"), silent=True, style="statement")` sets
  a silent line large and heavy in the middle of the frame, with its `*starred*` part in the accent colour,
  over a picture darkened evenly or, with `shade="graded"`, most behind the line. It takes three lines at most, about 40
  characters; one that does not fit stops the run, and nothing is shrunk.
- **Silent lines change on the beat.** Each lasts the fewest whole beats of the music it can be read in, or the
  `beats` or `seconds` it gives; fewer than it takes to read stops the run, with the beats it needs. Pageant's beds
  have their tempo, and a file of yours states it: `Music(file="score.mp3", tempo=120, first_beat=0.25)`. Nothing
  listens to the file to find it. A file with no tempo has no beat, and a line lasts what it takes to read.
- **The frame.** YouTube Shorts, Instagram Reels and TikTok each cover the edges of a vertical video.
  `pageant.frame` has what each covers, as data, and the lines in large are drawn in what is left clear. So is
  the product's mark, small, where a storyboard asks for it: `mark_corner="top-left"`.
- **`Footage(file)`** is cut to its scene from `start`, scaled and cropped to cover the frame about `focus` (shares
  of its width and height; its middle unless it says), and its own sound is dropped. Nothing loops unless it
  is asked to (`loop=True`). **`Still(file)`** is a PNG, JPEG or WebP, held with a slow move in on its `focus`.
  **`Card(title, ...)`** is a lesson's title card, with `kicker`, `sub`, `points`, `checks` and a `picture`'s
  file, drawn above its line.
- **Scenes are cut together**, or cross-faded over half a second with `join="fade"`. The fade starts where the new
  line does, and the scene before runs on under it, so its clip has to last that half second more.
- **Every input is converted to BT.709**, high dynamic range included, which takes an ffmpeg built with `zscale`.
- **The sound** is a lesson's mix at -14 LUFS, where Shorts play. `music=Music(bed="seeded")` is a bed of the
  video's own, `"none"` is no music, and `Music(file="score.mp3")` plays a file. A storyboard with no spoken
  line has its music and no voice, and its report says nothing of a voice: it has how long each line was up
  against how long it takes to read.
- **`voice`, `speed`, `language` and `pronounce`** are a lesson's.

A storyboard that cannot be rendered stops, naming every scene at fault, with nothing written and an earlier
video left as it was. A file that is missing, smaller than the frame, or too short for a silent line is found
before anything is spoken. What a spoken line lasts is known once it is spoken, so its clip is measured then,
before anything is drawn; the lines are kept in the voice's cache, so the next run does not speak them again.

The same storyboard may be a JSON document, `pageant-storyboard/1`, which `pageant short board.json` renders.
[`SPEC.md`](SPEC.md#a-storyboard) is the format, with a JSON Schema and a case table, and
`pageant.storyboard.check` holds a document to it with nothing but the standard library: a program that drafts
storyboards can check its drafts before anyone renders one. A Python file can say two things more, a voice that
is not a name and `pronounce`. Whose the clips, the pictures and the music are is the storyboard's own business.

Its upload is a Short's: name its page in `SHORTS` (below), and `pageant youtube-text` and `pageant publish
youtube` take it as they take a vertical lesson.

### Rehearsing

```bash
pageant rehearse notebook/lesson.py
```

runs a lesson through as `pageant record` does, on the same page in the same Chromium, with
nothing spoken, no frame kept and no wait longer than a quarter of a second: the time a
caption is held, a pause the lesson asks for, a pause after a click. A scroll is still waited for
until it stops. A step the app no longer has stops it as it stops a recording, with the page kept
as `failure.png` in the lesson's folder, and nothing else is written there. It takes the `record`
extra, but not ffmpeg, and runs in a fraction of a recording's time.

### The report

Each recording writes `report.md` and `report.json` beside its video (`pageant.report`), and
`pageant record` prints what they found worth a look. They are read off the recording's own log,
so a caption's time on screen is measured against the clip its voice spoke, and the motion against
the frames the film kept:

- the mix's loudness against the lesson's target, and its true peak;
- a caption still up four seconds after its voice and breath have ended, which a viewer sits
  through as dead air;
- the longest stretch with nothing said, and the longest with no frame changing, between the first
  line and the end of the last (a title or end card held still is neither);
- how many distinct frames the busiest second of motion has, of 60;
- the seconds after the last line, which YouTube's end screen takes (5 to 20);
- the chapters, held to what YouTube makes chapters of.

A vertical video is a Short on YouTube if it is three minutes or less, and a Short has no end screen
and no chapters and plays again from the start: its report says so if it runs longer, or more than
three seconds after its last line.

A finding is something to look at: the video is written whatever the report says.

## Stock footage

A storyboard's scene can show a clip of free stock footage, found by search words, from Pexels or Pixabay:

```python
from pageant.storyboard import Card, Scene, Stock, Storyboard

STORYBOARD = Storyboard(
    page=pages.NOTEBOOK_SHORT,
    picked=True,
    scenes=(
        Scene("Notes pile up.", Stock("papers on a desk", pick="pexels:123"), silent=True),
        Scene("Wherever you write.", Stock("typing on a laptop"), silent=True),
        Scene("Try it today.", Card("Notebook"), silent=True),
    ),
)
```

Each source takes a key of your own, in `PEXELS_API_KEY` or `PIXABAY_API_KEY`; one is enough, and with both,
Pexels' clips come first. Then:

```bash
pageant short footage notebook/short.py
```

searches, renders nothing, and writes `contact-sheet.html` into `notebook/out/notebook-short/footage/`: a still of
every clip found for each scene, with its id, its length, its page, and why it cannot be shown if it cannot.
`footage.json` beside it says the same. Name the clip you want by its id (`pick="pexels:123"`), and
`pageant short` renders it. The command ends with an error if nothing fits a scene, once the sheet is written. Where
a scene of stock footage is spoken, its line is spoken first, since its clip has to last as long.

- **What fits**: a clip with a file that covers the frame, 1080×1920, without being scaled up; that lasts its scene
  (from `start`, and through a fade into the next); and that no other scene shows.
- **With no `pick`**, the first clip that fits is taken. With `picked=True` on the storyboard, a scene with no clip
  named stops the render, so nothing is shown that no person chose: use it for an advert.
- **A scene nothing fits stops the render**, named with its words, and nothing is put in its place.
- **`credits.json`** beside the video names each clip's source, page and maker, and the terms it was taken under.
- **Kept in `~/.cache/pageant/footage/`**: searches for 24 hours, and the clips a video shows for good, so a second run
  asks the network for nothing. A source's limit stops the run, which says when it lifts.

A source gives a clip's length to the second, so one that turns out a little short of its scene is found out once
it is fetched, and stops the render as any short clip does.

**The people in a clip** did not agree to your video: Pixabay asks for no model release, and Pexels does not promise
one. Both forbid implying that a person or a brand shown endorses a product. Search for things and places rather than
people, and watch the whole clip before you pick it: the sheet has one frame of it.

**Terms, last read on 2026-11-14:** [Pexels' licence](https://www.pexels.com/license/) and API, and
[Pixabay's](https://pixabay.com/service/license-summary/). On that day both let a clip be used commercially; Pexels
allowed 200 requests an hour and 20,000 a month, and Pixabay 100 a minute, with searches kept for 24 hours and no
systematic mass downloads. They have not been read since: read them on the day before you publish a video made with
either.

## Starting the product: the start hook

The studio holds no product's name. A lesson names its app, and the studio asks it to start, in a
work folder of the recording's own, before the browser opens:

```python
class App(Protocol):
    def start(self, work: Path, env: Mapping[str, str]) -> Running: ...
```

`Running` says the address the browser opens, the environment a command typed in the filmed
terminal runs with, a CSS selector the page shows once it is ready to be filmed, and how to stop
the app and everything it started. Two apps ship:

- `Command(argv, address=...)` starts a process in the work folder and reads its address from a
  line it prints, as a development server or a command-line app that opens in the browser does.
  `env` adds variables, `files` writes files into the work folder first (such as the answers a
  scripted service reads), and `exports` reads more values from what it prints into the
  terminal's environment, such as the address of a stand-in service it started.
- `StaticSite(folder)` serves a folder of files on this computer's own address, as the example does.

Anything with a `start` method of that shape is an app, so a product whose start takes more (a
data folder made first, a scripted model beside it) writes a hook of its own.

## Publishing

### Pages, and a pack a learning site imports

A product's pages are written once, in a file of their own that needs only the standard library,
for every place a lesson is published:

```python
from pageant.bundle import LearningPath, Page
from pageant.youtube import Product

FIRST_NOTE = Page(folder="first-note", slug="notebook-lesson-1-your-first-note", title="...", summary="...", body="...")
PATH = LearningPath(
    title="Notebook: getting started", audience="New to Notebook", description="...", lessons=(FIRST_NOTE,)
)
PRODUCT = Product(name="Notebook", about="...", link="...", all_lessons="...", scripted="")
```

`pageant record` writes a lesson's page beside its video as `lesson.json`, and

```bash
pageant pack notebook/pages.py
```

zips each recorded lesson of `PATH`, its page written afresh, with the path that lists them, as
`out/lessons.zip`. The format is Sigrix's, `sigrix-lesson/1` and `sigrix-learning-path/1`:
[Sigrix](https://sigrix.io)'s Learn console imports the pack in one step, checking every lesson
and showing what the import will do before it saves anything, and publishes each page at
`<site>/learn/<slug>`. A lesson not recorded whole stops the pack, naming what is missing.

[`SPEC.md`](SPEC.md) is the format: a bundle's files, each member of `lesson.json` and
`path.json` and its limits, and what a reader does. Each document has a JSON Schema, published
at the address its `$id` names, and a case table of documents a reader takes and documents it
refuses, each with its reason (`src/pageant/schemas/1/`). Every page and path Pageant writes is
held to its schema, so one the import would refuse stops `pageant record` before anything is
filmed, and `pageant pack` before anything is zipped, with every reason at once.

### YouTube

```bash
pageant record notebook/lesson.py --youtube
```

records the lesson's YouTube cut into `out/youtube/<folder>/`: the same lesson with no captions
drawn into the picture, since YouTube shows `captions.vtt` itself, under the viewer's control and in
the languages it translates to. The cut is 2560×1440: the page is laid out for the same 1280×720
screen, so nothing a step points at moves, and painted at 2 rather than 1.5. YouTube is widely
reported to serve a 1080p upload from a small channel in H.264 at a low bitrate, and 1440p in VP9 or
AV1, which keep small text sharp. The lesson's own recording, whose captions are part of the
picture, stays 1920×1080: it is the one a learning site plays and a pack carries.

The cut also makes the video's thumbnail, `thumbnail.jpg`, where the lesson says what it reads
(`Lesson(thumbnail={"title": "Find *a note* fast"})`, a starred part in the accent colour, with an
optional `kicker` and `brand`) and chooses its picture: `await s.thumbnail()` keeps the frame on
screen at that step, zoomed where the camera has moved in. It is composed in Inter beside the
product's mark, at the cut's 2560×1440, in the best JPEG quality that keeps it under YouTube's 2 MB. A `picture` in its words, one of the lesson's
`pictures`, stands in front of the frame's lower corner.

```bash
pageant youtube-text notebook/pages.py --link notebook-lesson-1-your-first-note=https://example.com/go/abc
```

writes `youtube.txt` into the folder of each recorded lesson's YouTube cut, or of the lesson's own
recording where it has no cut: its title, description and tags, to paste into YouTube Studio
beside that folder's `video.mp4`, `thumbnail.jpg` (or `cover.jpg`, the title card) and
`captions.vtt`. The description is the lesson's summary, a link to its page (or the tracked link
`--link` gives), its chapters, what in it is scripted, where it sits in its path, and the
product's `PRODUCT` lines. YouTube refuses a title over 100 characters, `<` or `>`, a description
over 5,000 bytes and tags over 500 characters, and shows no chapters that break its rules, so each
is checked first, and a lesson that breaks one stops the command before anything is written. So
does a tag holding a space: each of the product's tags is one word (`aimarketplace`, not
`ai marketplace`).

A pages file may name `SHORTS` as well: vertical videos for YouTube Shorts, each a lesson of its own
on a phone's screen with a page of its own, from a lesson of the path.

```python
from pageant.youtube import Short

SHORTS = (Short(page=FIRST_NOTE_SHORT, lesson=FIRST_NOTE),)
```

Each recorded Short gets a `youtube.txt` too: its title, its summary, a link to the whole lesson's
page, what is scripted, the product's lines and tags, and its Related video, the lesson it is from,
which a Short's player links to (a link in a Short's description is not one a viewer can follow).

### Uploading to YouTube

Sign in once, as the account that owns the channel, with an OAuth client of the type *Desktop app*
from a Google Cloud project with the YouTube Data API v3 turned on:

```bash
pageant auth youtube
```

It asks for the client's id and secret (or reads `PAGEANT_YOUTUBE_CLIENT_ID` and
`PAGEANT_YOUTUBE_CLIENT_SECRET`), opens the browser on Google's sign-in, and prints the three settings
to keep where the publishing runs: the client's id and secret and `PAGEANT_YOUTUBE_REFRESH_TOKEN`.
The token is a password.

```bash
pageant publish youtube notebook/pages.py --playlist "Notebook: getting started"
```

uploads each recorded lesson of the path in its order, then each Short: `video.mp4` as a resumable
upload with the title, description and tags of its `youtube.txt`, `thumbnail.jpg` (or `cover.jpg`) as
its thumbnail, `captions.vtt` as English subtitles, and, for a lesson of the path, the playlist,
made if the channel has none of that name, at the lesson's place in the path. Name one recorded
lesson's folder in place of the pages file to upload that lesson alone.

Each lesson is uploaded once. `youtube-ledger.jsonl`, beside the lessons, records what became of
each, by its slug, and a lesson already uploaded is skipped. A lesson is recorded as being sent
before YouTube is asked, so an upload whose answer never came is not sent again: the run stops
there, and once you have looked in YouTube Studio,

```bash
pageant resolve youtube notebook-lesson-1-your-first-note --video VIDEO_ID   # or --not-uploaded
```

records what you found, and the next run sets the thumbnail, subtitles and playlist of a video
found, or uploads again one that is not there. A request YouTube refused before anything was
stored, or answered with a server error, is tried again; an upload cut off resumes from what
YouTube says it holds. A refusal for the day's quota stops the run and is not tried again that day.

Every video is uploaded private, since a project YouTube has not audited may upload nothing else,
and the command says so after each; Pageant never makes a video public. The same upload is a
library call, `pageant.publish.publish`, whose ledger an application supplies over its own store
(`pageant.publish.Ledger`). It takes nothing but the standard library.

## What is real, and what is scripted

A lesson films the real product, and says what in it is not real wherever it is published. The
page, the clicks and what the product shows are its own. Whatever is scripted or a stand-in (a
model's answers, a service the product calls, a command on the `PATH`) is said on the lesson's
page and, through `Product.scripted`, in every YouTube description. The example has nothing
scripted: its page is the one it films, and its command really runs.

## The command line

| Command | What it does |
| --- | --- |
| `pageant record LESSON.py [--out DIR] [--chromium PATH] [--keep-work]` | records the lesson the file names as `LESSON` into `out/` beside it; `--chromium` (or `PAGEANT_CHROMIUM`) drives a Chromium headless shell already installed (`chrome-headless-shell`) rather than Playwright's, and `--keep-work` keeps the frames, the audio and the app's work folder |
| `pageant rehearse LESSON.py [--out DIR] [--chromium PATH] [--keep-work]` | runs the lesson through as `record` would, with nothing spoken or filmed and its long waits cut short, and stops where `record` would, keeping the page as `failure.png` in its folder in `out/`; `--keep-work` keeps the app's work folder |
| `pageant short STORYBOARD [--out DIR] [--chromium PATH] [--keep-work]` | renders a storyboard, a Python file naming `STORYBOARD` or a `pageant-storyboard/1` document (`.json`), as a vertical video in a folder of its own in `out/` beside it; `--chromium` is as for `record`, and `--keep-work` keeps the captions' frames, the cards and the audio |
| `pageant short footage STORYBOARD [--out DIR]` | searches for a storyboard's [stock footage](#stock-footage) and renders nothing: a contact sheet of the clips found for each scene, in `footage/` in the video's folder |
| `pageant pack PAGES.py [--out DIR] [--zip FILE]` | zips the recorded lessons of `PATH`, as `out/lessons.zip` unless `--zip` names another |
| `pageant youtube-text PAGES.py [--out DIR] [--link SLUG=URL ...]` | writes each recorded lesson's `youtube.txt` from `PATH` and `PRODUCT`, and each Short's that `SHORTS` names |
| `pageant auth youtube [--port N]` | signs in to YouTube once, in a browser, and prints the settings to keep |
| `pageant publish youtube PAGES.py\|FOLDER [--playlist NAME] [--out DIR] [--ledger FILE]` | uploads each recorded lesson of `PATH`, then each Short, or one lesson's folder, once each, private, with its thumbnail and subtitles, the path's lessons into the playlist in its order |
| `pageant resolve youtube SLUG (--video ID \| --not-uploaded) [--out DIR] [--ledger FILE]` | records what became of an upload whose fate is unknown |
| `pageant example FOLDER` | writes the example lesson and the example storyboard into a new folder, to record and change |

To hear how the voice says a line, and see the phonemes it reads and when it says each word, before a
lesson says it:

```bash
python -m pageant.narrate "Install one from a zip file."
```

To choose a product's voice, give `--voice` again for each to hear, and `--model` for another of
Kokoro's model files: each reading is written beside the others (`line.af_heart.wav`,
`line.am_onyx.wav`), at `--speed` and `--lang` if given.

```bash
python -m pageant.narrate "Install one from a zip file." --voice af_heart --voice am_onyx --speed 1.1
```

## Where it fits

Pageant is one of the open-source projects [Sigrix](https://sigrix.io) publishes. Its neighbours on the map of them:

- **[Bailey](https://github.com/sigrix-io/bailey)**, the assistant the solutions sold on Sigrix are built for, whose video lessons are written as Pageant lessons and recorded with it.
- **[sigrix.io](https://sigrix.io)**, which records its own lessons with Pageant, and whose Learn import reads the bundle `pageant record` writes, held to the schemas under `src/pageant/schemas/`, which it serves at their permanent addresses.

Every project Sigrix publishes, and a map of how they connect: [sigrix.io/open-source](https://sigrix.io/open-source).

## Developing

```bash
pip install -e ".[dev,record]"
```

```bash
ruff check . && ruff format --check . && mypy && pytest
```

The tests need neither Playwright nor the voice, and run on Linux, macOS and Windows, except
`tests/test_studio.py`, which drives the studio in Chromium's headless shell: a lesson that goes
from page to page, a click after a long scroll, the chapter label and the spotlight, what is
scrolled to and what is not, a paste, the film's clock, the pointer's path, the camera, a rehearsal.
It is skipped without the `record` extra and a headless shell (`playwright install chromium`, or
one `PAGEANT_CHROMIUM` names), and CI's studio job runs it,
where `PAGEANT_STUDIO_TESTS=required` fails a skip. CI's record job rehearses and films the
example lesson from a fresh install of the wheel, on Linux, and keeps the video as an artifact of
the run; it renders the example storyboard too, and `tests/short_check.py` reads the video back: its length
against its lines, its colour tags, and the frame each scene changes at. `tests/test_short.py` renders
storyboards of its own beside the studio's tests. `tests/test_boundary.py` fails if the engine names a product it films, and
`tests/test_schemas.py` holds the schemas and their case tables to Pageant's checker, to a
reference implementation of JSON Schema, to the writer and to `SPEC.md`, as `tests/test_storyboard.py` holds the
storyboard's check to its table.

## License

Apache-2.0: see `LICENSE` and `NOTICE`.
