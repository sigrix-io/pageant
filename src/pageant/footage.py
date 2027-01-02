"""Stock footage found by search words: chosen by a rule or picked by a person, kept, credited, refused when nothing fits.

A storyboard's scene may show ``Stock("typing on a laptop")`` (``storyboard.py``): search words, in English,
for that scene alone, which ``short.py`` asks for here as a :class:`Wanted`, once it knows how long the scene
lasts. A :class:`Source` is the one small interface a footage site implements: ``search`` (words, shape,
least length) to :class:`Candidate`\\ s, ``clip`` one by its id, and ``fetch`` a candidate to a file. Two
ship, over ``urllib``: :class:`Pexels` and :class:`Pixabay`, whose keys are read from ``PEXELS_API_KEY`` and
``PIXABAY_API_KEY``; :func:`configured` is those whose key is set.

The rule that chooses (:class:`Rule`): one of the clip's files covers the frame, so it is upright or wide
enough, and at least 1,080 pixels wide; it lasts at least as long as its scene; and no clip is shown twice in
one video. :func:`survey` searches every scene and answers a :class:`Plan` that lists each candidate with the
one taken (``footage.json``, and :func:`contact_sheet`), so a person can name another by its id
(``pick="pexels:123"``). :func:`plan` is what a render takes: a clip a person named is that clip, whatever a
search finds that day, and for a scene with none named the first candidate that passes is taken, or, with
``require_picks=True``, the run stops. A scene nothing fits stops the run too, naming the scene and its words;
nothing is filled in with whatever a search returned.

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
import http.client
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
#: How many times a clip's file may have moved, one address pointing to the next.
MOVES = 3
FOOTAGE = "footage.json"
CREDITS = "credits.json"
SHEET = "contact-sheet.html"


class Refused(Exception):
    """A scene or a source that cannot go on, with a sentence for each reason why."""

    def __init__(self, *reasons: str) -> None:
        self.reasons = reasons
        super().__init__("\n".join(reasons))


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
class Wanted:
    """What one scene asks for: a clip found by ``words``, which are English and for this scene alone."""

    words: str
    #: The least the clip may last, in seconds: its scene's length, and where in the clip the scene starts.
    length: float = 0.0
    #: A person's choice, ``"pexels:123"``: the clip taken whatever a search finds.
    pick: str | None = None
    #: The scene's number in its storyboard, from 1. Its place among those wanted, unless it says.
    scene: int = 0


@dataclass(frozen=True)
class Rule:
    """What a clip must be to be chosen."""

    frame: Frame = field(default_factory=Frame)
    min_width: int = MIN_WIDTH

    def file_fits(self, width: int, height: int) -> bool:
        """Whether a file of this size covers the frame: upright, or wide enough, and never scaled up."""
        return width >= max(self.min_width, self.frame.width) and height >= self.frame.height

    def verdict(self, candidate: Candidate, length: float) -> str:
        """``""`` when the candidate passes, otherwise why not."""
        if candidate.duration < length:
            return f"lasts {candidate.duration:g} s, and its scene needs {length:.2f} s"
        if not any(self.file_fits(file.width, file.height) for file in candidate.files):
            return f"no file of it covers the frame, {self.frame.width}x{self.frame.height}"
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

    def clip(self, id: str) -> Candidate | None: ...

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

    def _key_refused(self, answer: publish.Response) -> bool:
        return answer.status in (401, 403)

    def _get(self, url: str, headers: Mapping[str, str] | None = None, *, keyed: bool = True) -> publish.Response:
        """One request, its answer read for refusals and limits; no message holds ``url``.

        ``keyed`` is whether the request carried the key, which a file's does not.
        """
        try:
            answer = self._transport(publish.Request("GET", url, headers or {}))
        except (publish.Unsent, publish.Uncertain) as error:
            raise Refused(f"{self.name}: {error}") from None
        except http.client.HTTPException as error:
            raise Refused(f"{self.name}'s answer was cut off: {type(error).__name__}.") from None
        if keyed and self._key_refused(answer):
            raise Refused(f"{self.name} refused the key in {self.variable}: check that it is current.")
        if answer.status == 429 or answer.headers.get("x-ratelimit-remaining") == "0" and not answer.ok:
            until = self._reset(answer)
            raise RateLimited(f"{self.name}'s limit is reached; it lifts at {_when(until)}.", until)
        return answer

    def _asked(self, url: str, headers: Mapping[str, str] | None = None) -> dict[str, Any]:
        """The JSON object the API answers, or ``Refused``."""
        answer = self._get(url, headers)
        data = answer.json() if answer.ok else None
        if not isinstance(data, dict):
            raise Refused(f"{self.name} answered {answer.status}{', and no JSON' if answer.ok else ''}.")
        return data

    def fetch(self, candidate: Candidate, rule: Rule, path: Path) -> None:
        url = candidate.best_file(rule).url
        answer = self._get(url, keyed=False)
        for _ in range(MOVES):
            if answer.status not in (301, 302, 303, 307, 308) or not answer.headers.get("location"):
                break
            # The transport follows none, as an API's request carries a key. This one carries nothing.
            url = urllib.parse.urljoin(url, answer.headers["location"])
            answer = self._get(url, keyed=False)
        if not answer.ok or not answer.body:
            raise Refused(f"{self.name} answered {answer.status} for the file of {candidate.key}.")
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
    CLIP = "https://api.pexels.com/videos/videos/"
    PER_PAGE = 20

    def _reset(self, answer: publish.Response) -> float:
        # Pexels' reset is a UNIX timestamp.
        return self._reset_from(answer, absolute=True)

    def search(self, words: str, upright: bool, least_length: float) -> list[Candidate]:
        query = {"query": words, "per_page": self.PER_PAGE}
        if upright:
            query["orientation"] = "portrait"
        data = self._asked(f"{self.API}?{urllib.parse.urlencode(query)}", self._headers())
        found = data.get("videos")
        return [self._read(item) for item in (found if isinstance(found, list) else []) if isinstance(item, dict)]

    def clip(self, id: str) -> Candidate | None:
        answer = self._get(self.CLIP + urllib.parse.quote(id, safe=""), self._headers())
        if answer.status == 404:
            return None
        data = answer.json() if answer.ok else None
        if not isinstance(data, dict):
            raise Refused(f"{self.name} answered {answer.status}.")
        return self._read(data) if str(data.get("id", "")) == id else None

    def _headers(self) -> dict[str, str]:
        return {"Authorization": _key(self.variable, self._environ)}

    def _read(self, item: Mapping[str, Any]) -> Candidate:
        user: dict[str, Any] = item["user"] if isinstance(item.get("user"), dict) else {}
        held = item.get("video_files")
        files = tuple(
            File(_text(f.get("link")), int(_number(f.get("width"))), int(_number(f.get("height"))))
            for f in (held if isinstance(held, list) else [])
            if isinstance(f, dict) and f.get("file_type") == "video/mp4" and f.get("link")
        )
        return Candidate(
            self.name,
            str(item.get("id", "")),
            _text(item.get("url")),
            _text(user.get("name")),
            _text(user.get("url")),
            _number(item.get("duration")),
            files,
            _text(item.get("image")),
        )


class Pixabay(_Site):
    """Pixabay's video search. Its key is in ``PIXABAY_API_KEY``, which Pixabay takes in the address."""

    name = "pixabay"
    variable = "PIXABAY_API_KEY"
    terms = "https://pixabay.com/service/license-summary/"
    API = "https://pixabay.com/api/videos/"
    PER_PAGE = 50

    def _key_refused(self, answer: publish.Response) -> bool:
        # Pixabay answers 400 for a key it does not know, and for any other parameter out of its range.
        return super()._key_refused(answer) or (answer.status == 400 and b"key" in answer.body.lower())

    def _reset(self, answer: publish.Response) -> float:
        # Pixabay's reset is the seconds until the window ends.
        return self._reset_from(answer, absolute=False)

    def search(self, words: str, upright: bool, least_length: float) -> list[Candidate]:
        return self._hits({"q": words, "per_page": self.PER_PAGE})

    def clip(self, id: str) -> Candidate | None:
        return next((found for found in self._hits({"id": id}) if found.id == id), None)

    def _hits(self, query: Mapping[str, object]) -> list[Candidate]:
        asked = {"key": _key(self.variable, self._environ), **query}
        found = self._asked(f"{self.API}?{urllib.parse.urlencode(asked)}").get("hits")
        return [self._read(item) for item in (found if isinstance(found, list) else []) if isinstance(item, dict)]

    def _read(self, item: Mapping[str, Any]) -> Candidate:
        held: dict[str, Any] = item["videos"] if isinstance(item.get("videos"), dict) else {}
        renditions = [v for v in held.values() if isinstance(v, dict)]
        user, number = _text(item.get("user")), item.get("user_id")
        return Candidate(
            self.name,
            str(item.get("id", "")),
            _text(item.get("pageURL")),
            user,
            f"https://pixabay.com/users/{urllib.parse.quote(user)}-{number}/" if user and number else "",
            _number(item.get("duration")),
            tuple(
                File(_text(v.get("url")), int(_number(v.get("width"))), int(_number(v.get("height"))))
                for v in renditions
                if v.get("url")
            ),
            next((_text(v.get("thumbnail")) for v in renditions if v.get("thumbnail")), ""),
        )


