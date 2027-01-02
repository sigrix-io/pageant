# Pageant's formats

This page is the formats Pageant shares with other programs: the lesson bundle and its pack, which a
learning site imports, and [the storyboard](#a-storyboard), which `pageant short` renders.

## The lesson bundle

A recorded lesson reaches a learning site as a **bundle**: a folder holding its page and its media
under fixed names. A **pack** is a zip of bundles with the learning path that lists them. Sigrix's
Learn console imports a pack in one step: it checks every lesson, shows what importing it will do,
and saves it. `pageant record` writes a bundle and `pageant pack` writes a pack.

The bundle has two documents, each with its own name and major version, which every copy of it
says in its `format` member:

- `lesson.json`, a lesson's page: **`sigrix-lesson/1`**;
- `path.json`, a pack's learning path: **`sigrix-learning-path/1`**.

Each has a JSON Schema and a case table, in [`src/pageant/schemas/1/`](src/pageant/schemas/1/).
This page says the same in words, and what no schema can say.

## A bundle

A folder, found by the `lesson.json` in it:

| File | | What it is |
| --- | --- | --- |
| `lesson.json` | required | The lesson's page: below. |
| `video.mp4` | required | The lesson's video: H.264, with its sound in AAC, in an MP4 whose header (`moov`) comes before its media, so a browser can start playing it before it has all of it (ffmpeg's `-movflags +faststart`). |
| `captions.vtt` | optional | The captions, in WebVTT, as UTF-8. |
| `chapters.vtt` | optional | The chapters, in WebVTT: a cue a chapter, its text the chapter's title. |
| `cover.jpg` | optional | The video's poster and the page's cover. It may be `cover.jpeg`, `cover.png` or `cover.webp` instead, but a bundle has one cover at most. |

A reader passes over any other file in the folder, such as `chapters.txt`, which `pageant record`
writes beside the bundle for a YouTube description, or what a Mac adds to a zip.

### `lesson.json`

A JSON object, in UTF-8.

| Member | Required | What it is |
| --- | --- | --- |
| `format` | yes | `"sigrix-lesson/1"`. |
| `slug` | yes | The lesson's address on the site, `/learn/<slug>`: lowercase letters and digits in words joined by single hyphens, such as `notebook-lesson-1-your-first-note`, at most 120 characters. An import updates the lesson already at that address, if there is one, and adds it otherwise. |
| `title` | yes | The page's title: not blank, at most 200 characters. |
| `summary` | yes | A sentence or two under the title, and the page's description for search: not blank, at most 600 characters. |
| `category` | yes | The section of the site the page is filed under: one of `foundations`, `tutorials`, `patterns`, `seller`, `buyer` and `case`. |
| `tags` | no | The tags the site lists the page under, at `/learn/tag/<tag>`: a list of at most 8, each once, each lowercase letters and digits in words joined by single hyphens, at most 32 characters. |
| `body_markdown` | no | The page's text under its video, in Markdown, at most 16,384 characters: half the 32,768 UTF-16 code units Sigrix keeps of a page's text, so that a text this long fits whatever its characters are (an emoji is two code units). |
| `read_minutes` | no | How long the page takes, in whole minutes from 1 to 180, written as a whole number (`5`, not `5.0`). Without it, the site takes the video's length to the nearest minute. |
| `youtube_url` | no | The same video on YouTube, which the page links to and never embeds: `https://www.youtube.com/watch?v=<id>` or `https://youtu.be/<id>`. Left out until the video is there, so an import keeps a link the page already has. |

## A pack

A zip of one or more bundles, at any depth: a zip of one bundle's files, a zip of its folder and a
zip of a folder of folders all read the same. Beside the bundles it may carry one `path.json`,
the learning path that lists them on the site. A slug is the slug of one bundle in a pack: a reader
refuses the second bundle that has it.

### `path.json`

A JSON object, in UTF-8.

