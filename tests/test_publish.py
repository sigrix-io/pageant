"""Uploading lessons to YouTube (``pageant.publish``), against a recorded transport.

YouTube is played by :class:`FakeYouTube`: every request the upload makes is answered as YouTube's
API answers it (a resumable session's ``Location``, a 308 with the ``Range`` held, the video's id), and
each test plants the one answer it is about: a server error, a part cut off, an answer that never
comes, a quota spent. What is asserted is what YouTube was asked, in order, and what the ledger says.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

import pytest

from pageant import bundle, cli, publish, youtube

CREDENTIALS = publish.Credentials("client-id", "client-secret", "refresh-token")
SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=session-"


class FakeYouTube:
    """YouTube's API as the upload meets it, recording each request; ``plant`` answers one differently."""

    def __init__(self) -> None:
        self.requests: list[publish.Request] = []
        self.planted: list[tuple[Callable[[publish.Request], bool], Callable[[publish.Request], publish.Response]]] = []
        self.videos: dict[str, int] = {}  # session -> bytes held
        self.playlists: list[dict[str, object]] = []
        self.items: list[tuple[str, str, int | None]] = []
        self.made = 0

    def plant(
        self, when: Callable[[publish.Request], bool], answer: Callable[[publish.Request], publish.Response]
    ) -> None:
        self.planted.append((when, answer))

    def asked(self, method: str, start: str) -> list[publish.Request]:
        return [r for r in self.requests if r.method == method and r.url.startswith(start)]

    def __call__(self, request: publish.Request) -> publish.Response:
        self.requests.append(request)
        for index, (when, answer) in enumerate(self.planted):
            if when(request):
                del self.planted[index]
                return answer(request)
        return self.answer(request)

    def answer(self, request: publish.Request) -> publish.Response:
        url = request.url
        if url == publish.TOKEN:
            return _json(200, {"access_token": "token-1", "expires_in": 3599})
        assert request.headers.get("Authorization") == "Bearer token-1"
        if url.startswith(f"{publish.UPLOAD_API}/videos?uploadType=resumable"):
            self.made += 1
            session = f"{SESSION}{self.made}"
            self.videos[session] = 0
            assert json.loads(request.body)["status"]["privacyStatus"] == "private"
            return publish.Response(200, {"location": session})
        if url.startswith(SESSION):
            size = int(request.headers["Content-Range"].rsplit("/", 1)[1])
            if request.headers["Content-Range"].startswith("bytes */"):
                return self._held(url, size)
            start = int(request.headers["Content-Range"].split(" ")[1].split("-")[0])
            assert start == self.videos[url], "a part was sent from somewhere other than where the session stood"
            self.videos[url] = start + len(request.body)
            return self._held(url, size)
        if url.startswith(f"{publish.UPLOAD_API}/thumbnails/set"):
            return _json(200, {"items": []})
        if url.startswith(f"{publish.UPLOAD_API}/captions"):
            return _json(200, {"id": "caption-1"})
        if url.startswith(f"{publish.API}/playlists?part=snippet&mine"):
            return _json(200, {"items": self.playlists})
        if url.startswith(f"{publish.API}/playlists?part=snippet,status"):
            made = {"id": f"playlist-{len(self.playlists) + 1}", "snippet": json.loads(request.body)["snippet"]}
            self.playlists.append(made)
            return _json(200, made)
        if url.startswith(f"{publish.API}/playlistItems"):
            snippet = json.loads(request.body)["snippet"]
            self.items.append((snippet["playlistId"], snippet["resourceId"]["videoId"], snippet.get("position")))
            return _json(200, {"id": "item"})
        raise AssertionError(f"YouTube was asked something the test does not know: {request.method} {url}")

    def _held(self, session: str, size: int) -> publish.Response:
        held = self.videos[session]
        if held >= size:
            return _json(200, {"id": "video-" + session.rsplit("-", 1)[1]})
        return publish.Response(308, {"range": f"bytes=0-{held - 1}"} if held else {})


def _json(status: int, payload: object) -> publish.Response:
    return publish.Response(status, {"content-type": "application/json"}, json.dumps(payload).encode())