SOURCES: dict[str, type[Pexels] | type[Pixabay]] = {"pexels": Pexels, "pixabay": Pixabay}


def configured(
    transport: publish.Transport = publish.urllib_transport, environ: Mapping[str, str] | None = None
) -> list[Source]:
    """The sources whose key is set, in the order a scene's candidates are taken from them."""
    held = os.environ if environ is None else environ
    return [site(transport, held) for site in SOURCES.values() if held.get(site.variable, "").strip()]


def _variables() -> str:
    return " or ".join(site.variable for site in SOURCES.values())


# ── The cache ────────────────────────────────────────────────────────────────


def _search_path(cache: Path, source: Source, words: str, upright: bool | None) -> Path:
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
    at, found = _kept(path)
    if clock() - at < SEARCH_TTL:
        return found
    return _asked(source, lambda: source.search(words, upright, least_length), path, cache, clock)


def named(
    key: str,
    sources: Sequence[Source],
    rule: Rule,
    *,
    cache: Path = CACHE,
    clock: Callable[[], float] = time.time,
) -> Candidate:
    """The clip a person named, ``"pexels:123"``: as a search or an earlier look found it, else asked for by its id.

    One whose file is kept is asked for no more, and takes no key. One that is not is asked for again after
    24 hours, since its file's address may have changed.
    """
    seen = [(at, c) for path in (cache / "searches").glob("*.json") for at, cs in [_kept(path)] for c in cs]
    at, known = max((pair for pair in seen if pair[1].key == key), key=lambda pair: pair[0], default=(0.0, None))
    if known is not None and (clock() - at < SEARCH_TTL or _has_file(cache, known, rule)):
        return known
    name, _, id = key.partition(":")
    source = next((source for source in sources if source.name == name), None)
    if source is None:
        raise Refused(_no_source(name))
    path = _search_path(cache, source, f"clip {id}", None)
    found = _asked(source, lambda: [c for c in [source.clip(id)] if c is not None], path, cache, clock)
    if not found:
        raise Refused(f"{name} has no clip {id}.")
    return found[0]


