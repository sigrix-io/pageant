"""Stock footage found by search words: chosen by a rule or picked by a person, kept, credited, refused when nothing fits.

A scene may show ``Stock("typing on a laptop", length=4)``: search words, in English, for that scene
alone. A :class:`Source` is the one small interface a footage site implements, ``search`` (words, shape,
least length) to :class:`Candidate`\\ s and ``fetch`` a candidate to a file. Two ship, over ``urllib``:
:class:`Pexels` and :class:`Pixabay`, whose keys are read from ``PEXELS_API_KEY`` and ``PIXABAY_API_KEY``.

The rule that chooses (:class:`Rule`): the clip is upright, or wide enough to cover the frame; at least as
long as its scene; at least 1,080 pixels wide; and no clip twice in one video. :func:`plan` searches every
scene and answers a :class:`Plan` that lists each candidate with the one taken (``footage.json``), so a
person can name another by its id (``Stock(..., pick="pexels:123")``). A plan made with
``require_picks=True`` renders only from clips a person named, and a scene with none named stops it.
Without that, the first candidate that passes is taken. A scene nothing fits stops the run, naming the
scene and its words; nothing is filled in with whatever a search returned.

Searches are kept 24 hours and files for good, in ``~/.cache/pageant/footage/``. Each source's limits are
read from its answers, and a run that reaches one stops and says when it lifts. :func:`fetch_plan` fetches
what the plan shows and nothing more, and :func:`credits` is ``credits.json``: every clip's source, page,
maker and the terms it was taken under.

No credential is stored, printed or logged: Pixabay takes its key in the address, so an error names the
variable and the host, never an address. Standard library only.

The terms of each source were read when it was added; see the README for which, and when.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import time
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from pageant import publish

#: Where searches (24 hours) and files (for good) are kept.
CACHE = Path.home() / ".cache" / "pageant" / "footage"
#: How long a search is kept: Pixabay's terms ask that requests be cached for 24 hours.
SEARCH_TTL = 24 * 60 * 60
#: The narrowest a clip may be, in pixels.
MIN_WIDTH = 1080
FOOTAGE = "footage.json"
CREDITS = "credits.json"
SHEET = "contact-sheet.html"


class Refused(Exception):
    """A scene or a source that cannot go on, with the sentence that says why."""


class RateLimited(Refused):
    """A source's limit is reached: ``until`` is when it lifts, as seconds since the epoch."""

    def __init__(self, message: str, until: float) -> None:
        super().__init__(message)
        self.until = until


@dataclass(frozen=True)
class Frame:
    """The picture the footage fills."""

    width: int = 1080
    height: int = 1920


@dataclass(frozen=True)
class Stock:
    """A scene shown with stock footage found by ``words``, which are English and for this scene alone."""

    words: str
    #: How long the scene lasts, in seconds: the least a clip may last.
    length: float = 0.0
    #: A person's choice, ``"pexels:123"``: the clip taken whatever the rule says of the others.
    pick: str | None = None


@dataclass(frozen=True)
class Rule:
    """What a clip must be to be chosen."""

    frame: Frame = field(default_factory=Frame)
    min_width: int = MIN_WIDTH

    def file_fits(self, width: int, height: int) -> bool:
        """Whether a file of this size fills the frame: upright, or wide enough to cover it."""
        if width < self.min_width:
            return False
        if height >= width:
            return True
        return width >= self.frame.width and height >= self.frame.height

    def verdict(self, candidate: Candidate, length: float) -> str:
        """``""`` when the candidate passes, otherwise why not."""
        if candidate.duration < length:
            return f"lasts {candidate.duration:g}s, the scene {length:g}s"
        if not any(self.file_fits(file.width, file.height) for file in candidate.files):
            return "no file of it is upright or wide enough to cover the frame at 1,080 pixels wide"
        return ""


@dataclass(frozen=True)
class File:
    """One rendition of a clip that can be fetched."""

    url: str
    width: int
    height: int


@dataclass(frozen=True)
class Candidate:
    """A clip a source found."""

    source: str
    id: str
    #: The clip's page on its source, which a credit links to.
    page: str
    maker: str
    maker_page: str
    duration: float
    files: tuple[File, ...]
    #: A still of the clip, for the contact sheet.
    preview: str = ""

    @property
    def key(self) -> str:
        return f"{self.source}:{self.id}"

    def best_file(self, rule: Rule) -> File:
        """The smallest file that fits the rule: the fewest bytes that still fill the frame."""
        fitting = [file for file in self.files if rule.file_fits(file.width, file.height)]
        if not fitting:
            raise Refused(f"{self.key} has no file that fits")
        return min(fitting, key=lambda file: (file.width * file.height, file.url))


