"""A lesson's voice, and a blend of voices (``pageant.narrate``): what a blend is, what it speaks in, and what a clip is kept by.

A lesson's ``voice`` was one of Kokoro's by name. A film that wants a voice Kokoro has not got can
blend two or more of them, ``{"am_onyx": 0.6, "am_michael": 0.4}``, which speaks in the weighted mean of
their style vectors, and a clip is cached by its voice: a blend that shared a key with one of its
voices would speak that voice's clips, and a weight changed would speak nothing again. These hold the
blend to its shares and its refusals, the style vector it hands Kokoro, and the key its clips are
kept under, without the model: a stand-in answers for Kokoro, which is fetched in CI's record job.

The voice takes numpy, which only the record extra installs: without it these are skipped, unless
``PAGEANT_STUDIO_TESTS=required``, as CI's studio job sets it.
"""

from __future__ import annotations

import hashlib
import os
import wave
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

try:
    import numpy as np

    from pageant import narrate
except ModuleNotFoundError as missing:
    if os.environ.get("PAGEANT_STUDIO_TESTS") == "required":
        raise
    pytest.skip(f"the voice takes the record extra; {missing.name} is not installed", allow_module_level=True)

#: What a voice is in the stand-in's model: rows of style vectors, as the model's own are (one per phoneme count).
STYLES = {
    "am_onyx": np.full((5, 1, 4), 1.0, dtype=np.float32),
    "am_michael": np.full((5, 1, 4), 3.0, dtype=np.float32),
    "af_heart": np.full((5, 1, 4), 5.0, dtype=np.float32),
}


class _Kokoro:
    """What a voice asks of Kokoro: a voice's style vector by name, and a line spoken in a voice, named or a vector."""

    def __init__(self) -> None:
        self.spoken: list[tuple[str, Any]] = []

    def get_voice_style(self, name: str) -> np.ndarray:
        return STYLES[name]  # a KeyError for a voice the model has not, as its file gives

    def create(self, words: str, voice: Any, speed: float, lang: str) -> tuple[np.ndarray, int]:
        self.spoken.append((words, voice))
        return np.sin(np.linspace(0, 200, 2400, dtype=np.float32)), 24_000


def _voice(name: str | Mapping[str, float], kokoro: _Kokoro | None = None) -> narrate.Voice:
    voice = narrate.Voice(name)
    voice._kokoro = kokoro or _Kokoro()
    return voice


def test_a_blend_is_its_voices_shares_of_one_whatever_their_weights_or_the_order_they_are_named_in() -> None:
    shares = {"am_michael": 0.4, "am_onyx": 0.6}

    assert narrate.blend({"am_onyx": 0.6, "am_michael": 0.4}) == shares
    assert narrate.blend({"am_michael": 40, "am_onyx": 60}) == shares, "the weights are relative"
    assert narrate.blend({"am_onyx": 3, "am_michael": 2}) == shares
    # Weights that add up to a hair over or under one are one blend with the whole numbers they round to.
    assert narrate.blend({"a": 0.7, "b": 0.2, "c": 0.1}) == narrate.blend({"a": 7, "b": 2, "c": 1})
    assert list(narrate.blend({"b": 1, "a": 1})) == ["a", "b"], "in the order of their names"


def test_a_voice_with_no_weight_is_not_in_the_blend_and_a_blend_of_one_voice_is_that_voice() -> None:
    assert narrate.blend({"am_onyx": 1, "am_michael": 0}) == {"am_onyx": 1.0}
    # Its share rounds away to nothing.
    assert narrate.blend({"am_onyx": 1, "am_michael": 1e-9}) == {"am_onyx": 1.0}

    one = narrate.Voice({"am_onyx": 0.25, "am_michael": 0})
    assert (one.name, one.shares) == ("am_onyx", {}), "named as the voice, so its clips are the voice's"
    two = narrate.Voice({"am_onyx": 0.6, "am_michael": 0.4})
    assert two.shares == {"am_michael": 0.4, "am_onyx": 0.6}
    assert two.name == 'blend:{"am_michael":0.4,"am_onyx":0.6}'
    assert narrate.Voice("af_heart").name == "af_heart"
    assert narrate.Voice().name == "af_heart"