def _no_source(name: str) -> str:
    site = SOURCES.get(name)
    return f"{site.variable} is not set: it holds the key {name} needs." if site else f"{name} is no footage source."


def _kept(path: Path) -> tuple[float, list[Candidate]]:
    """When a search was kept and what it found; never, and nothing, where it was not or cannot be read."""
    try:
        kept = json.loads(path.read_text("utf-8"))
        return float(kept["at"]), [_candidate_of(item) for item in kept["candidates"]]
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0, []


def _asked(
    source: Source, ask: Callable[[], list[Candidate]], path: Path, cache: Path, clock: Callable[[], float]
) -> list[Candidate]:
    """What ``ask`` finds, kept at ``path``; nothing is asked of a source whose limit has not lifted."""
    now, until = clock(), _limits(cache).get(source.name, 0)
    if until > now:
        raise RateLimited(f"{source.name}'s limit is reached; it lifts at {_when(until)}.", until)
    try:
        found = ask()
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


def _safe(key: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in key)


def file_path(cache: Path, candidate: Candidate, rule: Rule) -> Path:
    """Where the file of a candidate that fits ``rule`` is kept for good: one for each size of it."""
    file = candidate.best_file(rule)
    return cache / "files" / f"{_safe(candidate.key)}-{file.width}x{file.height}.mp4"