| Member | Required | What it is |
| --- | --- | --- |
| `format` | yes | `"sigrix-learning-path/1"`. |
| `title` | yes | The path's title: not blank, at most 120 characters. An import updates the path of the same title, if there is one. |
| `audience` | no | Who the path is for, in a few words: at most 60 characters. |
| `description` | no | What the path covers, in a sentence or two: at most 280 characters. |
| `lessons` | yes | Each lesson's slug, once, in the order the lessons are taken: from 1 to 12 of them, each at most 120 characters. Each is a lesson in the pack or one already on the site. |

## A storyboard

A vertical video as its scenes in order, each a line and what it shows, made from files a person has and free
stock footage. It is
a JSON object, in UTF-8, whose format is **`pageant-storyboard/1`**. `pageant short` renders one, from
this document or from a Python file that says the same, and holds both to what is here; a program that
drafts storyboards holds its drafts to the same schema and case table.

A file a storyboard names is a path from the storyboard's own folder, or an absolute one. It is a file:
a storyboard names no address. What it has no file of it may ask for by search words (`stock`, below).

### A storyboard's members

| Member | Required | What it is |
| --- | --- | --- |
| `format` | yes | `"pageant-storyboard/1"`. |
| `page` | yes | The video's page: below. |
| `voice` | no | The voice that speaks the lines, by name, at most 60 characters: `af_heart`, unless it says. |
| `speed` | no | How fast the voice speaks, from 0.5 to 2: 1, its own pace, unless it says. |
| `language` | no | The lines' language, at most 16 characters, such as `en-us`, which it is unless it says: what the voice speaks in, and the audio track's language tag. |
| `music` | no | What plays under the lines: below. Left out, it is the calm bed. |
| `mark` | no | The product's mark, which the cards draw: an SVG, PNG, JPEG or WebP file, its path at most 500 characters. |
| `mark_corner` | no | `top-left` or `top-right`: the corner of what the players leave clear that the mark is drawn in, small, over every scene but a card. Left out, only the cards draw it. |
| `picked` | no | `true` for a storyboard whose every clip of stock footage has to be one a person named (its `pick`): a scene with none named then stops the render. |
| `scenes` | yes | The scenes, in order: from 1 to 60 of them, each as below. |

### `page`

`folder` and a lesson's members (`lesson.json`, above), with the same rules; `category` may be left out.

| Member | Required | What it is |
| --- | --- | --- |
| `folder` | no | The folder the video is written into: words as a slug's, at most 120 characters. The slug, unless it says. |
| `slug` | yes | The video's name for an upload: at most 120 characters. |
| `title` | yes | The video's title: not blank, at most 200 characters. |
| `summary` | yes | A sentence or two about it: not blank, at most 600 characters. |
| `category` | no | `tutorials`, unless it says. |
| `tags` | no | At most 8, each once, each at most 32 characters. |
| `body_markdown` | no | The page's text, at most 16,384 characters. |
| `youtube_url` | no | The same video on YouTube, once it is there. |

### `music`

| Member | Required | What it is |
| --- | --- | --- |
| `bed` | no | One of Pageant's own beds, by name, at most 32 characters: `calm`; `seeded`, the calm bed in a key and at a tempo drawn from the page's folder; or `none`, for no music. |
| `file` | no | An audio file in place of a bed, looped to the video's length and faded out at its end: its path, at most 500 characters. |
| `level` | no | How much of the track the mix keeps, from 0.01 to 1: 0.14, unless it says. |
| `duck` | no | How far the voice presses the music down, from 0, not at all, to 6: 1, unless it says. |
| `tempo` | no | The `file`'s beats a minute, from 30 to 300. Left out, its beat is not known. A bed has its own: `calm` is 80. |
| `first_beat` | no | The time of the `file`'s first beat, from 0, which it is unless it says, to 60 seconds. |

### A scene

