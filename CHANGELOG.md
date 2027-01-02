# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); the versioning is
described in `VERSIONING.md`.

## [Unreleased]

### Changed

- Frames are kept lossless: PNGs taken with `optimizeForSpeed`, not JPEGs at 90. The encode converts once, to
  BT.709 in TV range, and tags the file three ways (`-colorspace`, `-color_primaries`, `-color_trc`, with
  `-color_range tv`); the JPEG frames were BT.601 and tagged as it, so a player that reads no tag showed colours up
  to 40 out. A keyframe at least every two seconds (`-g 120`) and `-refs 4` (level 4.2 at 1080p60). The passes
  after the encode copy the picture. `cover.jpg` and the thumbnail's frame are encoded from a kept frame's PNG.
- The report gains an `encoding` section: the file's colour tags, profile and level, and its keyframe spacing,
  with a finding where the tags are not bt709 in TV range or two keyframes are over 2 s apart. CI's record job
  checks them where it checks the codec and the size.
- `captions.vtt` is cut to the phrase: no cue is over two lines of 42 characters. `timeline.cut` cuts a spoken
  line at a sentence's end, then a comma, colon or semicolon, then the gap nearest the middle, and not after
  "a", "the", "to" or "of" where another cut is as good; `timeline.phrases` times each cue by its words (it starts
  as its first word is said, and ends as the next starts or a breath after its last word), or by its share of
  the characters where a line has no word times. The captions drawn into the picture are unchanged.
- The report names the longest cue and the fastest in characters a second (`captions.longest_cue`,
  `captions.fastest_cue`).

### Added

- `pageant short STORYBOARD`: a vertical video made from files (`pageant.storyboard`, `pageant.short`). A storyboard
  is a page, a voice, music and scenes in order, each a line and a `Footage`, a `Still` or a `Card`. Each line is
  spoken on its own and its scene lasts as long, or as long as a `silent` one takes to read; ffmpeg cuts, crops
  and joins the pictures, by a cut or a cross-fade, and the captions are painted over nothing and laid over
  them in the one encode. Every input is converted to BT.709. A file that is missing, too small or too short
  stops the run, naming the scene, with nothing written.
- Text-led scenes in a storyboard. `style="statement"` sets a silent line large over its darkened picture (`shade`,
  `even` or `graded`), with a `*starred*` part in the accent colour, on three lines at most, in the part of the
  frame that YouTube Shorts, Instagram Reels and TikTok leave clear (`pageant.frame`). Silent scenes change on
  the music's beat: a bed's own, or a file's `tempo` and `first_beat`; `beats` and `seconds` hold one for longer.
  `mark_corner` draws the product's mark small in a corner of every scene but a card. A line that cannot be read in the
  time it is given, or does not fit, stops the run, naming the scene. The report gives each silent line's time on
  screen against the time it takes to read, and says nothing of a voice where there is none.
- The storyboard's format, `pageant-storyboard/1`, in `SPEC.md`, with its schema and its case table
  (`schemas/1/storyboard.*.json`); `pageant.storyboard.check` holds a document to it. `pageant example` writes an
  example storyboard, `short.py`, beside the example lesson.
- Pageant's own typeface: the overlay's captions, label and cards, the title card, the thumbnail and the terminal
  are set in Inter and JetBrains Mono (SIL Open Font License 1.1, subsets of the variable files, 114 KB in all,
  named in `NOTICE`) that the wheel carries, not in what the recording machine has installed. The studio adds
  them to every document and frame a lesson loads, before its first frame, as `FontFace`s made from their bytes
  under the families `Pageant Sans` and `Pageant Mono`: the app's own CSP stays on, its own text is untouched,
  and no font is fetched. The thumbnail no longer asks Google Fonts for Inter.
- Stock footage in a storyboard: a scene may show `Stock("typing on a laptop")`, found by its search words at Pexels
  or Pixabay (keys from `PEXELS_API_KEY` and `PIXABAY_API_KEY`; one is enough). A rule chooses: a file of the clip
  covers the frame, it lasts its scene, and no other scene shows it. `pick="pexels:123"` names one instead, and
  `Storyboard(picked=True)` renders only from clips named so. A scene nothing fits stops the run, named with its
  words. `credits.json` beside the video names every clip's source, page and maker, and `footage.json` what was found.
- `pageant short footage STORYBOARD` searches alone, and writes a contact sheet, a still of each candidate, to
  choose from. Searches are kept 24 hours and files for good in `~/.cache/pageant/footage/`; a source's limit stops
  the run and says when it lifts.