def _has_file(cache: Path, candidate: Candidate, rule: Rule) -> bool:
    fits = any(rule.file_fits(file.width, file.height) for file in candidate.files)
    return fits and file_path(cache, candidate, rule).is_file()


# ── Choosing ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Judged:
    candidate: Candidate
    #: ``""`` when it passes the rule, otherwise why not.
    reason: str
    #: Whether another scene shows the clip.
    used: bool = False

    @property
    def why_not(self) -> str:
        return self.reason or ("another scene shows it" if self.used else "")


@dataclass(frozen=True)
class Choice:
    """One scene's candidates and the one taken."""

    scene: int
    words: str
    judged: tuple[Judged, ...]
    #: None where nothing fits, or where a person has still to name one.
    taken: Candidate | None
    #: Why the scene cannot be shown, or ``""``.
    problem: str = ""


@dataclass(frozen=True)
class Plan:
    """Every scene's candidates and the clip each takes: ``footage.json``."""

    choices: tuple[Choice, ...]

    @property
    def problems(self) -> tuple[str, ...]:
        return tuple(choice.problem for choice in self.choices if choice.problem)

    @property
    def taken(self) -> list[tuple[int, Candidate]]:
        """Each scene that has a clip, by its number, and the clip."""
        return [(choice.scene, choice.taken) for choice in self.choices if choice.taken is not None]

    def to_json(self) -> dict[str, Any]:
        return {
            "scenes": [
                {
                    "scene": choice.scene,
                    "words": choice.words,
                    "taken": choice.taken.key if choice.taken else None,
                    "candidates": [
                        {
                            "id": j.candidate.key,
                            "page": j.candidate.page,
                            "maker": j.candidate.maker,
                            "duration": j.candidate.duration,
                            "passes": not j.why_not,
                            "why_not": j.why_not,
                            "taken": j.candidate == choice.taken,
                        }
                        for j in choice.judged
                    ],
                }
                for choice in self.choices
            ]
        }


def survey(
    scenes: Sequence[Wanted],
    sources: Sequence[Source],
    *,
    rule: Rule = Rule(),  # noqa: B008 - frozen
    require_picks: bool = False,
    cache: Path = CACHE,
    clock: Callable[[], float] = time.time,
) -> Plan:
    """Every scene searched and every candidate judged, for a person to read: a scene that cannot be shown is
    in the plan's ``problems`` and stops nothing. With ``require_picks``, no clip is taken that none named."""
    return _plan(scenes, sources, rule, require_picks, cache, clock, search_picked=True)


def plan(
    scenes: Sequence[Wanted],
    sources: Sequence[Source],
    *,
    rule: Rule = Rule(),  # noqa: B008 - frozen
    require_picks: bool = False,
    cache: Path = CACHE,
    clock: Callable[[], float] = time.time,
) -> Plan:
    """Each scene's clip: the one a person named, which nothing is searched for, or the first that passes.
    Every scene that cannot be shown is named as the run stops."""
    if require_picks:
        unpicked(scenes)
    chosen = _plan(scenes, sources, rule, require_picks, cache, clock, search_picked=False)
    if chosen.problems:
        raise Refused(*chosen.problems)
    return chosen