| Member | Required | What it is |
| --- | --- | --- |
| `text` | yes | The line, as the caption shows it: not blank, at most 200 characters. |
| `spoken` | no | What the voice says, where it says the line differently: at most 400 characters. |
| `speed` | no | How fast the voice speaks this line, from 0.5 to 2, in place of the storyboard's `speed`. |
| `silent` | no | `true` for a line that is shown and not spoken. |
| `style` | no | How a silent line is drawn: `caption`, unless it says, in a box at the foot; or `statement`, large and heavy, on three lines at most, in the middle of what the players leave clear, over a darkened picture. A `*starred*` part of a statement is in the accent colour, and its stars are not shown. |
| `shade` | no | How a statement's picture is darkened: `even`, unless it says, or `graded`, most behind the line. |
| `beats` | no | How many beats of the music a silent scene lasts, from 1 to 64. Left out, the fewest its line can be read in. |
| `seconds` | no | How long a silent scene lasts, from 0.5 to 60, in place of `beats`. It runs on to a beat, where there is one. |
| `join` | no | How the scene before gives way to this one: `cut`, unless it says, or `fade`, a cross-fade of half a second. |
| `footage` | no | A video clip: below. |
| `still` | no | A picture: below. |
| `card` | no | A card: below. |
| `stock` | no | A clip of stock footage: below. |

### `footage`

Its own sound is dropped.

| Member | Required | What it is |
| --- | --- | --- |
| `file` | yes | The clip's file: its path, at most 500 characters. |
| `start` | no | Where in the clip the scene starts, in seconds, from 0, which it is unless it says. |
| `loop` | no | `true` for a clip that, where it ends before its scene, starts again from its beginning. Nothing loops unasked. |
| `focus` | no | The point the picture is cropped about, where its shape is not the frame's: 2 numbers from 0 to 1, shares of its width and its height. `[0.5, 0.5]`, its middle, unless it says. |

### `still`

Held with a slow move in: 1.08 times larger at the scene's end.

| Member | Required | What it is |
| --- | --- | --- |
| `file` | yes | The picture's file, a PNG, JPEG or WebP: its path, at most 500 characters. |
| `focus` | no | The point it is cropped about and moved in on: 2 numbers from 0 to 1, as footage's. |

### `card`

| Member | Required | What it is |
| --- | --- | --- |
| `title` | yes | The card's title: not blank, at most 120 characters. |
| `kicker` | no | A few words over the title, at most 60 characters. |
| `sub` | no | A sentence under it, at most 200 characters. |
| `points` | no | A short list under them, numbered: at most 6, each at most 80 characters. |
| `checks` | no | `true` for points that are ticked rather than numbered. |
| `picture` | no | A picture over the words: an SVG, PNG, JPEG or WebP file, its path at most 500 characters. |
| `mark` | no | `false` for a card without the storyboard's `mark`. |

### `stock`

A clip of free stock footage, found by search words, cut to the scene as `footage` is, and credited beside the
video.

| Member | Required | What it is |
| --- | --- | --- |
| `words` | yes | What to search for, in English, for this scene alone: not blank, at most 100 characters. |
| `pick` | no | The clip a person chose, by its source and its id there, such as `pexels:123`: at most 100 characters. Left out, the first that fits is taken. |
| `start` | no | Where in the clip the scene starts, in seconds, from 0, which it is unless it says. |
| `focus` | no | The point the picture is cropped about: 2 numbers from 0 to 1, as footage's. |

### What the schema cannot say

A reader refuses a storyboard that breaks one of these, and the case table's `beyond` has each:

- A scene shows one of `footage`, `still`, `card` and `stock`: not none, and not two.
- A `pick` is from a source the reader has, `pexels` or `pixabay`, and no two scenes pick the same clip. A new
  source needs no new version.
- The first scene does not `fade`: there is none before it.
- A `silent` scene has no `spoken` and no `speed`, and a scene that is not has no `beats` and no `seconds`.
- A scene has `beats` or `seconds`, not both, and `beats` only where the music has a tempo.
- A `statement` is `silent` and is not over a `card`. Its stars are in pairs, with words beside them. `shade` is a
  statement's alone.
- `tempo` and `first_beat` are a `file`'s, and `first_beat` is beside a `tempo`.
- `mark_corner` is beside a `mark`.
- `music` names a `bed` or a `file`, not both, and a bed the reader has. A new bed needs no new version.