- `pageant.footage`, which does both, over `urllib`, with each site behind one `Source` interface.
- `music.Seeded()` as a lesson's `music`: Pageant's bed in another key and at another tempo, drawn from the
  lesson's folder (`Seeded("words")`: from those words), so two lessons differ and one is the same each
  time. `Lesson.music_level` (0.14 unless it says) is how much of the track the mix keeps, and the report
  says how far under the voice the music sat while a line was spoken and between lines.
- Each key typed is logged and mixed as a soft synthesised tick. A lesson with no narration is mixed too,
  for its clicks, its typing and its music.

### Changed

- A music file is looped to the video's length and faded out at its end; it played once before.

### Changed

- Each recording is mixed for where it plays: the YouTube cut and a vertical video to -14 LUFS, what
  YouTube plays every video at, and a lesson's own recording on a computer's screen to -16. `Lesson.loudness`
  is `None` unless the lesson sets it, and a number it sets is used for every recording it makes, as before.
  A lesson that left `loudness` alone now has its YouTube cut and its Shorts 2 dB louder than they were.

## [0.1.0] - 2026-12-12

### Added

- `Lesson.speed` (0.5 to 2) and `Lesson.language` (`en-us` unless it says), passed to the voice; a line's
  own `speed` is its own. The audio track's language tag follows the lesson's (`fr-fr` is `fra`), and is
  written whether or not the video has chapters; it was `eng` always, and only with chapters.
- A line may name a `file`, a recording a person made, played in its place and levelled as a clip is;
  its words share its time.
- `narrate.Speaker`, the protocol a voice keeps: `identity(speed)` and `say(words, path, speed)`, which
  answers a `narrate.Said`. Kokoro's `Voice` keeps it and ships; a product passes another as
  `Lesson.voice`, and Kokoro is then never loaded.
- `python -m pageant.narrate "line" --voice a --voice b` writes each voice's reading beside the
  others; `--model` names another of Kokoro's model files, and `--speed` and `--lang` are passed on.
- Each word's time in its line, from the voice itself: `narrate.Clip.words` holds every word of the line
  as written, with its start and end in the clip, kept beside the clip in `~/.cache/pageant/voice/`
  (`.words.json`). The times are Kokoro's own phoneme durations (`create_timed`); a line whose caption
  and voice differ (`spoken`, `Lesson.pronounce`) gives each written word the time of the words said
  for it ("sigrix.io" takes "sigrix dot io"), and a line whose two forms cannot be matched stops when
  it is spoken, before anything is filmed. Words the voice runs together ("of the") are split at its
  own phonemes. `Clip.at(phrase)` answers when a phrase starts, and `python -m pageant.narrate` prints
  each word with its time.
- `s.tell(..., at=[...])` takes a phrase of the line where it takes a share: the point comes up as the
  phrase's first word is said.
- The report says which lines the voice timed word by word and which had their time shared over their
  words by phonemes (`voice.words_timed`, `voice.words_shared`), and a line shared is one to look at.
- Uploading to YouTube: `pageant auth youtube` signs in once and prints the settings to keep;
  `pageant publish youtube` uploads each recorded lesson of a pages file's path, then its Shorts, or one
  lesson's folder, each once, private, as a resumable upload with its `youtube.txt`, its thumbnail, its
  `captions.vtt` as English subtitles and, for a lesson of the path, its place in the playlist named;
  `youtube-ledger.jsonl` beside the lessons records each, so a second run uploads nothing and an
  upload whose fate is unknown waits for `pageant resolve youtube`. A refused request is retried and a
  cut-off upload resumes; a spent quota stops the run. `pageant.publish.publish` is the same upload as
  a library call, over a ledger the caller supplies. Standard library only.

- `Lesson.pictures`: pictures a card or the thumbnail may show beside its words, by name (an SVG, PNG,
  JPEG or WebP file each), such as a mascot in a pose for each card. A card names one as `"picture"`
  (the title card, `s.card` and `s.tell`), drawn to the left of its words on the landscape screen and
  above them on a phone's; the thumbnail's words name one to stand in front of the frame's lower
  corner. It reaches the page as a `data:` address, so the app's CSP has to allow `img-src data:`: a
  card whose picture is not drawn stops the lesson, and a card's step returns once its picture is ready
  to paint. A card with no picture is drawn exactly as before, pixel for pixel; the overlay keeps the
  card's words in a column of their own (`overlay.js`).