def unpicked(scenes: Sequence[Wanted]) -> None:
    """Refuse, naming each, the scenes a person has named no clip for."""
    found = [
        f"{_label(scene, number)} names no clip: this storyboard renders only from clips a person picked."
        for number, scene in enumerate(scenes, start=1)
        if not scene.pick
    ]
    if found:
        raise Refused(*found)


def askable(scenes: Sequence[Wanted], sources: Sequence[Source], *, searching: bool = False) -> None:
    """Refuse scenes to search for with no source to search: one a person named a clip for is not, unless ``searching``."""
    if not sources and any(searching or not scene.pick for scene in scenes):
        raise Refused(f"No footage source has its key: set {_variables()}.")


def _label(scene: Wanted, number: int) -> str:
    return f'Scene {scene.scene or number} ("{scene.words}")'


def _plan(
    scenes: Sequence[Wanted],
    sources: Sequence[Source],
    rule: Rule,
    require_picks: bool,
    cache: Path,
    clock: Callable[[], float],
    *,
    search_picked: bool,
) -> Plan:
    askable(scenes, sources, searching=search_picked)
    choices: list[Choice] = []
    picks = {scene.pick for scene in scenes if scene.pick}
    used: set[str] = set()
    for number, scene in enumerate(scenes, start=1):
        label = _label(scene, number)
        found: list[Candidate] = []
        if search_picked or not scene.pick:
            for source in sources:
                found += search(source, scene.words, rule, least_length=scene.length, cache=cache, clock=clock)
        taken, problem = None, ""
        if scene.pick:
            try:
                taken = next((c for c in found if c.key == scene.pick), None) or named(
                    scene.pick, sources, rule, cache=cache, clock=clock
                )
            except RateLimited:
                raise
            except Refused as error:
                problem = f"{label} names {scene.pick}: {error}"
            if taken is not None and taken not in found:
                found.insert(0, taken)
        # A clip another scene names is that scene's, wherever in the video it is.
        others = used | (picks - {scene.pick})
        judged = tuple(Judged(c, rule.verdict(c, scene.length), c.key in others) for c in found)
        if taken is not None:
            why_not = next(j.why_not for j in judged if j.candidate == taken)
            if why_not:
                problem = f"{label} names {scene.pick}, which cannot be shown: {why_not}."
                taken = None
        elif not scene.pick:
            first = next((j.candidate for j in judged if not j.why_not), None)
            if first is None:
                problem = f"{label}: no clip fits, of {len(found)} found: one has to cover the frame, last {scene.length:.2f} s and be in no other scene."
            elif not require_picks:
                taken = first
        if taken is not None:
            used.add(taken.key)
        choices.append(Choice(scene.scene or number, scene.words, judged, taken, problem))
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
    for scene, taken in chosen.taken:
        path = file_path(cache, taken, rule)
        if not path.is_file():
            if taken.source not in by_name:
                raise Refused(_no_source(taken.source))
            path.parent.mkdir(parents=True, exist_ok=True)
            by_name[taken.source].fetch(taken, rule, path)
        paths[scene] = path
    return paths


# ── What is written ──────────────────────────────────────────────────────────


def credits(chosen: Plan, sources: Sequence[Source] = ()) -> list[dict[str, Any]]:
    """``credits.json``: every clip's source, page and maker, and the terms it was taken under."""
    terms = {name: site.terms for name, site in SOURCES.items()} | {source.name: source.terms for source in sources}
    return [
        {
            "scene": scene,
            "id": taken.key,
            "source": taken.source,
            "page": taken.page,
            "maker": taken.maker,
            "maker_page": taken.maker_page,
            "terms": terms.get(taken.source, ""),
        }
        for scene, taken in chosen.taken
    ]


