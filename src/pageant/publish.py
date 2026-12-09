"""Uploading recorded lessons to YouTube: sign in once, then each lesson once.

    pageant auth youtube
    pageant publish youtube lessons/pages.py --playlist "Product basics"
    pageant resolve youtube <slug> --video <id>     # or --not-uploaded

``pageant auth youtube`` signs in once, in a browser, as the account that owns the channel (OAuth for
an installed app: a server on the loopback address takes the browser back), and prints the three
settings to keep, which every later command reads from the environment: the OAuth client's id and
secret (:data:`CLIENT_ID`, :data:`CLIENT_SECRET`) and the refresh token (:data:`REFRESH_TOKEN`).

``pageant publish youtube`` uploads each recorded lesson of a pages file's path, in its order, then
its Shorts: ``video.mp4`` as a resumable upload, with the title, description and tags ``youtube.txt``
holds (``pageant youtube-text`` writes it); the thumbnail (``thumbnail.jpg`` of the YouTube cut, else
``cover.jpg``); ``captions.vtt`` as English subtitles; and, for a lesson of the path, the playlist the
command names, made if it is missing, at the lesson's place in the path. A lesson's own folder may be
named instead of a pages file, to upload that one lesson.

**Once each.** A ledger kept beside the lessons (:data:`LEDGER`, one JSON line per change, keyed by a
lesson's slug) says what became of each. A lesson is claimed (*sending*) before YouTube is asked, so
a run that dies mid-upload leaves the claim behind. A lesson already uploaded is skipped, and one whose
upload's fate is unknown (the bytes were sent and no answer came) is never uploaded again on its own:
the run stops there, and ``pageant resolve`` records what a person found in YouTube Studio, the video's
id or that there is none. A video uploaded whose thumbnail, subtitles or playlist did not follow is
*uploaded*, and the next run does only what is left.

**Retried, or not.** A request YouTube refused before an upload began, or answered with a server
error, is tried again, as is a request that never left; a request that may have reached YouTube is
not, except to ask the upload session how much it holds, which is what resuming means. A refusal for
quota stops the run before the next lesson, says so, and is not tried again that day: YouTube's quota
is per day, and asking again spends nothing but the day's next refusal.

**Private.** A project YouTube has not audited may upload only private videos, so every video is
uploaded private and the command says so after each; it never makes one public.

:func:`publish` is the same upload as a library call, with the ledger and the transport supplied by
the caller: an application that keeps its own record implements :class:`Ledger` over it.

Standard library only: ``urllib``, no Google client library.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Literal, Protocol

from pageant import bundle, youtube

#: The settings ``pageant auth youtube`` prints, which every later command reads from the environment.
CLIENT_ID = "PAGEANT_YOUTUBE_CLIENT_ID"
CLIENT_SECRET = "PAGEANT_YOUTUBE_CLIENT_SECRET"  # noqa: S105 - the name of a setting, not a secret
REFRESH_TOKEN = "PAGEANT_YOUTUBE_REFRESH_TOKEN"  # noqa: S105 - the name of a setting, not a secret

AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"  # noqa: S105 - an address
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_API = "https://www.googleapis.com/upload/youtube/v3"
#: Uploading, setting a thumbnail, adding subtitles and keeping a playlist all fall under this one.
SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"

#: The ledger's file, in the folder the lessons were recorded into.
LEDGER = "youtube-ledger.jsonl"
#: Each upload is sent in parts of this size; YouTube takes a multiple of 256 KiB.
CHUNK = 32 * 256 * 1024
#: How many times a request YouTube refused before anything was stored, or answered with a server
#: error, is sent, and how long to wait before each try after the first.
ATTEMPTS = 4
BACKOFF = (2.0, 8.0, 30.0)
#: YouTube's Education category, which every lesson is in.
CATEGORY = "27"
#: Why YouTube refuses when a day's quota is spent.
QUOTA_REASONS = frozenset({"quotaExceeded", "uploadLimitExceeded", "dailyLimitExceeded"})
#: What the command says after each upload.
PRIVATE_NOTE = (
    "It is private: a project YouTube has not audited may upload only private videos, and Pageant never "
    "makes one public. Make it public in YouTube Studio once you mean to."
)
#: How long a request may wait for YouTube, in seconds; an upload's part is bigger, so it waits longer.
TIMEOUT = 60.0
UPLOAD_TIMEOUT = 600.0


# ── HTTP ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Request:
    method: str
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""
    timeout: float = TIMEOUT


@dataclass(frozen=True)
class Response:
    status: int
    #: Header names in lower case.
    headers: Mapping[str, str]
    body: bytes = b""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self) -> Any:
        """The body as JSON, or ``None`` when it is empty or not JSON."""
        try:
            return json.loads(self.body) if self.body.strip() else None
        except ValueError:
            return None


#: What sends a request: urllib's, or a recording of YouTube's answers in a test.
Transport = Callable[[Request], Response]


class Unsent(Exception):
    """The request never fully left, so YouTube has nothing of it."""


class Uncertain(Exception):
    """The request left, and no answer came back: YouTube may have done what it asked."""


class Refused(Exception):
    """YouTube, or the sign-in, refused a request, and trying it again will not change that."""


class QuotaSpent(Refused):
    """YouTube refused for the day's quota: nothing more is asked of it today."""