- A lesson that is not a tutorial can be recorded through `record`, with the tutorial default as it was:
  `Lesson.title_card`, `Lesson.pointer` and `Lesson.captions_drawn` turn off, each on its own, the title
  card the video opens on (the poster is then its first frame), the pointer and the ripple a click makes
  (the mouse is not moved until a step moves it), and the captions drawn into the picture
  (`captions.vtt` still has every line, and the lesson's own recording may now choose a thumbnail
  frame, as none holds a caption). The video is named by its title as a card with no kicker would be.
- `Lesson.music`: Pageant's bed unless it says, `None` for none, the path of an audio file, or a
  function of a length in seconds that returns the track (floats in an array of shape `(samples, 2)`
  at 48 kHz), mixed under the voice at the bed's level (`mixdown.mix(music=...)`); and `Lesson.duck`,
  how far the voice presses it down, as a multiple of a tutorial's (0 to 6; 1 is the depth it always
  had, and its filter graph is the one it always was). A lesson with no narration is silent unless it
  names music of its own.
- A blended voice: `Lesson.voice` may be a mapping of Kokoro voices to weights, spoken in the weighted
  mean of their styles. The voice cache keys a blend by its normalised shares, and a single voice by
  its name, as it always was, so existing clips are still found.
- `Lesson.page_clock`: the name of a function on the page (`"window.render"`) that the film calls with
  the video's time before it paints each frame, so a page drawn from its time is filmed frame by
  frame: frame `n` is the page at `n / 60`, the first at 0. The video starts inside the film's `before`
  hook, ahead of the call that draws time 0, which `Film.roll` now documents: rolled from a step
  that has waited for a frame instead, the frame being painted by then, whose hook has run, is the
  first one kept, and it shows the page for a time before 0.
- A lesson's YouTube cut: `pageant record LESSON --youtube` records the same lesson with no captions
  drawn into the picture, into `out/youtube/<folder>/` (`bundle.YOUTUBE_CUT`), for YouTube to show
  the `captions.vtt` written beside it, which a viewer can turn off or have translated. The lesson's
  own recording keeps its captions in the picture for a learning site, and the pack takes it.
  `pageant youtube-text` writes each lesson's upload from its YouTube cut where one was recorded,
  as its chapters are timed to that video.
- A YouTube thumbnail: the YouTube cut composes `thumbnail.jpg` (1920×1080, under YouTube's 2 MB)
  from the lesson's `thumbnail` words (a short title, a `*starred*` part in the accent colour, an
  optional kicker and brand) beside its mark, and the frame it chose with `Studio.thumbnail()`, which
  is zoomed where the camera was. It is drawn on a page of Pageant's own once the film stops rolling,
  in Inter where the fonts answer.
- A phone's screen (`Lesson.screen`, `camera.PHONE`): a lesson filmed on a 360×640 screen painted at 3,
  for a vertical video of 1080×1920, its page laid out for the phone and the overlay too, with the
  caption above the foot a vertical video's player covers, and a fingertip for the pointer. The
  camera stays still on it, so it takes no `zoom` and no thumbnail, and it keeps its captions in the
  picture rather than having a YouTube cut. The report holds a vertical video to a Short's rules: three
  minutes at most, no end screen and no chapters, and three seconds after its last line at most.
- `Studio.cut()`: what the steps inside take is left out of the video, as an edit cuts a wait (a payment
  processing, a slow page). The page's time runs on; the film's clock, which is the video's, does not,
  so captions, voice and clicks stay where they were.
- YouTube Shorts' uploads (`youtube.Short`): a pages file's `SHORTS`, each a lesson of its own on a
  phone's screen, from a lesson of the path, whose `youtube.txt` links to that lesson's page and names
  it as its Related video.
- A recording's report (`pageant.report`): `report.md` and `report.json` beside the video, and what
  they found worth a look in what `pageant record` prints. It holds the checks made by hand before
  publishing, read off the recording's own log: the loudness and true peak against the lesson's
  target, a caption up long after its voice, the longest stretch with nothing said and the longest
  with no frame changing (title and end cards aside), the distinct frames of the busiest second of
  motion, the seconds after the last line that YouTube's end screen takes, and the chapters YouTube
  makes. A finding never stops a recording.
- A card's `points`: a short list under its title, numbered, or ticked for a recap (`"checks": True`),
  and `Studio.tell`, which brings them up one at a time as a line read over the card names them, so a
  lesson can open on what it covers and close on what it showed. A point added to a card on screen
  fades up into place; the rest stay as they are.