And a renderer refuses, naming each scene, before it writes anything:

- a file that is not there, or is not what the scene shows it as;
- a clip or a still smaller, as it is shown, than the frame, 1080×1920, in its width or its height;
- a clip with less left after its `start` than its scene lasts, unless it may `loop`. A spoken scene lasts
  its line with 0.25 s before it and 0.45 s after. A silent one lasts what its line takes to read, 60 ms a character
  and never under 2.4 s, and 8 frames more for a statement, which comes up over them; or its `beats` or `seconds`.
  Each is rounded up to a whole frame, of 60 a second. Where the music has a tempo, a silent scene starts on a
  beat and ends on one: it, and a spoken scene before it, run on to the next. A scene runs on for the half second of a fade into the
  next, and its clip has to last that too. What a line lasts is known once it is spoken, so a spoken
  scene's clip is checked then;
- a silent scene given fewer `beats` or `seconds` than its line takes to read, with the beats it needs;
- a statement that does not fit on three lines, or has a word wider than the frame: nothing is shrunk to fit;
- a `file` with a `tempo` that ends before the video does and, started again, would be off its beat;
- a scene of stock footage no clip fits. One fits if a file of it covers the frame, it lasts its scene, and no
  other scene shows it;
- a scene of stock footage with no `pick`, where the storyboard says `picked`.

## What a reader does

- It refuses a document whose `format` it does not know, and reads a member it does not know as if
  it were not there, so a writer that adds one does not stop an older reader.
- It holds each document to its schema, and the case tables say what that means at every edge:
  each document a reader takes, and each it refuses with the reason (the member, and the rule).
- It holds each file of a bundle to what the site's upload takes for that kind of file, and says
  which file and why when it refuses one.
- It refuses one lesson of a pack without refusing the others, and a path that lists a lesson
  that will be neither in the pack nor on the site.

## The schemas and their case tables

| Document | Schema | Case table |
| --- | --- | --- |
| `lesson.json` | [`lesson.schema.json`](src/pageant/schemas/1/lesson.schema.json), at `https://sigrix.io/schemas/pageant/1/lesson.schema.json` | [`lesson.cases.json`](src/pageant/schemas/1/lesson.cases.json) |
| `path.json` | [`path.schema.json`](src/pageant/schemas/1/path.schema.json), at `https://sigrix.io/schemas/pageant/1/path.schema.json` | [`path.cases.json`](src/pageant/schemas/1/path.cases.json) |
| A storyboard | [`storyboard.schema.json`](src/pageant/schemas/1/storyboard.schema.json), at `https://sigrix.io/schemas/pageant/1/storyboard.schema.json` | [`storyboard.cases.json`](src/pageant/schemas/1/storyboard.cases.json) |

The schemas are JSON Schema 2020-12. Each is published at the address its `$id` names, which ends
in its format's major version. A case table holds `valid`, the documents a reader takes, and
`invalid`, the documents it refuses. Each refused case is made by one RFC 6902 change (a JSON
Patch operation) to a document it takes, so that it is refused for that change and nothing else,
and it gives the reason. The reason is a JSON Pointer to
the member the rule is about, and the schema keyword that refuses it. For a member a document must
have, that is the member it lacks; for an item of a list, the item. A case whose `times` is a
number repeats its change's value that many times, for a text too long to write out. The storyboard's table also holds
`beyond`: documents its schema takes and a reader refuses by a rule the schema cannot state, whose reason
is the member alone. Every
implementation runs both tables: a writer holds what it writes to them, and a reader with a
checker of its own holds that checker to them, so that the two cannot disagree about what the
format allows.

## Versions

A change a reader of `/1` can pass over, such as a new member, keeps the version. A change a
reader of `/1` would misread or refuse is a new major version, `sigrix-lesson/2`. Its schema is
published at a new address, `https://sigrix.io/schemas/pageant/2/`, beside the old one. A published
address is never withdrawn and never reused for anything else. Pageant writes the versions the
import reads, and moves to a new one only once the import reads it.