class Source(Protocol):
    """What a footage site implements."""

    name: str
    #: The terms the clips are taken under, linked from each credit.
    terms: str

    def search(self, words: str, upright: bool, least_length: float) -> list[Candidate]: ...

    def fetch(self, candidate: Candidate, rule: Rule, path: Path) -> None: ...


# ── The two sources ──────────────────────────────────────────────────────────


def _key(variable: str, environ: Mapping[str, str]) -> str:
    value = environ.get(variable, "").strip()
    if not value:
        raise Refused(f"{variable} is not set: it holds the key this source needs.")
    return value


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


class _Site:
    """What the two sources share: a key from the environment, a transport, limits read from answers."""

    name = ""
    variable = ""
    terms = ""
    #: HTTP statuses that mean the key was refused.
    key_statuses: tuple[int, ...] = (401, 403)

    def __init__(
        self,
        transport: publish.Transport = publish.urllib_transport,
        environ: Mapping[str, str] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._transport = transport
        self._environ = os.environ if environ is None else environ
        self._clock = clock

    def _reset(self, answer: publish.Response) -> float:
        raise NotImplementedError

    def _get(self, url: str, headers: Mapping[str, str] | None = None) -> publish.Response:
        """One request, its answer read for refusals and limits; no message holds ``url``."""
        try:
            answer = self._transport(publish.Request("GET", url, headers or {}))
        except (publish.Unsent, publish.Uncertain) as error:
            raise Refused(f"{self.name}: {error}") from None
        if answer.status in self.key_statuses:
            raise Refused(f"{self.name} refused the key in {self.variable}: check that it is current.")
        if answer.status == 429 or answer.headers.get("x-ratelimit-remaining") == "0" and not answer.ok:
            until = self._reset(answer)
            raise RateLimited(f"{self.name}'s limit is reached; it lifts at {_when(until)}.", until)
        if not answer.ok:
            raise Refused(f"{self.name} answered {answer.status}.")
        return answer

    def fetch(self, candidate: Candidate, rule: Rule, path: Path) -> None:
        answer = self._get(candidate.best_file(rule).url)
        partial = path.with_name(path.name + ".partial")
        partial.write_bytes(answer.body)
        partial.replace(path)

    def _reset_from(self, answer: publish.Response, absolute: bool) -> float:
        raw = answer.headers.get("x-ratelimit-reset", "")
        try:
            number = float(raw)
        except ValueError:
            return self._clock() + 3600
        return number if absolute else self._clock() + number


def _when(until: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(until))


class Pexels(_Site):
    """Pexels' video search. Its key is in ``PEXELS_API_KEY``, sent as a header."""

    name = "pexels"
    variable = "PEXELS_API_KEY"
    terms = "https://www.pexels.com/license/"
    API = "https://api.pexels.com/videos/search"
    PER_PAGE = 20

    def _reset(self, answer: publish.Response) -> float:
        # Pexels' reset is a UNIX timestamp.
        return self._reset_from(answer, absolute=True)

    def search(self, words: str, upright: bool, least_length: float) -> list[Candidate]:
        query = {"query": words, "per_page": self.PER_PAGE}
        if upright:
            query["orientation"] = "portrait"
        url = f"{self.API}?{urllib.parse.urlencode(query)}"
        data = self._get(url, {"Authorization": _key(self.variable, self._environ)}).json()
        found = []
        for item in data.get("videos", []) if isinstance(data, dict) else []:
            if not isinstance(item, dict):
                continue
            user: dict[str, Any] = item["user"] if isinstance(item.get("user"), dict) else {}
            files = tuple(
                File(_text(f.get("link")), int(_number(f.get("width"))), int(_number(f.get("height"))))
                for f in item.get("video_files", [])
                if isinstance(f, dict) and f.get("file_type") == "video/mp4" and f.get("link")
            )
            found.append(
                Candidate(
                    self.name,
                    str(item.get("id", "")),
                    _text(item.get("url")),
                    _text(user.get("name")),
                    _text(user.get("url")),
                    _number(item.get("duration")),
                    files,
                    _text(item.get("image")),
                )
            )
        return found


class Pixabay(_Site):
    """Pixabay's video search. Its key is in ``PIXABAY_API_KEY``, which Pixabay takes in the address."""

    name = "pixabay"
    variable = "PIXABAY_API_KEY"
    terms = "https://pixabay.com/service/license-summary/"
    API = "https://pixabay.com/api/videos/"
    PER_PAGE = 50
    key_statuses = (400, 401, 403)

    def _reset(self, answer: publish.Response) -> float:
        # Pixabay's reset is the seconds until the window ends.
        return self._reset_from(answer, absolute=False)

    def search(self, words: str, upright: bool, least_length: float) -> list[Candidate]:
        query = {"key": _key(self.variable, self._environ), "q": words, "per_page": self.PER_PAGE}
        data = self._get(f"{self.API}?{urllib.parse.urlencode(query)}").json()
        found = []
        for item in data.get("hits", []) if isinstance(data, dict) else []:
            if not isinstance(item, dict):
                continue
            renditions: dict[str, Any] = item["videos"] if isinstance(item.get("videos"), dict) else {}
            files = tuple(
                File(_text(v.get("url")), int(_number(v.get("width"))), int(_number(v.get("height"))))
                for v in renditions.values()
                if isinstance(v, dict) and v.get("url")
            )
            previews = [_text(v.get("thumbnail")) for v in renditions.values() if isinstance(v, dict)]
            found.append(
                Candidate(
                    self.name,
                    str(item.get("id", "")),
                    _text(item.get("pageURL")),
                    _text(item.get("user")),
                    f"https://pixabay.com/users/{item.get('user')}-{item.get('user_id')}/"
                    if item.get("user_id")
                    else "",
                    _number(item.get("duration")),
                    files,
                    next((p for p in previews if p), ""),
                )
            )
        return found


SOURCES: dict[str, type[_Site]] = {"pexels": Pexels, "pixabay": Pixabay}


# ── The cache ────────────────────────────────────────────────────────────────


def _search_path(cache: Path, source: Source, words: str, upright: bool) -> Path:
    # The key is the search, never the credential: nothing of it reaches a file name.
    digest = hashlib.sha256(json.dumps([source.name, words.strip().lower(), upright]).encode()).hexdigest()[:24]
    return cache / "searches" / f"{digest}.json"


def _candidate_of(data: Mapping[str, Any]) -> Candidate:
    return Candidate(
        data["source"],
        data["id"],
        data["page"],
        data["maker"],
        data["maker_page"],
        data["duration"],
        tuple(File(**file) for file in data["files"]),
        data.get("preview", ""),
    )


def search(
    source: Source,
    words: str,
    rule: Rule,
    *,
    least_length: float = 0.0,
    cache: Path = CACHE,
    clock: Callable[[], float] = time.time,
) -> list[Candidate]:
    """The source's candidates for ``words``: from the cache when kept under 24 hours, else asked for."""
    upright = rule.frame.height >= rule.frame.width
    path = _search_path(cache, source, words, upright)
    now = clock()
    limits = _limits(cache)
    try:
        kept = json.loads(path.read_text("utf-8"))
        if now - float(kept["at"]) < SEARCH_TTL:
            return [_candidate_of(item) for item in kept["candidates"]]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if limits.get(source.name, 0) > now:
        until = limits[source.name]
        raise RateLimited(f"{source.name}'s limit is reached; it lifts at {_when(until)}.", until)
    try:
        found = source.search(words, upright, least_length)
    except RateLimited as error:
        _remember_limit(cache, source.name, error.until)
        raise
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"at": now, "candidates": [asdict(c) for c in found]}), "utf-8")
    return found