class FateUnknown(Exception):
    """An upload's bytes were sent and no answer says whether YouTube kept the video."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirects())


def _where(url: str) -> str:
    """The scheme and host of ``url``, which is all a message says about it: a path can carry a token."""
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.hostname}"


def urllib_transport(request: Request) -> Response:
    """Send ``request`` with urllib, over https only, following no redirect."""
    if urllib.parse.urlsplit(request.url).scheme != "https":
        raise Unsent(f"refusing {_where(request.url)}: Pageant sends only to https addresses")
    outgoing = urllib.request.Request(  # noqa: S310 - https only, checked above
        request.url, data=request.body or None, headers=dict(request.headers), method=request.method
    )
    try:
        with _OPENER.open(outgoing, timeout=request.timeout) as answer:
            return Response(answer.status, _lower(answer.headers), answer.read())
    except urllib.error.HTTPError as answer:
        with answer:
            return Response(answer.code, _lower(answer.headers), answer.read())
    except urllib.error.URLError as error:
        # urllib raises URLError only while it connects and writes the request; a failure after that,
        # waiting for the answer, comes through as itself.
        raise Unsent(f"could not reach {_where(request.url)}: {error.reason}") from None
    except (TimeoutError, OSError) as error:
        raise Uncertain(f"{_where(request.url)} gave no answer: {type(error).__name__}") from None


def _lower(headers: Any) -> dict[str, str]:
    return {str(name).lower(): str(value) for name, value in (headers.items() if headers else ())}


def _reason(answer: Response) -> tuple[str, str]:
    """YouTube's reason for a refusal, and its message, from the error it answered with."""
    data = answer.json()
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        found = error.get("errors")
        reason = found[0].get("reason", "") if isinstance(found, list) and found and isinstance(found[0], dict) else ""
        return str(reason), str(error.get("message") or "")[:300]
    if isinstance(data, dict):
        return str(data.get("error") or ""), str(data.get("error_description") or "")[:300]
    return "", " ".join(answer.body.decode("utf-8", "replace").split())[:300]


def _refusal(answer: Response, what: str) -> Refused:
    reason, message = _reason(answer)
    said = f"{answer.status}{', ' + reason if reason else ''}{': ' + message if message else ''}"
    if reason in QUOTA_REASONS:
        return QuotaSpent(
            f"YouTube refused {what} for its daily quota ({said}). Nothing more is asked of it today: "
            "run the command again tomorrow, when the quota is renewed."
        )
    return Refused(f"YouTube refused {what} ({said})")


def _retryable(answer: Response) -> bool:
    return answer.status >= 500 or answer.status == 429