def _refusal(status: int, reason: str, message: str = "") -> publish.Response:
    return _json(status, {"error": {"code": status, "message": message or reason, "errors": [{"reason": reason}]}})


def _lesson(root: Path, slug: str, size: int = 10, *, listed: bool = True) -> publish.Video:
    folder = root / slug
    folder.mkdir(parents=True)
    (folder / bundle.VIDEO).write_bytes(b"v" * size)
    (folder / bundle.COVER).write_bytes(b"jpeg")
    (folder / bundle.CAPTIONS).write_text("WEBVTT\n\n00:00.000 --> 00:01.000\nHello\n", encoding="utf-8")
    upload = youtube.Upload(title=f"Lesson {slug}", description="What it shows.", tags=("tutorial",))
    (folder / youtube.UPLOAD).write_text(youtube.text_of(upload), encoding="utf-8")
    return publish.Video(slug=slug, folder=folder, upload=upload, listed=listed)


def _run(
    fake: FakeYouTube, videos: list[publish.Video], ledger: publish.JsonLinesLedger, **kwargs: object
) -> list[publish.Outcome]:
    said: list[str] = []
    outcomes = publish.publish(
        videos,
        credentials=CREDENTIALS,
        ledger=ledger,
        playlist="Notebook basics",
        transport=fake,
        sleep=lambda _seconds: None,
        say=said.append,
        **kwargs,  # type: ignore[arg-type]
    )
    return outcomes


@pytest.fixture
def ledger(tmp_path: Path) -> publish.JsonLinesLedger:
    return publish.JsonLinesLedger(tmp_path / "out" / publish.LEDGER)


def test_each_lesson_is_uploaded_with_its_thumbnail_subtitles_and_place_and_a_second_run_uploads_nothing(
    tmp_path: Path, ledger: publish.JsonLinesLedger
) -> None:
    fake = FakeYouTube()
    videos = [_lesson(tmp_path, "first"), _lesson(tmp_path, "second"), _lesson(tmp_path, "short", listed=False)]

    outcomes = _run(fake, videos, ledger)

    assert [o.did for o in outcomes] == ["uploaded", "uploaded", "uploaded"]
    assert all(publish.PRIVATE_NOTE in o.message for o in outcomes)
    assert [ledger.state(v.slug).video_id for v in videos] == ["video-1", "video-2", "video-3"]  # type: ignore[union-attr]
    assert {ledger.state(v.slug).state for v in videos} == {"posted"}  # type: ignore[union-attr]
    # The playlist was made once, private, and the lessons put in it in the path's order; the Short is not.
    assert [p["snippet"]["title"] for p in fake.playlists] == ["Notebook basics"]  # type: ignore[index]
    assert fake.items == [("playlist-1", "video-1", 0), ("playlist-1", "video-2", 1)]
    assert len(fake.asked("POST", f"{publish.UPLOAD_API}/thumbnails/set")) == 3
    captions = fake.asked("POST", f"{publish.UPLOAD_API}/captions")
    assert len(captions) == 3 and b'"language": "en"' in captions[0].body and b"WEBVTT" in captions[0].body
    first = json.loads(fake.asked("POST", f"{publish.UPLOAD_API}/videos")[0].body)
    assert first["snippet"]["title"] == "Lesson first" and first["snippet"]["tags"] == ["tutorial"]

    again = FakeYouTube()
    assert [o.did for o in _run(again, videos, ledger)] == ["skipped", "skipped", "skipped"]
    assert [r.url for r in again.requests] == [publish.TOKEN]


def test_a_refused_upload_is_retried(tmp_path: Path, ledger: publish.JsonLinesLedger) -> None:
    fake = FakeYouTube()
    starts = lambda r: r.url.startswith(f"{publish.UPLOAD_API}/videos?uploadType=resumable")  # noqa: E731
    fake.plant(starts, lambda r: _refusal(503, "backendError"))
    fake.plant(starts, lambda r: (_ for _ in ()).throw(publish.Unsent("could not reach https://www.googleapis.com")))

    (outcome,) = _run(fake, [_lesson(tmp_path, "first")], ledger)

    assert outcome.did == "uploaded"
    assert len(fake.asked("POST", f"{publish.UPLOAD_API}/videos")) == 3
    assert fake.made == 1


