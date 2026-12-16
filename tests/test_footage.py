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

    def __call__(self, request: publish.Request) -> publish.Response:
        self.requests.append(request)
        host = request.url.split("/")[2]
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
    scenes = [footage.Stock("typing on a laptop", length=5)]
    first = footage.plan(scenes, _sources(net), cache=tmp_path)
    asked = len(net.requests)
    second = footage.plan(scenes, _sources(net), cache=tmp_path)

    assert first.choices[0].taken.key == "pexels:3"  # 1 is too short, 2 too narrow
    assert second == first
    assert len(net.requests) == asked
    reasons = {j.candidate.key: j.reason for j in first.choices[0].judged}
    assert "lasts 3s" in reasons["pexels:1"] and "1,080" in reasons["pexels:2"] and reasons["pixabay:4"]


def test_no_clip_is_taken_twice(tmp_path: Path) -> None:
    net = Net({"api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920), (2, 9, 1080, 1920)))})
    chosen = footage.plan(
        [footage.Stock("a"), footage.Stock("b")], [footage.Pexels(net, {"PEXELS_API_KEY": KEY})], cache=tmp_path
    )

    assert [c.taken.key for c in chosen.choices] == ["pexels:1", "pexels:2"]


def test_a_refused_key_names_the_variable_and_no_address(tmp_path: Path) -> None:
    net = Net({"pixabay.com": publish.Response(400, {}, b"[ERROR 400] bad key")})
    with pytest.raises(footage.Refused) as error:
        footage.plan([footage.Stock("a")], [footage.Pixabay(net, {"PIXABAY_API_KEY": KEY})], cache=tmp_path)

    assert "PIXABAY_API_KEY" in str(error.value)
    assert KEY not in str(error.value) and "https://" not in str(error.value)
    assert not any(KEY in p.read_text() for p in tmp_path.rglob("*") if p.is_file())


def test_a_missing_key_names_the_variable(tmp_path: Path) -> None:
    with pytest.raises(footage.Refused, match="PEXELS_API_KEY"):
        footage.plan([footage.Stock("a")], [footage.Pexels(Net({}), {})], cache=tmp_path)


def test_a_scene_nothing_fits_stops_the_run_by_name(tmp_path: Path) -> None:
    net = Net({"api.pexels.com": publish.Response(200, {}, _pexels((1, 1, 320, 240)))})
    with pytest.raises(footage.Refused, match=r'scene 2 \("empty desk"\)'):
        footage.plan(
            [footage.Stock("ok"), footage.Stock("empty desk")],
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
        footage.plan([footage.Stock("a")], [source], cache=tmp_path)
    assert error.value.until == 2000000000
    asked = len(net.requests)
    with pytest.raises(footage.RateLimited):
        footage.plan([footage.Stock("a")], [source], cache=tmp_path)
    assert len(net.requests) == asked  # the limit was remembered


def test_a_picking_storyboard_renders_only_from_named_clips(tmp_path: Path) -> None:
    net = Net({"api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920), (2, 9, 1080, 1920)))})
    source = [footage.Pexels(net, {"PEXELS_API_KEY": KEY})]
    with pytest.raises(footage.Refused, match="scene 1"):
        footage.plan([footage.Stock("a")], source, require_picks=True, cache=tmp_path)

    chosen = footage.plan([footage.Stock("a", pick="pexels:2")], source, require_picks=True, cache=tmp_path)
    assert chosen.choices[0].taken.key == "pexels:2"
    with pytest.raises(footage.Refused, match="did not find"):
        footage.plan([footage.Stock("a", pick="pexels:9")], source, cache=tmp_path)


def test_fetch_keeps_files_and_credits_name_every_clip(tmp_path: Path) -> None:
    net = Net(
        {
            "api.pexels.com": publish.Response(200, {}, _pexels((1, 9, 1080, 1920))),
            "videos.pexels.com": publish.Response(200, {}, b"MP4"),
        }
    )
    sources = [footage.Pexels(net, {"PEXELS_API_KEY": KEY})]
    chosen = footage.plan([footage.Stock("a")], sources, cache=tmp_path)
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
    chosen = footage.plan([footage.Stock("a")], [footage.Pexels(net, {"PEXELS_API_KEY": KEY})], cache=tmp_path / "c")
    sheet = footage.contact_sheet(chosen, tmp_path / "out", net)

    assert sheet.read_text().count("<img") == 2
    assert len(list((tmp_path / "out" / "frames").glob("*.jpg"))) == 2