def _limits(cache: Path) -> dict[str, float]:
    try:
        data = json.loads((cache / "limits.json").read_text("utf-8"))
        return {str(k): float(v) for k, v in data.items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def _remember_limit(cache: Path, name: str, until: float) -> None:
    limits = _limits(cache)
    limits[name] = until
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "limits.json").write_text(json.dumps(limits), "utf-8")


def file_path(cache: Path, candidate: Candidate) -> Path:
    """Where a candidate's file is kept for good."""
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in candidate.key)
    return cache / "files" / f"{safe}.mp4"


# ── Choosing ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Judged:
    candidate: Candidate
    #: ``""`` when it passes the rule, otherwise why not.
    reason: str
    #: Whether the clip is used earlier in the video.
    used_before: bool = False


@dataclass(frozen=True)
class Choice:
    """One scene's candidates and the one taken."""

    scene: int
    words: str
    judged: tuple[Judged, ...]
    taken: Candidate


@dataclass(frozen=True)
class Plan:
    """Every scene's candidates and the clip each takes: ``footage.json``."""

    choices: tuple[Choice, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "scenes": [
                {
                    "scene": choice.scene,
                    "words": choice.words,
                    "taken": choice.taken.key,
                    "candidates": [
                        {
                            "id": j.candidate.key,
                            "page": j.candidate.page,
                            "maker": j.candidate.maker,
                            "duration": j.candidate.duration,
                            "passes": not j.reason and not j.used_before,
                            "why_not": j.reason or ("used in an earlier scene" if j.used_before else ""),
                            "taken": j.candidate.key == choice.taken.key,
                        }
                        for j in choice.judged
                    ],
                }
                for choice in self.choices
            ]
        }