- The lesson engine, moved out of [Bailey](https://github.com/sigrix-io/bailey)'s `lessons/` with
  its tests: the studio that drives a product's page in Chromium and captures every frame, the
  filmed terminal, the voice (Kokoro, on the recording machine), the music made there, the mix,
  the captions and chapters, the lesson bundle and its pack, and each lesson's YouTube text.
- The start hook: a lesson names the app it films, and the studio asks it to start. `Command`
  starts a process and reads its address from what it prints, and `StaticSite` serves a folder.
  The engine names no product it films, which `tests/test_boundary.py` keeps so.
- The `pageant` command: `record`, `pack`, `youtube-text`, and `example`, which writes the
  example lesson into a folder to record and change.
- The example lesson, Notebook: a one-page app the package ships, filmed in three chapters, with
  a terminal. CI records it from a fresh install of the wheel.
- `import pageant` needs only the standard library. Recording takes the `record` extra.
- The format written down: `SPEC.md`, and a JSON Schema for `lesson.json` (`sigrix-lesson/1`)
  and for `path.json` (`sigrix-learning-path/1`), each with a case table of documents a reader
  takes and documents it refuses with the reason (`src/pageant/schemas/1/`, read through
  `pageant.schema`). Each schema's `$id` is the address it is published at,
  `https://sigrix.io/schemas/pageant/1/`.
- Every page and path the writer writes is held to its schema: `bundle.page_json`,
  `bundle.path_json` and `bundle.pack` refuse one the import would refuse, with every reason
  (`bundle.ManifestRefused`), and `pageant record` stops on such a page before anything is
  filmed.
- `pageant rehearse LESSON.py` (`studio.rehearse`): the lesson run through as `record` runs it, its
  app started and its setup and steps run on its page in Chromium, with nothing spoken, no frame
  captured and no wait longer than a quarter of a second, so a step the app no longer has is found
  in a fraction of a recording's time. It stops where `record` would, keeping the page as
  `failure.png` in the lesson's folder, and writes nothing else there. It takes the record extra,
  and not ffmpeg. CI's record job rehearses the example before recording it.
- `s.arrive(url)`: waits for the page a step went to, loaded, with what was on screen drawn on it,
  so the step after a click that goes to another page does not start on the page before.
- `tests/test_studio.py` drives the studio in Chromium, and CI's studio job runs it with the
  record extra installed; elsewhere it is skipped.
- `Lesson.pronounce`: words the voice says differently from how they are written, respelled in
  every line it speaks, the captions keeping the written form (`pageant.pronounce`). A domain's
  `.io` was read as one syllable ("dot ee-oh") until a lesson could respell it once.
- `Lesson.label_corner` and `Lesson.label_seconds`: the chapter label can sit top left, and come
  down a few seconds after its chapter starts, on whatever page the lesson is on by then, rather
  than staying over an app's own controls at the top right. Unset, it stays where and as long as
  it did.
- `Lesson.loudness`: the mix's target in LUFS, -16 unless a lesson says, the level web players
  expect, or -14, the level YouTube plays every video at and the one it turns nothing up to.
- `s.paste(locator, text)`: puts long text in at once, as a paste does, rather than typing it a
  key at a time.
- Every frame of the video painted, 60 a second, on a clock the film keeps (`pageant.film`):
  Chromium's headless shell paints a frame only when asked, and the page's own time (its timers,
  CSS transitions and animations, smooth scrolls) moves on a frame's worth at a time, so motion is
  as even on a slow computer as on a fast one. A page's time waits for what it fetches, so it loads
  in the video in the frames its scripts take; a fetch that never ends is let run past after two
  seconds. A frame the same as the one before is held rather than written again.
- The camera (`Lesson.zoom`, `pageant.camera`): a spotlight is zoomed in on, as large as fits above
  the captions and no more than `zoom` times, painted at that size rather than stretched, while the
  captions, the label and the cards keep their size; it moves back out when the spotlight lifts,
  before a scroll, before the pointer goes outside the view, and at once on a page change, the
  terminal or a card. `s.spot(..., zoom=)` sets it for one spotlight.
- The pointer moves along a gently curved path that speeds up and slows down as a hand does, a
  point a frame, and the page sees one mouse move, at its end, so a hover menu does not flicker open
  on its way. `s.type` types a key every frame or more.

### Fixed

- Every video is its film's frames, in order, each held as long as the film held it. It was encoded from a
  list that gave each kept JPEG its seconds, which ffmpeg 6 times in a JPEG's 1/25 s time base: on a page in
  motion one frame in twelve came out repeated and another skipped, and most landed two or three frames late,
  so slow pans and rotations juddered. The list now names a file once for each frame and is read at 60 fps
  (`film.concat(shots)`, which no longer takes `by_frame`). Recording a lesson again changes the frames of
  any video with a page in motion.
- The calm bed (`music.compose`) is as long as it is asked for under four seconds too, where its four-second
  fade-out raised a `ValueError`, so a narrated video under three seconds (the bed is asked for a second
  more) stopped in the mix after its film was made and its voice spoken. A fade longer than the bed is
  drawn over the whole of it; every length that worked before gives the same samples.
- The install command in the README, and the one `pageant record` and `pageant rehearse` print when
  the record extra is missing, named `pageant[record]` on PyPI, where there is no `pageant` yet, so it
  failed. They install from GitHub, `pip install "pageant[record] @ git+https://github.com/sigrix-io/pageant"`,
  until a release is published.
- A frame from another site that asks for an agent cluster of its own (`Origin-Agent-Cluster: ?1`) is
  drawn by its page's renderer (`--disable-site-isolation-trials` in `film.FLAGS`). Every frame of
  Stripe's Checkout page asks, its card form's too, and with them in a renderer of their own Chromium
  stopped painting once a lesson arrived on the page, in every rehearsal; with them in the page's, in
  none. Deterministic mode already refuses
  `--site-per-process`; this turns off the isolation a page can still ask for, and leaves Playwright's
  own `--disable-features` list as it is.
- A frame whose answer is lost no longer holds the film for ever. A page that went to another while its
  time moved on a frame could take with it the renderer that would have said so, and the film waited,
  idle, until the recording was killed. It asks again every `STUCK` seconds, and paints the frame
  after `ASKS` asks; and a frame Chromium does not paint in `PAINT_SECONDS` (60) stops the recording
  with that said.
- The screen a lesson is filmed on is set on its page (`Emulation.setDeviceMetricsOverride`, keeping the
  browser's own scale). Chromium's headless shell opens every page at 1280×720 whatever `--window-size`
  says, which the studio passed it and which only ever matched by chance.
- A page on another site than the one before it (a payment provider's checkout, and the app it sends
  the buyer back to) held its CSS animations at their first keyframe: a menu that fades in was open,
  and took clicks, but never showed, and a title card never came up. Chromium draws such a page with a
  renderer of its own, whose clock starts at the machine's time, which a recording's frames had fallen
  tens of seconds behind; frames timed before a page's time leave its animations waiting for them. The
  film reads where each renderer's clock began (`virtualTimeTicksBase`, in every answer to its
  `setVirtualTimePolicy`) and moves the frames' times on to `BEHIND` (0.1 s) short of the page's time:
  a frame level with it was never drawn on Stripe's Checkout page.
- A step on a page still in its view transition (an app's CSS `@view-transition`) was swallowed: until
  the transition ends, the page hit-tests as `<html>`. A step now waits for it, as a person does, and
  skips one still running after `TRANSITION_FRAMES` (1.5 s), through the handle the page was
  revealed with. A step's own waits for the page (Playwright's) take up to `WAIT_SECONDS` (180) of the
  machine's time, not 30: the page moves only as frames are painted, which a busy machine paints slower.
- A request a page keeps open (a stream, a long poll) cost the film `STUCK` seconds on every frame, so a
  page change's view transition could take half a minute and a click land on a page still in it. The film
  now watches its page's requests (CDP `Network`), and while one has been open longer than `STUCK`, the
  page's time runs on without waiting for fetches, so it costs one wait.
- A click pressed where its element was when the pointer set off, so one the page moved on the way (a
  banner coming in above it) was missed. It is pressed where the element is when the mouse goes down.
- A lesson that goes from page to page keeps what is on screen. The overlay starts afresh in each
  document a page loads, so after a click on a link, a form post or a server redirect, the next
  page had no chapter label and no caption, and drew the pointer at the middle of the screen until
  the mouse next moved, though the captions file had the caption on. The studio now keeps the
  label, the caption, the title card and where the pointer is, and hands them to each new document
  in a script that runs as it starts, so its first frame has them; it draws them again as the page
  loads, for a step that ran meanwhile, and an overlay call a page load cuts off is made again on
  the page that replaced it. The overlay is built as soon as a page has a body, rather than once
  it has loaded, and draws no pointer until something places it.
- A click after a long scroll lands on its target. `glide`, and so `click`, read where the target
  was 450 ms into its smooth scroll, which Chromium runs for up to 1.5 s, so after a long one the
  pointer went where the target had been on the way. It now waits, after the same pause, until two
  reads of the target's box 120 ms apart put its middle in the same place, for three seconds from
  the scroll's start at most; `spot` waits the same way before drawing the spotlight.
- A `failure.png` left by an earlier run is removed when a lesson is recorded or rehearsed again,
  so one in a lesson's folder is from the last run.
- The mix is set to its loudness in two passes (`pageant.loudness`): one pass of `loudnorm` left
  a lesson mixed for -16 LUFS at -16.6 LUFS, measured.
- The spotlight comes up where its element is, rather than sliding there from where it last was:
  on a page just opened, from the screen's corner. Moving to an element out of view, it is taken
  down before the page scrolls there, rather than trailing the last element off the screen.
- A step that fails keeps its page as `failure.png` at the video's own 1920x1080, painted by the
  film, and on a page with nothing moving too: Chromium's own screenshot, which it used, waits for a
  frame with something new in it, which a still page under the film never paints.
- `spot` and `glide` do not scroll to an element in view: all of it on screen, and either in a
  bar that stays put as the page scrolls or clear of the captions with nothing over it. Chromium
  scrolls the page under a sticky top bar to bring a control in it nearer, so pointing at an
  app's cart or account menu moved the page under the bar; and a page moved under the pointer
  for nothing.

### Changed

- `narrate.Voice.say` takes a speed and returns a `narrate.Said`, and `narrate.speak` writes the words'
  times beside the clip; `clip_name` takes the speed a line is spoken at.
- The voice is the half-precision model file of kokoro-onnx's `model-files-v1.1` release,
  `kokoro-v1.0.fp16.onnx` (about 164 MB), which reports each phoneme's duration; the int8 file of
  `model-files-v1.0` reported none. The voices file is the same. It is not the same recording: a line
  may run a few tenths of a second longer. A clip's name in the cache now holds the model file's
  digest, so a line the old file spoke is spoken again rather than played.
- The YouTube cut (`pageant record --youtube`) is 2560×1440: the same 1280×720 page, painted at 2
  (`camera.YOUTUBE`), as YouTube serves 1440p in VP9 or AV1 and a small channel's 1080p in H.264. The
  lesson's own recording stays 1920×1080. A film's frame size is its screen's (`Film.screen`,
  `film.crop`), so a zoomed frame is whole at any scale; the thumbnail is kept in the best JPEG
  quality under YouTube's 2 MB.