class _Client:
    """A transport, a way to wait, and a token: what every request to YouTube needs."""

    def __init__(self, transport: Transport, token: str, sleep: Callable[[float], object]) -> None:
        self.transport = transport
        self.token = token
        self.sleep = sleep

    def headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Accept": "application/json", **(extra or {})}

    def before(self, request: Request, what: str) -> Response:
        """Send a request that stores nothing unless it succeeds: a server error, a request that never
        left or one with no answer is tried again, up to ``ATTEMPTS`` times."""
        last = ""
        for attempt in range(ATTEMPTS):
            if attempt:
                self.sleep(BACKOFF[min(attempt - 1, len(BACKOFF) - 1)])
            try:
                answer = self.transport(request)
            except (Unsent, Uncertain) as error:
                last = str(error)
                continue
            if answer.ok:
                return answer
            if not _retryable(answer):
                raise _refusal(answer, what)
            last = f"{answer.status}"
        raise Refused(f"YouTube did not take {what} after {ATTEMPTS} tries (last: {last})")

    def json(self, method: str, url: str, payload: object, what: str) -> Any:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = self.headers({"Content-Type": "application/json; charset=UTF-8"})
        return self.before(Request(method, url, headers, body), what).json() or {}


# ── Signing in ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Credentials:
    """The OAuth client and the refresh token ``pageant auth youtube`` printed."""

    client_id: str
    client_secret: str
    refresh_token: str

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Credentials:
        missing = [name for name in (CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN) if not env.get(name, "").strip()]
        if missing:
            raise Refused("Set " + ", ".join(missing) + ": `pageant auth youtube` prints them")
        return cls(env[CLIENT_ID].strip(), env[CLIENT_SECRET].strip(), env[REFRESH_TOKEN].strip())


def access_token(credentials: Credentials, transport: Transport) -> str:
    """A token for the next hour, from the refresh token."""
    body = urllib.parse.urlencode(
        {
            "grant_type": "refresh_token",
            "refresh_token": credentials.refresh_token,
            "client_id": credentials.client_id,
            "client_secret": credentials.client_secret,
        }
    ).encode("ascii")
    try:
        answer = transport(Request("POST", TOKEN, {"Content-Type": "application/x-www-form-urlencoded"}, body))
    except (Unsent, Uncertain) as error:
        raise Refused(f"Could not sign in to YouTube: {error}") from None
    token = (answer.json() or {}).get("access_token") if answer.ok else ""
    if not token:
        _reason_, message = _reason(answer)
        raise Refused(
            f"Google refused the sign-in ({answer.status}{': ' + message if message else ''}). "
            "Run `pageant auth youtube` again and keep the settings it prints."
        )
    return str(token)


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    return verifier, challenge


def sign_in(
    client_id: str,
    client_secret: str,
    *,
    transport: Transport = urllib_transport,
    port: int = 0,
    open_browser: Callable[[str], object],
    say: Callable[[str], object],
    wait: float = 300.0,
) -> Credentials:
    """Send the browser to Google's sign-in, wait for it to come back once, and answer the credentials.

    A server on the loopback address does both ends. The browser, and the person if none opens, are
    given its start page, ``http://localhost:PORT/``, which sends the browser on to Google, so Google's
    address, holding the sign-in's state, is never printed. ``access_type=offline`` and ``prompt=consent``
    are what make Google hand over a refresh token, and PKCE ties the code to this run.
    """
    state = secrets.token_urlsafe(24)
    verifier, challenge = _pkce()
    received: dict[str, str] = {}
    google = ""

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parts = urllib.parse.urlsplit(self.path)
            if parts.path == "/":
                self.send_response(302)
                self.send_header("Location", google)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if parts.path != "/callback":
                self.send_error(404)
                return
            received.update(urllib.parse.parse_qsl(parts.query))
            page = b"<!doctype html><title>Pageant</title><p>Done. You can close this tab and go back to the terminal."
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args: Any) -> None:
            """Say nothing: the request line holds the sign-in's code."""

    with HTTPServer(("127.0.0.1", port), Callback) as server:
        start = f"http://localhost:{server.server_port}/"
        redirect = f"{start}callback"
        query = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect,
            "scope": SCOPE,
            "state": state,
            "access_type": "offline",
            "prompt": "consent",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        google = f"{AUTHORIZE}?{urllib.parse.urlencode(query)}"
        say(f"Sign in to YouTube in the browser, as the account that owns the channel. If none opens, visit {start}")
        open_browser(start)
        server.timeout = 0.5
        deadline = time.monotonic() + wait
        while not received and time.monotonic() < deadline:
            server.handle_request()
    if not received:
        raise Refused(f"No sign-in came back within {wait:.0f} seconds")
    if not secrets.compare_digest(received.get("state", ""), state):
        raise Refused("The sign-in came back for another request, so it was ignored")
    if "error" in received:
        raise Refused(f"Google did not sign you in: {received.get('error_description') or received['error']}")
    body = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": received.get("code", ""),
            "redirect_uri": redirect,
            "client_id": client_id,
            "client_secret": client_secret,
            "code_verifier": verifier,
        }
    ).encode("ascii")
    answer = transport(Request("POST", TOKEN, {"Content-Type": "application/x-www-form-urlencoded"}, body))
    refresh = str((answer.json() or {}).get("refresh_token") or "") if answer.ok else ""
    if not refresh:
        raise Refused(f"Google's answer to the sign-in held no refresh token ({answer.status})")
    return Credentials(client_id, client_secret, refresh)