def test_a_part_cut_off_resumes_from_what_the_session_holds(tmp_path: Path, ledger: publish.JsonLinesLedger) -> None:
    fake = FakeYouTube()
    video = _lesson(tmp_path, "first", size=publish.CHUNK * 2 + 5)

    def lost(request: publish.Request) -> publish.Response:
        fake.videos[request.url] += len(request.body)  # YouTube kept it; the answer was lost
        raise publish.Uncertain("no answer")

    fake.plant(lambda r: r.method == "PUT" and "bytes */" not in r.headers.get("Content-Range", ""), lost)

    (outcome,) = _run(fake, [video], ledger)

    assert outcome.did == "uploaded"
    ranges = [r.headers["Content-Range"] for r in fake.asked("PUT", SESSION)]
    size = publish.CHUNK * 2 + 5
    assert ranges == [
        f"bytes 0-{publish.CHUNK - 1}/{size}",
        f"bytes */{size}",
        f"bytes {publish.CHUNK}-{2 * publish.CHUNK - 1}/{size}",
        f"bytes {2 * publish.CHUNK}-{size - 1}/{size}",
    ]


def test_an_upload_whose_fate_is_unknown_is_not_uploaded_again(tmp_path: Path, ledger: publish.JsonLinesLedger) -> None:
    fake = FakeYouTube()
    videos = [_lesson(tmp_path, "first"), _lesson(tmp_path, "second")]
    silent = lambda r: (_ for _ in ()).throw(publish.Uncertain("no answer"))  # noqa: E731
    on_session = lambda r: r.method == "PUT"  # noqa: E731
    fake.plant(on_session, silent)
    fake.plant(on_session, silent)

    with pytest.raises(publish.FateUnknown):
        _run(fake, videos, ledger)

    assert ledger.state("first").state == "sending"  # type: ignore[union-attr]
    assert ledger.state("second") is None, "the run went on past a lesson whose fate is unknown"

    again = FakeYouTube()
    with pytest.raises(publish.FateUnknown, match="pageant resolve youtube first"):
        _run(again, videos, ledger)
    assert [r.url for r in again.requests] == [publish.TOKEN]

    # A person finds the video in YouTube Studio: the next run sets what it lacks and uploads nothing of it.
    publish.resolve(ledger, "first", video_id="found-1")
    third = FakeYouTube()
    outcomes = _run(third, videos, ledger)
    assert [o.did for o in outcomes] == ["finished", "uploaded"]
    assert third.made == 1
    assert third.items == [("playlist-1", "found-1", 0), ("playlist-1", "video-1", 1)]


def test_a_spent_quota_stops_the_run_and_is_not_asked_again(tmp_path: Path, ledger: publish.JsonLinesLedger) -> None:
    fake = FakeYouTube()
    videos = [_lesson(tmp_path, "first"), _lesson(tmp_path, "second")]
    fake.plant(lambda r: "uploadType=resumable" in r.url, lambda r: _refusal(403, "quotaExceeded"))

    with pytest.raises(publish.QuotaSpent, match="tomorrow"):
        _run(fake, videos, ledger)

    assert len(fake.asked("POST", f"{publish.UPLOAD_API}/videos")) == 1
    assert ledger.state("first").state == "failed"  # type: ignore[union-attr]
    assert ledger.state("second") is None


def test_a_refused_step_after_the_upload_is_done_by_the_next_run_alone(
    tmp_path: Path, ledger: publish.JsonLinesLedger
) -> None:
    fake = FakeYouTube()
    video = _lesson(tmp_path, "first")
    fake.plant(lambda r: "captions" in r.url, lambda r: _refusal(403, "forbidden", "The channel may not add captions"))

    (outcome,) = _run(fake, [video], ledger)

    assert outcome.did == "failed" and "video-1" in outcome.message
    standing = ledger.state("first")
    assert standing is not None and (standing.state, standing.thumbnail, standing.captions) == ("uploaded", True, False)

    again = FakeYouTube()
    (outcome,) = _run(again, [video], ledger)
    assert outcome.did == "finished"
    assert again.made == 0 and not again.asked("POST", f"{publish.UPLOAD_API}/thumbnails")
    assert len(again.asked("POST", f"{publish.UPLOAD_API}/captions")) == 1
    assert ledger.state("first").state == "posted"  # type: ignore[union-attr]