- The music bed goes in sections of eight bars, 24 seconds each (`music.plan`). The bed's own
  progression (Dmaj9, Bm7, Gmaj7, A(add9)) opens it and comes back between three others in the
  key. The arpeggio takes a new figure each section, from four rhythms and four orders through
  the chord, and rests for a section now and then. The bed was one progression played the same
  way throughout, so a lesson of five minutes heard it come round a dozen times. Its first section
  is as it was, so a lesson opens as before; the same length still gives the same track, and a
  longer bed begins with a shorter one's sections.
- Recording takes Chromium's headless shell (`chrome-headless-shell`), which `playwright install
  chromium` installs beside Chromium: `--chromium` and `PAGEANT_CHROMIUM` name one. A Chromium
  that cannot paint a frame when asked stops the recording with that said.
- The video is 60 frames a second, rather than 30.
- A product's YouTube tags are one word each, as the people uploading the lessons want them:
  `pageant youtube-text` stops on a tag holding a space, naming it and its joined spelling
  (`ai marketplace` is `aimarketplace`), before anything is written. Tags were phrases, and the
  example's `video lesson` is `videolesson` now.

### Changed, from Bailey's `lessons/`

- A YouTube description ends with the product's `Product`: its name, what it is, where to get
  it, where all its lessons are, and what in them is scripted, which were Bailey's constants.
- A lesson's pages name the site they are published on (`LearningPath.site`), `sigrix.io`
  unless they say otherwise.
- The voice and its lines are kept in `~/.cache/pageant/`, and `PAGEANT_CHROMIUM` names a
  Chromium already installed.
- A chapter's label stays on screen when a lesson goes to the terminal.