def settings(credentials: Credentials) -> str:
    """The lines to keep, one setting each, as ``pageant auth youtube`` prints them."""
    return (
        f"{CLIENT_ID}={credentials.client_id}\n"
        f"{CLIENT_SECRET}={credentials.client_secret}\n"
        f"{REFRESH_TOKEN}={credentials.refresh_token}\n"
    )


# ── The ledger ───────────────────────────────────────────────────────────────

State = Literal["sending", "uploaded", "posted", "failed"]
#: The states that hold a lesson: it is not uploaded again while one of them stands.
HOLDING = frozenset({"sending", "uploaded", "posted"})


@dataclass(frozen=True)
class Entry:
    """What became of one lesson's upload. ``error`` never carries a credential or an address's path."""

    slug: str
    state: State
    at: str
    video_id: str = ""
    thumbnail: bool = False
    captions: bool = False
    playlist: bool = False
    error: str = ""

    @property
    def url(self) -> str:
        return f"https://youtu.be/{self.video_id}" if self.video_id else ""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Ledger(Protocol):
    """Where the uploads are recorded. An application with a store of its own implements it over that."""

    def claim(self, entry: Entry) -> Entry | None:
        """Keep the *sending* ``entry`` unless the lesson is held already, atomically: of two callers
        claiming one lesson, one gets ``None`` and uploads, and the other gets the entry that holds it."""
        ...

    def record(self, entry: Entry) -> None:
        """Keep ``entry`` before returning."""
        ...

    def state(self, slug: str) -> Entry | None:
        """The latest entry for that lesson."""
        ...


class LedgerBusy(Exception):
    """Another process holds the ledger, or a crash left its lock behind."""