_STYLE = """body{font:14px/1.4 system-ui,sans-serif;margin:24px}h2{margin:32px 0 4px}
div{display:flex;flex-wrap:wrap;gap:12px}figure{margin:0;padding:8px;width:170px;border:1px solid #ccc}
img{width:170px;height:240px;object-fit:contain;background:#eee}figcaption{overflow-wrap:anywhere}
code{user-select:all}.taken{outline:4px solid #2a7}.fails{opacity:.45}.problem{color:#b00}"""


def contact_sheet(chosen: Plan, out: Path, transport: publish.Transport = publish.urllib_transport) -> Path:
    """A page with one still for each candidate, to read before anything is rendered.

    The stills are the sources' own previews, so no clip is fetched to look at; each is kept beside the page.
    """
    frames = out / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    parts = [
        f'<!doctype html><html lang="en"><meta charset="utf-8"><title>Footage</title><style>{_STYLE}</style>',
        "<p>One still for each clip found. Name the one a scene shows by its id: "
        "<code>Stock(&quot;…&quot;, pick=&quot;pexels:123&quot;)</code>. The one outlined is taken now, and a faded "
        "one cannot be. A still is one frame: watch the whole clip on its page before you pick it.</p>",
    ]
    for choice in chosen.choices:
        parts.append(f"<h2>Scene {choice.scene}: {html.escape(choice.words)}</h2>")
        if choice.problem:
            parts.append(f'<p class="problem">{html.escape(choice.problem)}</p>')
        parts.append("<div>")
        parts += [
            _figure(j, j.candidate == choice.taken, _still(j.candidate, frames, transport)) for j in choice.judged
        ]
        parts.append("</div>")
    sheet = out / SHEET
    sheet.write_text("\n".join(parts) + "\n", "utf-8")
    return sheet


def _still(candidate: Candidate, frames: Path, transport: publish.Transport) -> str:
    """The candidate's still from the page's folder, fetched once, or ``""`` where its source gives none."""
    file = frames / f"{_safe(candidate.key)}.jpg"
    if candidate.preview and not file.is_file():
        try:
            answer = transport(publish.Request("GET", candidate.preview))
        except (publish.Unsent, publish.Uncertain, http.client.HTTPException):
            return ""
        if answer.ok and answer.body:
            file.write_bytes(answer.body)
    return f"{frames.name}/{file.name}" if file.is_file() else ""


def _figure(judged: Judged, taken: bool, still: str) -> str:
    clip = judged.candidate
    size = max(((file.width, file.height) for file in clip.files), default=(0, 0))
    kind = "taken" if taken else "fails" if judged.why_not else ""
    image = f'<img src="{html.escape(still)}" alt="">' if still else "<p>No still.</p>"
    page = html.escape(clip.page)
    return (
        f'<figure class="{kind}">{image}<figcaption><code>{html.escape(clip.key)}</code><br>'
        f"{clip.duration:g} s, {size[0]}x{size[1]}<br>"
        + (f'<a href="{page}">{html.escape(clip.maker) or "Its page"}</a>' if clip.page.startswith("https://") else "")
        + (f"<br>{html.escape(judged.why_not)}" if judged.why_not else "")
        + "</figcaption></figure>"
    )


def write_plan(chosen: Plan, out: Path) -> None:
    """``footage.json`` into ``out``."""
    out.mkdir(parents=True, exist_ok=True)
    (out / FOOTAGE).write_text(json.dumps(chosen.to_json(), indent=2, ensure_ascii=False) + "\n", "utf-8")


def write(chosen: Plan, sources: Sequence[Source], out: Path) -> None:
    """``footage.json`` and ``credits.json`` into ``out``."""
    write_plan(chosen, out)
    said = json.dumps(credits(chosen, sources), indent=2, ensure_ascii=False)
    (out / CREDITS).write_text(said + "\n", "utf-8")