def test_a_refused_sign_in_says_to_sign_in_again() -> None:
    def refuse(request: publish.Request) -> publish.Response:
        return _json(400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})

    with pytest.raises(publish.Refused, match="pageant auth youtube"):
        publish.access_token(CREDENTIALS, refuse)


def test_youtube_txt_reads_back_as_it_was_written() -> None:
    upload = youtube.Upload(
        title="Lesson 1: a first note",
        description="A summary.\n\nChapters\n0:00 Start\n\nTAGS are words, said in the description.",
        tags=("notebook", "tutorial"),
        related="Lesson 1 — https://youtu.be/abc",
    )
    assert publish.read_upload(youtube.text_of(upload)) == upload
    plain = youtube.Upload(title="T", description="D", tags=())
    assert publish.read_upload(youtube.text_of(plain)) == plain


def test_sign_in_hands_back_the_settings_to_keep() -> None:
    sent: list[publish.Request] = []

    def google(request: publish.Request) -> publish.Response:
        sent.append(request)
        return _json(200, {"access_token": "a", "refresh_token": "refresh-1", "expires_in": 3599})

    def browser(start: str) -> None:
        def visit() -> None:
            opener = urllib.request.build_opener(_NoRedirect())
            try:
                opener.open(start)
            except urllib.error.HTTPError as redirect:
                location = redirect.headers["Location"]
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query))
            assert query["access_type"] == "offline" and query["scope"] == publish.SCOPE
            assert query["code_challenge_method"] == "S256"
            back = query["redirect_uri"] + "?" + urllib.parse.urlencode({"code": "code-1", "state": query["state"]})
            urllib.request.urlopen(back).read()  # noqa: S310 - the loopback address

        threading.Thread(target=visit, daemon=True).start()

    credentials = publish.sign_in(
        "client-id", "secret", transport=google, open_browser=browser, say=lambda _: None, wait=10
    )

    assert credentials == publish.Credentials("client-id", "secret", "refresh-1")
    form = dict(urllib.parse.parse_qsl(sent[0].body.decode()))
    assert form["code"] == "code-1" and form["grant_type"] == "authorization_code" and form["code_verifier"]
    assert publish.settings(credentials).splitlines() == [
        f"{publish.CLIENT_ID}=client-id",
        f"{publish.CLIENT_SECRET}=secret",
        f"{publish.REFRESH_TOKEN}=refresh-1",
    ]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def test_the_command_uploads_a_pages_files_path_and_resolves_by_hand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pages.py").write_text(
        "from pageant import bundle, youtube\n"
        "FIRST = bundle.Page(folder='first', slug='first-lesson', title='First', summary='S.', body='B')\n"
        "PATH = bundle.LearningPath(title='Basics', audience='All', description='D.', lessons=(FIRST,))\n"
        "PRODUCT = youtube.Product(name='N', about='A.', link='https://example.com', all_lessons='https://example.com/l', scripted='')\n",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    _lesson(out, "first")
    fake = FakeYouTube()
    monkeypatch.setattr(publish, "urllib_transport", fake)
    monkeypatch.setenv(publish.CLIENT_ID, "client-id")
    monkeypatch.setenv(publish.CLIENT_SECRET, "client-secret")
    monkeypatch.setenv(publish.REFRESH_TOKEN, "refresh-token")

    assert cli.main(["publish", "youtube", str(tmp_path / "pages.py"), "--playlist", "Basics"]) == 0
    said = capsys.readouterr().out
    assert "first-lesson: uploaded to https://youtu.be/video-1" in said and "private" in said
    ledger = publish.JsonLinesLedger(out / publish.LEDGER)
    assert ledger.state("first-lesson").state == "posted"  # type: ignore[union-attr]

    assert cli.main(["resolve", "youtube", "first-lesson", "--not-uploaded", "--out", str(out)]) == 1
    assert "on YouTube already" in capsys.readouterr().err
