"""Stock footage (``pageant.footage``), against a recorded transport: Pexels and Pixabay are played by a fake."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pageant import footage, publish

KEY = "sekret-key-value"


def _pexels(*clips: tuple[int, float, int, int]) -> bytes:
    return json.dumps(
        {
            "videos": [
                {
                    "id": id_,
                    "url": f"https://www.pexels.com/video/{id_}/",
                    "image": f"https://images.pexels.com/{id_}.jpg",
                    "duration": duration,
                    "user": {"name": "Ann", "url": "https://www.pexels.com/@ann"},
                    "video_files": [
                        {
                            "link": f"https://videos.pexels.com/{id_}.mp4",
                            "file_type": "video/mp4",
                            "width": w,
                            "height": h,
                        }
                    ],
                }
                for id_, duration, w, h in clips
            ]
        }
    ).encode()


def _pixabay(*clips: tuple[int, float, int, int]) -> bytes:
    return json.dumps(
        {
            "hits": [
                {
                    "id": id_,
                    "pageURL": f"https://pixabay.com/videos/{id_}/",
                    "duration": duration,
                    "user": "bob",
                    "user_id": 7,
                    "videos": {
                        "large": {
                            "url": f"https://cdn.pixabay.com/{id_}.mp4",
                            "width": w,
                            "height": h,
                            "thumbnail": "https://cdn.pixabay.com/t.jpg",
                        }
                    },
                }
                for id_, duration, w, h in clips
            ]
        }
    ).encode()


class Net:
    def __init__(self, answers: dict[str, publish.Response]) -> None:
        self.answers = answers
        self.requests: list[publish.Request] = []
        #: What Pexels answers for a clip asked for by its id.
        self.clips: dict[str, bytes] = {}

    def __call__(self, request: publish.Request) -> publish.Response:
        self.requests.append(request)
        host = request.url.split("/")[2]
        if host == "api.pexels.com" and "/videos/videos/" in request.url:
            clip = self.clips.get(request.url.rpartition("/")[2])
            return publish.Response(200, {}, clip) if clip else publish.Response(404, {})
        return self.answers.get(host, publish.Response(404, {}))


def _sources(net: Net) -> list[footage.Source]:
    env = {"PEXELS_API_KEY": KEY, "PIXABAY_API_KEY": KEY}
    return [footage.Pexels(net, env), footage.Pixabay(net, env)]


def test_the_rule_chooses_and_a_second_run_asks_the_network_for_nothing(tmp_path: Path) -> None:
    net = Net(
        {
            "api.pexels.com": publish.Response(
                200, {}, _pexels((1, 3, 1080, 1920), (2, 9, 720, 1280), (3, 9, 2160, 3840))
            ),
            "pixabay.com": publish.Response(200, {}, _pixabay((4, 10, 1920, 1080))),
        }
    )
    scenes = [footage.Wanted("typing on a laptop", length=5)]
    first = footage.plan(scenes, _sources(net), cache=tmp_path)
    asked = len(net.requests)
    second = footage.plan(scenes, _sources(net), cache=tmp_path)

    assert first.choices[0].taken.key == "pexels:3"  # 1 is too short, 2 too narrow
    assert second == first
    assert len(net.requests) == asked
    reasons = {j.candidate.key: j.reason for j in first.choices[0].judged}
    assert "lasts 3 s" in reasons["pexels:1"] and "1080x1920" in reasons["pexels:2"] and reasons["pixabay:4"]


def test_no_clip_is_taken_twice(tmp_path: Path) -> None:
    net = Net({"api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920), (2, 9, 1080, 1920)))})
    chosen = footage.plan(
        [footage.Wanted("a"), footage.Wanted("b")], [footage.Pexels(net, {"PEXELS_API_KEY": KEY})], cache=tmp_path
    )

    assert [c.taken.key for c in chosen.choices] == ["pexels:1", "pexels:2"]


def test_a_refused_key_names_the_variable_and_no_address(tmp_path: Path) -> None:
    net = Net({"pixabay.com": publish.Response(400, {}, b"[ERROR 400] bad key")})
    with pytest.raises(footage.Refused) as error:
        footage.plan([footage.Wanted("a")], [footage.Pixabay(net, {"PIXABAY_API_KEY": KEY})], cache=tmp_path)

    assert "PIXABAY_API_KEY" in str(error.value)
    assert KEY not in str(error.value) and "https://" not in str(error.value)
    assert not any(KEY in p.read_text() for p in tmp_path.rglob("*") if p.is_file())


def test_a_missing_key_names_the_variable(tmp_path: Path) -> None:
    with pytest.raises(footage.Refused, match="PEXELS_API_KEY"):
        footage.plan([footage.Wanted("a")], [footage.Pexels(Net({}), {})], cache=tmp_path)


def test_a_scene_nothing_fits_stops_the_run_by_name(tmp_path: Path) -> None:
    net = Net({"api.pexels.com": publish.Response(200, {}, _pexels((1, 1, 320, 240)))})
    with pytest.raises(footage.Refused, match=r'Scene 2 \("empty desk"\)'):
        footage.plan(
            [footage.Wanted("ok"), footage.Wanted("empty desk")],
            [footage.Pexels(_Two(net), {"PEXELS_API_KEY": KEY})],
            cache=tmp_path,
        )


class _Two:
    """A first search that finds a clip, then ones that find only a small one."""

    def __init__(self, net: Net) -> None:
        self.net, self.calls = net, 0

    def __call__(self, request: publish.Request) -> publish.Response:
        self.calls += 1
        body = _pexels((1, 9, 1080, 1920)) if self.calls == 1 else _pexels((2, 1, 320, 240))
        return publish.Response(200, {}, body)


def test_a_limit_stops_the_run_and_says_when_it_lifts(tmp_path: Path) -> None:
    net = Net({"api.pexels.com": publish.Response(429, {"x-ratelimit-reset": "2000000000"})})
    source = footage.Pexels(net, {"PEXELS_API_KEY": KEY})
    with pytest.raises(footage.RateLimited, match="2033-05-18") as error:
        footage.plan([footage.Wanted("a")], [source], cache=tmp_path)
    assert error.value.until == 2000000000
    asked = len(net.requests)
    with pytest.raises(footage.RateLimited):
        footage.plan([footage.Wanted("a")], [source], cache=tmp_path)
    assert len(net.requests) == asked  # the limit was remembered


def test_a_picking_storyboard_renders_only_from_named_clips(tmp_path: Path) -> None:
    net = Net({"api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920), (2, 9, 1080, 1920)))})
    source = [footage.Pexels(net, {"PEXELS_API_KEY": KEY})]
    with pytest.raises(footage.Refused, match="Scene 1"):
        footage.plan([footage.Wanted("a")], source, require_picks=True, cache=tmp_path)

    footage.survey([footage.Wanted("a")], source, require_picks=True, cache=tmp_path)
    chosen = footage.plan([footage.Wanted("a", pick="pexels:2")], source, require_picks=True, cache=tmp_path)
    assert chosen.choices[0].taken.key == "pexels:2"
    with pytest.raises(footage.Refused, match="pexels has no clip 9"):
        footage.plan([footage.Wanted("a", pick="pexels:9")], source, cache=tmp_path)


def test_fetch_keeps_files_and_credits_name_every_clip(tmp_path: Path) -> None:
    net = Net(
        {
            "api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920))),
            "videos.pexels.com": publish.Response(200, {}, b"MP4"),
        }
    )
    sources = [footage.Pexels(net, {"PEXELS_API_KEY": KEY})]
    chosen = footage.plan([footage.Wanted("a")], sources, cache=tmp_path)
    paths = footage.fetch_plan(chosen, sources, cache=tmp_path)
    footage.fetch_plan(chosen, sources, cache=tmp_path)
    out = tmp_path / "out"
    footage.write(chosen, sources, out)

    assert paths[1].read_bytes() == b"MP4"
    assert sum(r.url.startswith("https://videos.") for r in net.requests) == 1
    [credit] = json.loads((out / "credits.json").read_text())
    assert (
        credit["source"] == "pexels"
        and credit["maker"] == "Ann"
        and credit["page"].startswith("https://www.pexels.com/video/")
    )
    assert json.loads((out / "footage.json").read_text())["scenes"][0]["taken"] == "pexels:1"


def test_the_contact_sheet_has_a_frame_for_each_candidate(tmp_path: Path) -> None:
    net = Net(
        {
            "api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920), (2, 9, 1080, 1920))),
            "images.pexels.com": publish.Response(200, {}, b"JPG"),
        }
    )
    chosen = footage.plan([footage.Wanted("a")], [footage.Pexels(net, {"PEXELS_API_KEY": KEY})], cache=tmp_path / "c")
    sheet = footage.contact_sheet(chosen, tmp_path / "out", net)

    assert sheet.read_text().count("<img") == 2
    assert len(list((tmp_path / "out" / "frames").glob("*.jpg"))) == 2


def _one(net: Net, environ: dict[str, str] | None = None) -> list[footage.Source]:
    return [footage.Pexels(net, {"PEXELS_API_KEY": KEY} if environ is None else environ)]


def test_an_upright_clip_that_does_not_cover_the_frame_does_not_pass() -> None:
    rule = footage.Rule()

    assert rule.file_fits(1080, 1920) and rule.file_fits(3840, 2160) and rule.file_fits(1440, 2560)
    assert not rule.file_fits(1080, 1350), "four by five would be scaled up, and the render refuses it"
    assert not rule.file_fits(1920, 1080) and not rule.file_fits(720, 1280)


def test_a_clip_a_later_scene_names_is_left_for_it(tmp_path: Path) -> None:
    net = Net({"api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920), (2, 9, 1080, 1920)))})

    chosen = footage.plan([footage.Wanted("a"), footage.Wanted("a", pick="pexels:1")], _one(net), cache=tmp_path)

    assert [key for _, clip in chosen.taken for key in [clip.key]] == ["pexels:2", "pexels:1"]


def test_every_scene_at_fault_is_named_at_once(tmp_path: Path) -> None:
    net = Net({"api.pexels.com": publish.Response(200, {}, _pexels((1, 1, 320, 240)))})
    with pytest.raises(footage.Refused) as error:
        footage.plan([footage.Wanted("a", scene=2), footage.Wanted("b", scene=5)], _one(net), cache=tmp_path)
    assert [reason[:7] for reason in error.value.reasons] == ["Scene 2", "Scene 5"]

    asked = len(net.requests)
    with pytest.raises(footage.Refused) as error:
        footage.plan([footage.Wanted("c"), footage.Wanted("d")], _one(net), require_picks=True, cache=tmp_path)
    assert len(error.value.reasons) == 2
    assert len(net.requests) == asked, "nothing is searched for before every clip is named"


def test_a_named_clip_outlives_the_search_that_found_it(tmp_path: Path) -> None:
    net = Net(
        {
            "api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920))),
            "videos.pexels.com": publish.Response(200, {}, b"MP4"),
        }
    )
    now = 1_000_000.0
    scenes = [footage.Wanted("a", pick="pexels:1")]
    footage.survey(scenes, _one(net), cache=tmp_path, clock=lambda: now)
    asked = len(net.requests)
    footage.plan(scenes, _one(net), cache=tmp_path, clock=lambda: now)
    assert len(net.requests) == asked, "the search knew it"

    # Two days on the search finds it no more, and its file was never fetched: it is asked for by its id.
    now += 2 * footage.SEARCH_TTL
    net.clips["1"] = json.dumps(json.loads(_pexels((1, 9, 1080, 1920)))["videos"][0]).encode()
    chosen = footage.plan(scenes, _one(net), cache=tmp_path, clock=lambda: now)
    assert [request.url for request in net.requests[asked:]] == ["https://api.pexels.com/videos/videos/1"]
    footage.fetch_plan(chosen, _one(net), cache=tmp_path)

    # Its file kept, it takes no search, no key and no network, however long after.
    now += 99 * footage.SEARCH_TTL
    asked = len(net.requests)
    again = footage.plan(scenes, [], cache=tmp_path, clock=lambda: now)
    assert footage.fetch_plan(again, [], cache=tmp_path)[1].read_bytes() == b"MP4"
    assert len(net.requests) == asked


def test_pixabay_looks_a_clip_up_by_its_id_and_tells_a_bad_id_from_a_bad_key(tmp_path: Path) -> None:
    net = Net({"pixabay.com": publish.Response(200, {}, _pixabay((4, 10, 2160, 3840)))})
    source = footage.Pixabay(net, {"PIXABAY_API_KEY": KEY})
    found = source.clip("4")

    assert found is not None and found.key == "pixabay:4"
    assert source.clip("5") is None, "another clip's answer is not taken for it"
    assert "id=4" in net.requests[0].url
    net.answers["pixabay.com"] = publish.Response(400, {}, b'[ERROR 400] "id" is out of valid range.')
    with pytest.raises(footage.Refused, match=r"^pixabay answered 400\.$"):
        source.clip("0")


def test_with_no_key_at_all_both_variables_are_named(tmp_path: Path) -> None:
    assert footage.configured(Net({}), {}) == []
    assert [s.name for s in footage.configured(Net({}), {"PIXABAY_API_KEY": KEY})] == ["pixabay"]
    with pytest.raises(footage.Refused, match="PEXELS_API_KEY or PIXABAY_API_KEY"):
        footage.plan([footage.Wanted("a")], [], cache=tmp_path)
    with pytest.raises(footage.Refused, match="PIXABAY_API_KEY is not set"):
        footage.plan([footage.Wanted("a", pick="pixabay:4")], [], cache=tmp_path)


def test_a_file_its_source_refuses_is_not_kept_and_not_called_a_refused_key(tmp_path: Path) -> None:
    net = Net(
        {
            "api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920))),
            "videos.pexels.com": publish.Response(403, {}, b"no"),
        }
    )
    chosen = footage.plan([footage.Wanted("a")], _one(net), cache=tmp_path)
    with pytest.raises(footage.Refused, match=r"^pexels answered 403 for the file of pexels:1\.$"):
        footage.fetch_plan(chosen, _one(net), cache=tmp_path)

    assert not list(tmp_path.rglob("*.mp4*"))
    [asked] = [request for request in net.requests if "videos.pexels.com" in request.url]
    assert not asked.headers, "the key is not sent to where the files are"


def test_a_file_that_has_moved_is_followed_to_where_it_is(tmp_path: Path) -> None:
    net = Net(
        {
            "api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920))),
            "videos.pexels.com": publish.Response(302, {"location": "https://files.example/1.mp4"}),
            "files.example": publish.Response(200, {}, b"MP4"),
        }
    )
    chosen = footage.plan([footage.Wanted("a")], _one(net), cache=tmp_path)

    assert footage.fetch_plan(chosen, _one(net), cache=tmp_path)[1].read_bytes() == b"MP4"
    assert not net.requests[-1].headers


def test_a_survey_says_what_cannot_be_shown_and_takes_nothing_where_every_clip_is_to_be_picked(tmp_path: Path) -> None:
    net = Net({"api.pexels.com": publish.Response(200, {}, _pexels((1, 2, 1080, 1920), (2, 9, 1080, 1920)))})
    scenes = [footage.Wanted("a", length=5), footage.Wanted("<b>", length=20, scene=4)]

    found = footage.survey(scenes, _one(net), require_picks=True, cache=tmp_path / "c")

    assert found.taken == [] and len(found.problems) == 1
    assert found.problems[0].startswith('Scene 4 ("<b>"): no clip fits, of 2 found')
    page = footage.contact_sheet(found, tmp_path / "out", net).read_text("utf-8")
    assert "<h2>Scene 4: &lt;b&gt;</h2>" in page and 'class="taken"' not in page
    assert page.count('class="fails"') == 3, "the short clip in both, and the other in the second"
    assert "No still." in page, "a still that cannot be fetched stops nothing"