@pytest.mark.parametrize(
    ("given", "reason"),
    [
        ({}, "needs a voice with a weight above zero"),
        ({"am_onyx": 0, "am_michael": 0}, "needs a voice with a weight above zero"),
        ({"am_onyx": -0.5, "am_michael": 1.5}, "weight of am_onyx in a blend is a number of zero or more, not -0.5"),
        ({"am_onyx": float("nan")}, "weight of am_onyx in a blend is a number of zero or more"),
        ({"am_onyx": float("inf")}, "weight of am_onyx in a blend is a number of zero or more"),
        ({"am_onyx": "60%"}, "weight of am_onyx in a blend is a number of zero or more, not '60%'"),
        ({"": 1.0}, "named by a string, not ''"),
        ({7: 1.0}, "named by a string, not 7"),
    ],
    ids=["none", "all zero", "negative", "nan", "infinite", "not a number", "no name", "not a name"],
)
def test_a_blend_that_is_not_one_is_refused_with_its_reason(given: Mapping[Any, Any], reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        narrate.blend(given)
    with pytest.raises(ValueError, match=reason):
        narrate.Voice(given)


def test_a_blend_speaks_in_the_weighted_mean_of_its_voices_style_vectors() -> None:
    kokoro = _Kokoro()
    voice = _voice({"am_onyx": 60, "am_michael": 40}, kokoro)

    style = voice.style()

    assert style.dtype == np.float32
    assert style.shape == STYLES["am_onyx"].shape, "a style vector of the shape the model takes"
    assert style == pytest.approx(np.full((5, 1, 4), 0.6 * 1.0 + 0.4 * 3.0))

    voice.say("A line in two voices.", Path(os.devnull))
    [(words, spoken)] = kokoro.spoken
    assert words == "A line in two voices."
    assert isinstance(spoken, np.ndarray), "the blend's vector, where one voice is spoken in by name"
    assert spoken == pytest.approx(style)


def test_one_voice_is_spoken_in_by_its_name_as_it_always_was(tmp_path: Path) -> None:
    kokoro = _Kokoro()

    _voice("af_heart", kokoro).say("One voice.", tmp_path / "one.wav")
    _voice({"af_heart": 3}, kokoro).say("The same voice.", tmp_path / "same.wav")

    assert [voice for _words, voice in kokoro.spoken] == ["af_heart", "af_heart"]
    with wave.open(str(tmp_path / "one.wav"), "rb") as clip:
        assert (clip.getnchannels(), clip.getframerate(), clip.getnframes()) == (1, 24_000, 2400)


def test_a_voice_the_model_has_not_got_is_named_by_the_blend_that_asked_for_it() -> None:
    voice = _voice({"am_onyx": 0.5, "am_nobody": 0.5})

    with pytest.raises(ValueError, match="Voice am_nobody not found in available voices"):
        voice.style()


def test_a_blends_clips_are_kept_by_the_blend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    lines = {"hello": {"text": "Hello there."}}
    kokoro = _Kokoro()

    def clip(name: str | Mapping[str, float]) -> Path:
        return narrate.speak(lines, _voice(name, kokoro))["hello"].file

    blended = clip({"am_onyx": 0.6, "am_michael": 0.4})
    assert clip({"am_michael": 2, "am_onyx": 3}) == blended, "the same blend, spelled another way: spoken once"
    assert len(kokoro.spoken) == 1
    reweighted = clip({"am_onyx": 0.7, "am_michael": 0.3})
    assert reweighted != blended, "a weight changed speaks the line again"
    assert len({blended, reweighted, clip("am_onyx"), clip("am_michael"), clip("af_heart")}) == 5
    assert len(kokoro.spoken) == 5, "each of the five voices spoke the line once"


def test_a_single_voices_clips_are_kept_by_the_key_they_always_were(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The key of a lesson recorded before blends: a clip already in the cache is still the voice's.
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    kokoro = _Kokoro()

    clip = narrate.speak({"hello": {"text": "Hello there."}}, _voice("af_heart", kokoro))["hello"]

    key = hashlib.sha256(b"af_heart|1.0|en-us|Hello there.").hexdigest()[:20]
    assert clip.file == tmp_path / "pageant" / "voice" / f"{key}.wav"
    assert clip.seconds == pytest.approx(2400 / 24_000)