def plan(
    scenes: Sequence[Stock],
    sources: Sequence[Source],
    *,
    rule: Rule = Rule(),  # noqa: B008 - frozen
    require_picks: bool = False,
    cache: Path = CACHE,
    clock: Callable[[], float] = time.time,
) -> Plan:
    """Search every scene and choose its clip; a scene that cannot be shown stops the run, named."""
    if not sources:
        raise Refused("No footage source is configured.")
    choices: list[Choice] = []
    used: set[str] = set()
    for number, scene in enumerate(scenes, start=1):
        label = f'scene {number} ("{scene.words}")'
        if require_picks and not scene.pick:
            raise Refused(f"{label} names no clip: this storyboard renders only from clips a person picked.")
        found: list[Candidate] = []
        for source in sources:
            found.extend(search(source, scene.words, rule, least_length=scene.length, cache=cache, clock=clock))
        judged = tuple(Judged(c, rule.verdict(c, scene.length), c.key in used) for c in found)
        if scene.pick:
            match = next((j for j in judged if j.candidate.key == scene.pick), None)
            if match is None:
                raise Refused(f"{label} names {scene.pick}, which its search did not find.")
            if match.reason:
                raise Refused(f"{label} names {scene.pick}, which cannot fill it: {match.reason}.")
            if match.used_before:
                raise Refused(f"{label} names {scene.pick}, which an earlier scene shows.")
            taken = match.candidate
        else:
            taken_j = next((j for j in judged if not j.reason and not j.used_before), None)
            if taken_j is None:
                raise Refused(
                    f"{label}: no clip fits: {len(found)} found, none upright or wide, long and large enough."
                )
            taken = taken_j.candidate
        used.add(taken.key)
        choices.append(Choice(number, scene.words, judged, taken))
    return Plan(tuple(choices))


def fetch_plan(
    chosen: Plan,
    sources: Sequence[Source],
    *,
    rule: Rule = Rule(),  # noqa: B008 - frozen
    cache: Path = CACHE,
) -> dict[int, Path]:
    """Each scene's clip as a file: the ones the plan takes and nothing more, kept for good."""
    by_name = {source.name: source for source in sources}
    paths: dict[int, Path] = {}
    for choice in chosen.choices:
        path = file_path(cache, choice.taken)
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            by_name[choice.taken.source].fetch(choice.taken, rule, path)
        paths[choice.scene] = path
    return paths


# ── What is written ──────────────────────────────────────────────────────────


def credits(chosen: Plan, sources: Sequence[Source]) -> list[dict[str, Any]]:
    """``credits.json``: every clip's source, page and maker, and the terms it was taken under."""
    terms = {source.name: source.terms for source in sources}
    return [
        {
            "scene": choice.scene,
            "source": choice.taken.source,
            "page": choice.taken.page,
            "maker": choice.taken.maker,
            "maker_page": choice.taken.maker_page,
            "terms": terms.get(choice.taken.source, ""),
        }
        for choice in chosen.choices
    ]


def contact_sheet(chosen: Plan, out: Path, transport: publish.Transport = publish.urllib_transport) -> Path:
    """A page with one still for each candidate, to read before anything is rendered.

    The stills are the sources' own previews, so no clip is fetched to look at.
    """
    frames = out / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    parts = [
        "<!doctype html><meta charset=utf-8><title>Footage</title>",
        "<style>img{width:160px;display:block}"
        "figure{display:inline-block;margin:6px;vertical-align:top;font:12px sans-serif}"
        ".taken{outline:3px solid #2a7}</style>",
    ]
    for choice in chosen.choices:
        parts.append(f"<h2>Scene {choice.scene}: {html.escape(choice.words)}</h2>")
        for j in choice.judged:
            name = "".join(c if c.isalnum() or c in "-_" else "_" for c in j.candidate.key) + ".jpg"
            if j.candidate.preview and not (frames / name).is_file():
                try:
                    answer = transport(publish.Request("GET", j.candidate.preview))
                except (publish.Unsent, publish.Uncertain):
                    answer = publish.Response(0, {})
                if answer.ok:
                    (frames / name).write_bytes(answer.body)
            note = j.reason or ("used in an earlier scene" if j.used_before else "passes")
            klass = ' class="taken"' if j.candidate.key == choice.taken.key else ""
            image = f'<img src="frames/{name}" alt="">' if (frames / name).is_file() else ""
            parts.append(f"<figure{klass}>{image}{html.escape(j.candidate.key)}<br>{html.escape(note)}</figure>")
    sheet = out / SHEET
    sheet.write_text("\n".join(parts), "utf-8")
    return sheet


def write(chosen: Plan, sources: Sequence[Source], out: Path) -> None:
    """``footage.json`` and ``credits.json`` into ``out``."""
    out.mkdir(parents=True, exist_ok=True)
    (out / FOOTAGE).write_text(json.dumps(chosen.to_json(), indent=2) + "\n", "utf-8")
    (out / CREDITS).write_text(json.dumps(credits(chosen, sources), indent=2) + "\n", "utf-8")