class JsonLinesLedger:
    """A ledger in one append-only JSON-lines file, every write holding a lock file created exclusively."""

    def __init__(self, path: Path, *, lock_timeout: float = 10.0) -> None:
        self.path = path
        self.lock_timeout = lock_timeout
        self._lock = path.with_name(path.name + ".lock")

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.lock_timeout
        while True:
            try:
                handle = os.open(self._lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise LedgerBusy(
                        f"{self._lock} is held. If no pageant is running, a crash left it behind: delete it."
                    ) from None
                time.sleep(0.05)
        try:
            os.write(handle, f"{os.getpid()}\n".encode())
            os.close(handle)
            yield
        finally:
            self._lock.unlink(missing_ok=True)

    def _entries(self) -> dict[str, Entry]:
        standing: dict[str, Entry] = {}
        if not self.path.exists():
            return standing
        content = self.path.read_bytes()
        complete = content[: content.rfind(b"\n") + 1]
        fields = set(Entry.__dataclass_fields__)
        for number, line in enumerate(complete.decode("utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"{self.path} line {number} is not JSON ({error}); mend or remove it") from None
            entry = Entry(**{key: value for key, value in record.items() if key in fields})
            standing[entry.slug] = entry
        return standing

    def _append(self, entry: Entry) -> None:
        line = (json.dumps(asdict(entry), ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
        with self.path.open("ab") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def claim(self, entry: Entry) -> Entry | None:
        with self._locked():
            current = self._entries().get(entry.slug)
            if current is not None and current.state in HOLDING:
                return current
            self._append(entry)
            return None

    def record(self, entry: Entry) -> None:
        with self._locked():
            self._append(entry)

    def state(self, slug: str) -> Entry | None:
        return self._entries().get(slug)

    def latest(self) -> list[Entry]:
        return list(self._entries().values())


# ── Uploading ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Video:
    """One recorded lesson to upload: its slug, its folder, and what YouTube is told of it."""

    slug: str
    folder: Path
    upload: youtube.Upload
    #: Whether it goes into the playlist: a lesson of the path does, a Short does not.
    listed: bool = True

    @property
    def video(self) -> Path:
        return self.folder / bundle.VIDEO

    @property
    def thumbnail(self) -> Path:
        chosen = self.folder / bundle.THUMBNAIL
        return chosen if chosen.is_file() else self.folder / bundle.COVER

    @property
    def captions(self) -> Path:
        return self.folder / bundle.CAPTIONS


@dataclass(frozen=True)
class Outcome:
    """What one run did with one lesson, for the command to say."""

    slug: str
    #: ``uploaded`` (a new video), ``finished`` (the steps an earlier upload left), ``skipped``
    #: (uploaded before), ``waiting`` (its fate is unknown) or ``failed``.
    did: str
    entry: Entry | None = None
    message: str = ""


def _start_session(client: _Client, video: Video, size: int) -> str:
    metadata = {
        "snippet": {
            "title": video.upload.title,
            "description": video.upload.description,
            "tags": list(video.upload.tags),
            "categoryId": CATEGORY,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False},
    }
    request = Request(
        "POST",
        f"{UPLOAD_API}/videos?uploadType=resumable&part=snippet,status",
        client.headers(
            {
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "video/mp4",
                "X-Upload-Content-Length": str(size),
            }
        ),
        json.dumps(metadata, ensure_ascii=False).encode("utf-8"),
    )
    answer = client.before(request, f"the upload of {video.slug}")
    session = answer.headers.get("location", "")
    if not session.startswith("https://"):
        raise Refused(f"YouTube's answer to the upload of {video.slug} named no upload session")
    return session


def _held_bytes(answer: Response) -> int:
    """How many bytes a 308 says the session holds, from its ``Range`` (``bytes=0-N``), or 0 for none."""
    held = answer.headers.get("range", "")
    return int(held.rsplit("-", 1)[1]) + 1 if "-" in held else 0


def _send_bytes(client: _Client, session: str, path: Path, size: int, slug: str) -> str:
    """Send the file to the upload session in parts, resuming from what YouTube says it holds after a
    server error or a part with no answer, and answer the video's id. ``FateUnknown`` when no answer
    says, the last bytes having left; ``Refused`` when YouTube refuses the upload outright."""
    offset = 0
    tries = 0
    with path.open("rb") as file:
        while True:
            file.seek(offset)
            part = file.read(CHUNK)
            last = offset + len(part) - 1
            request = Request(
                "PUT",
                session,
                client.headers({"Content-Type": "video/mp4", "Content-Range": f"bytes {offset}-{last}/{size}"}),
                part,
                UPLOAD_TIMEOUT,
            )
            try:
                answer: Response | None = client.transport(request)
            except Unsent:
                answer = None
            except Uncertain:
                answer = None
            if answer is not None and answer.ok:
                return _video_id(answer, slug)
            if answer is not None and answer.status == 308:
                offset = _held_bytes(answer)
                tries = 0
                continue
            if answer is not None and not _retryable(answer):
                raise _refusal(answer, f"the upload of {slug}")
            # A server error, or a part that never arrived or had no answer: ask the session what it holds.
            tries += 1
            if tries >= ATTEMPTS:
                raise FateUnknown(f"YouTube gave no answer to the upload of {slug} after {ATTEMPTS} tries")
            client.sleep(BACKOFF[min(tries - 1, len(BACKOFF) - 1)])
            status = Request(
                "PUT", session, client.headers({"Content-Range": f"bytes */{size}", "Content-Length": "0"})
            )
            try:
                asked = client.transport(status)
            except (Unsent, Uncertain) as error:
                raise FateUnknown(
                    f"the upload of {slug} was cut off and the session did not answer ({error})"
                ) from None
            if asked.ok:
                return _video_id(asked, slug)
            if asked.status == 308:
                offset = _held_bytes(asked)
                continue
            if asked.status == 404 or 400 <= asked.status < 500:
                # The session is gone: nothing was kept, so nothing was uploaded.
                raise _refusal(asked, f"the upload of {slug}")
            raise FateUnknown(f"YouTube answered {asked.status} when asked how much of {slug} it holds")


def _video_id(answer: Response, slug: str) -> str:
    found = (answer.json() or {}).get("id")
    if not isinstance(found, str) or not found:
        raise FateUnknown(f"YouTube took the upload of {slug} and its answer named no video")
    return found


def _set_thumbnail(client: _Client, video: Video, video_id: str) -> None:
    client.before(
        Request(
            "POST",
            f"{UPLOAD_API}/thumbnails/set?videoId={urllib.parse.quote(video_id)}",
            client.headers({"Content-Type": "image/jpeg"}),
            video.thumbnail.read_bytes(),
        ),
        f"the thumbnail of {video.slug}",
    )


def _add_captions(client: _Client, video: Video, video_id: str) -> None:
    boundary = "pageant-" + secrets.token_hex(12)
    snippet = {"snippet": {"videoId": video_id, "language": "en", "name": "English", "isDraft": False}}
    body = (
        (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{json.dumps(snippet)}\r\n"
            f"--{boundary}\r\nContent-Type: text/vtt\r\n\r\n"
        ).encode()
        + video.captions.read_bytes()
        + f"\r\n--{boundary}--\r\n".encode()
    )
    client.before(
        Request(
            "POST",
            f"{UPLOAD_API}/captions?uploadType=multipart&part=snippet",
            client.headers({"Content-Type": f"multipart/related; boundary={boundary}"}),
            body,
        ),
        f"the subtitles of {video.slug}",
    )


def playlist_id(client: _Client, title: str) -> str:
    """The id of the channel's playlist named ``title``, made, private, if it has none."""
    token = ""
    while True:
        query = {"part": "snippet", "mine": "true", "maxResults": "50", **({"pageToken": token} if token else {})}
        answer = (
            client.before(
                Request("GET", f"{API}/playlists?{urllib.parse.urlencode(query)}", client.headers()),
                "the list of the channel's playlists",
            ).json()
            or {}
        )
        for item in answer.get("items") or []:
            if (item.get("snippet") or {}).get("title") == title:
                return str(item["id"])
        token = str(answer.get("nextPageToken") or "")
        if not token:
            break
    made = client.json(
        "POST",
        f"{API}/playlists?part=snippet,status",
        {"snippet": {"title": title, "defaultLanguage": "en"}, "status": {"privacyStatus": "private"}},
        f"the playlist {title!r}",
    )
    return str(made["id"])


def _add_to_playlist(client: _Client, video: Video, video_id: str, playlist: str, position: int | None) -> None:
    snippet: dict[str, Any] = {"playlistId": playlist, "resourceId": {"kind": "youtube#video", "videoId": video_id}}
    if position is not None:
        snippet["position"] = position
    client.json(
        "POST", f"{API}/playlistItems?part=snippet", {"snippet": snippet}, f"the playlist entry of {video.slug}"
    )


def _finish(
    client: _Client,
    video: Video,
    entry: Entry,
    ledger: Ledger,
    *,
    playlist: Callable[[], str] | None,
    position: int | None,
) -> Entry:
    """The steps after the upload, each recorded once it is done, so a run that stops does only the rest."""
    steps: list[tuple[str, Callable[[], None]]] = [
        ("thumbnail", lambda: _set_thumbnail(client, video, entry.video_id)),
        ("captions", lambda: _add_captions(client, video, entry.video_id)),
    ]
    if video.listed and playlist is not None:
        steps.append(("playlist", lambda: _add_to_playlist(client, video, entry.video_id, playlist(), position)))
    for name, step in steps:
        if getattr(entry, name):
            continue
        step()
        entry = replace(
            entry,
            at=now(),
            error="",
            thumbnail=entry.thumbnail or name == "thumbnail",
            captions=entry.captions or name == "captions",
            playlist=entry.playlist or name == "playlist",
        )
        ledger.record(entry)
    entry = replace(entry, state="posted", at=now(), error="")
    ledger.record(entry)
    return entry


def publish_one(
    video: Video,
    *,
    ledger: Ledger,
    client: _Client,
    playlist: Callable[[], str] | None = None,
    position: int | None = None,
) -> Outcome:
    """Upload one lesson, or finish what an earlier run left of it, recording each step in ``ledger``.

    Raises ``QuotaSpent`` (the run stops) and ``FateUnknown`` (the claim is left *sending*, for
    ``pageant resolve``); any other refusal is recorded and answered as ``failed``.
    """
    standing = ledger.state(video.slug)
    if standing is not None and standing.state == "posted":
        return Outcome(video.slug, "skipped", standing, f"{video.slug} is on YouTube already: {standing.url}")
    if standing is not None and standing.state == "sending":
        raise FateUnknown(
            f"{video.slug}: an earlier upload's fate is unknown. Look for it in YouTube Studio, then run "
            f"`pageant resolve youtube {video.slug} --video <id>` or `--not-uploaded`"
        )
    if standing is not None and standing.state == "uploaded":
        try:
            entry = _finish(client, video, standing, ledger, playlist=playlist, position=position)
        except QuotaSpent:
            raise
        except Refused as refused:
            ledger.record(replace(ledger.state(video.slug) or standing, at=now(), error=str(refused)))
            return Outcome(video.slug, "failed", standing, str(refused))
        return Outcome(video.slug, "finished", entry, f"{video.slug}: finished at {entry.url}")

    for needed in (video.video, video.thumbnail, video.captions):
        if not needed.is_file():
            raise FileNotFoundError(f"Record {video.slug} first; missing: {needed}")
    held = ledger.claim(Entry(video.slug, "sending", now()))
    if held is not None:
        return Outcome(video.slug, "skipped", held, f"{video.slug} is held by another run ({held.state})")
    size = video.video.stat().st_size
    try:
        session = _start_session(client, video, size)
        video_id = _send_bytes(client, session, video.video, size, video.slug)
    except FateUnknown:
        raise
    except Refused as refused:
        ledger.record(Entry(video.slug, "failed", now(), error=str(refused)))
        if isinstance(refused, QuotaSpent):
            raise
        return Outcome(video.slug, "failed", None, str(refused))
    entry = Entry(video.slug, "uploaded", now(), video_id=video_id)
    ledger.record(entry)
    try:
        entry = _finish(client, video, entry, ledger, playlist=playlist, position=position)
    except QuotaSpent:
        raise
    except Refused as refused:
        ledger.record(replace(ledger.state(video.slug) or entry, at=now(), error=str(refused)))
        return Outcome(video.slug, "failed", ledger.state(video.slug), f"{refused} (the video is up: {entry.url})")
    return Outcome(video.slug, "uploaded", entry, f"{video.slug}: uploaded to {entry.url}. {PRIVATE_NOTE}")


def publish(
    videos: Sequence[Video],
    *,
    credentials: Credentials,
    ledger: Ledger,
    playlist: str = "",
    transport: Transport = urllib_transport,
    sleep: Callable[[float], object] = time.sleep,
    say: Callable[[str], object] = print,
) -> list[Outcome]:
    """Upload ``videos`` in order, each once, adding the listed ones to ``playlist`` in that order.

    A listed lesson takes its place among the listed lessons before it that are in the playlist
    already, so a path uploaded over several days still reads in its order. Stops at the first lesson
    whose fate is unknown, and at a refusal for quota; each lesson's outcome so far is answered, and
    the reason it stopped is raised after it is said.
    """
    client = _Client(transport, access_token(credentials, transport), sleep)
    found: dict[str, str] = {}

    def playlist_of() -> str:
        if "id" not in found:
            found["id"] = playlist_id(client, playlist)
        return found["id"]

    outcomes: list[Outcome] = []
    listed_before = 0
    for video in videos:
        position = listed_before if video.listed else None
        outcome = publish_one(
            video, ledger=ledger, client=client, playlist=playlist_of if playlist else None, position=position
        )
        say(outcome.message)
        outcomes.append(outcome)
        entry = ledger.state(video.slug)
        if video.listed and entry is not None and entry.playlist:
            listed_before += 1
    return outcomes


def resolve(ledger: Ledger, slug: str, *, video_id: str = "") -> Entry:
    """Record what a person found of an upload whose fate was unknown: the video's id, or none.

    With an id, the lesson is *uploaded* and the next run sets its thumbnail, subtitles and playlist;
    without one, it is *failed* and the next run uploads it again.
    """
    standing = ledger.state(slug)
    if standing is None:
        raise Refused(f"The ledger has no upload of {slug}")
    if standing.state == "posted":
        raise Refused(f"{slug} is on YouTube already ({standing.url}); there is nothing to resolve")
    if video_id:
        entry = Entry(slug, "uploaded", now(), video_id=video_id.strip())
    else:
        entry = Entry(slug, "failed", now(), error="resolved by hand: no video was found")
    ledger.record(entry)
    return entry


# ── What the command uploads ─────────────────────────────────────────────────


def read_upload(text: str) -> youtube.Upload:
    """``youtube.txt`` read back, the inverse of :func:`pageant.youtube.text_of`."""
    sections: dict[str, list[str]] = {}
    current = ""
    names = ("TITLE", "DESCRIPTION", "TAGS", "RELATED VIDEO")
    for line in text.split("\n"):
        if line in names and (not current or not sections[current] or sections[current][-1] == ""):
            current = line
            sections[current] = []
            continue
        if current:
            sections[current].append(line)

    def joined(name: str) -> str:
        return "\n".join(sections.get(name, [])).strip("\n")

    title = joined("TITLE")
    if not title:
        raise ValueError("youtube.txt holds no TITLE; write it again with `pageant youtube-text`")
    tags = tuple(tag.strip() for tag in joined("TAGS").split(",") if tag.strip())
    return youtube.Upload(title=title, description=joined("DESCRIPTION"), tags=tags, related=joined("RELATED VIDEO"))


def video_in(folder: Path, slug: str = "", *, listed: bool = True) -> Video:
    """The lesson recorded in ``folder``, to upload as ``youtube.txt`` there describes it."""
    text = folder / youtube.UPLOAD
    if not text.is_file():
        raise FileNotFoundError(f"{folder} holds no {youtube.UPLOAD}: run `pageant youtube-text` first")
    if not slug:
        page = folder / bundle.PAGE
        slug = str(json.loads(page.read_text(encoding="utf-8")).get("slug") or "") if page.is_file() else ""
    return Video(
        slug=slug or folder.name, folder=folder, upload=read_upload(text.read_text(encoding="utf-8")), listed=listed
    )


def videos_of(out: Path, path: bundle.LearningPath, shorts: Sequence[youtube.Short] = ()) -> list[Video]:
    """Each lesson of ``path`` recorded in ``out`` (its YouTube cut where one was recorded), then each Short."""
    return [video_in(youtube.recorded_for_youtube(out, page), page.slug) for page in path.lessons] + [
        video_in(out / short.page.folder, short.page.slug, listed=False) for short in shorts
    ]


__all__ = [
    "CLIENT_ID",
    "CLIENT_SECRET",
    "LEDGER",
    "PRIVATE_NOTE",
    "REFRESH_TOKEN",
    "Credentials",
    "Entry",
    "FateUnknown",
    "JsonLinesLedger",
    "Ledger",
    "Outcome",
    "QuotaSpent",
    "Refused",
    "Request",
    "Response",
    "Transport",
    "Uncertain",
    "Unsent",
    "Video",
    "access_token",
    "publish",
    "publish_one",
    "read_upload",
    "resolve",
    "settings",
    "sign_in",
    "urllib_transport",
    "video_in",
    "videos_of",
]
