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
import shutil
import subprocess
import wave
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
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


class _Timing:
    def __init__(self, phoneme: str, start: float, end: float) -> None:
        self.phoneme, self.start, self.end = phoneme, start, end


class _Kokoro:
    """What a voice asks of Kokoro: a voice's style vector by name, and a line spoken in a voice, named or a
    vector, with each phoneme's time: here each letter is a phoneme of 0.05 s, and a space one of 0.02 s,
    unless the stand-in is a model file that reports no durations (``timings=False``)."""

    def __init__(self, timings: bool = True) -> None:
        self.spoken: list[tuple[str, Any]] = []
        self.asked: list[tuple[float, str]] = []
        self.timings = timings

    def get_voice_style(self, name: str) -> np.ndarray:
        return STYLES[name]  # a KeyError for a voice the model has not, as its file gives

    def create_timed(self, words: str, voice: Any, speed: float, lang: str) -> tuple[np.ndarray, int, list[_Timing]]:
        self.spoken.append((words, voice))
        self.asked.append((speed, lang))
        found, at = [], 0.0
        for char in words:
            length = 0.02 if char == " " else 0.05
            found.append(_Timing(char, at, at + length))
            at += length
        return np.sin(np.linspace(0, 200, _samples(words), dtype=np.float32)), 24_000, found if self.timings else []


def _samples(words: str) -> int:
    """How many samples the stand-in's clip of ``words`` holds: as long as its phonemes take."""
    return round(sum(0.02 if char == " " else 0.05 for char in words) * 24_000)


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


def test_a_blend_speaks_in_the_weighted_mean_of_its_voices_style_vectors(tmp_path: Path) -> None:
    kokoro = _Kokoro()
    voice = _voice({"am_onyx": 60, "am_michael": 40}, kokoro)

    style = voice.style()

    assert style.dtype == np.float32
    assert style.shape == STYLES["am_onyx"].shape, "a style vector of the shape the model takes"
    assert style == pytest.approx(np.full((5, 1, 4), 0.6 * 1.0 + 0.4 * 3.0))

    voice.say("A line in two voices.", tmp_path / "two.wav")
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
        assert (clip.getnchannels(), clip.getframerate(), clip.getnframes()) == (1, 24_000, _samples("One voice."))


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


def test_a_clip_is_kept_by_its_model_file_and_one_the_old_file_spoke_is_not_played(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    folder = tmp_path / "pageant" / "voice"
    folder.mkdir(parents=True)
    # What the int8 file of model-files-v1.0 left in the cache: its key held no model.
    old = folder / (hashlib.sha256(b"af_heart|1.0|en-us|Hello there.").hexdigest()[:20] + ".wav")
    old.write_bytes(b"a clip the old model file spoke")
    kokoro = _Kokoro()

    clip = narrate.speak({"hello": {"text": "Hello there."}}, _voice("af_heart", kokoro))["hello"]

    assert len(kokoro.spoken) == 1, "the line was spoken again by the pinned file"
    key = hashlib.sha256(f"{narrate.DIGESTS[narrate.MODEL][:16]}|af_heart|1.0|en-us|Hello there.".encode()).hexdigest()
    assert clip.file == folder / f"{key[:20]}.wav" != old
    assert clip.seconds == pytest.approx(_samples("Hello there.") / 24_000)
    # Spoken once: a second lesson that says it plays the kept clip, words and all.
    again = narrate.speak({"hello": {"text": "Hello there."}}, _voice("af_heart", kokoro))["hello"]
    assert len(kokoro.spoken) == 1 and again == clip


def test_the_pin_is_the_half_precision_file_of_v1_1() -> None:
    assert narrate.RELEASE.endswith("/model-files-v1.1/")
    assert narrate.MODEL == "kokoro-v1.0.fp16.onnx"
    assert narrate.DIGESTS[narrate.MODEL] == "f3a290d384fbb27966d462905c71a46cef9e5fd00516b40df32a0b4afe77ac96"


def test_each_written_word_takes_the_time_of_the_words_said_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line with a ``spoken`` form and a respelled word, timed word for written word."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    kokoro = _Kokoro()
    lines = {
        "price": {
            "text": "Sigrix keeps $7.20 of $9 at sigrix.io.",
            "spoken": "Sigrix keeps seven dollars twenty of nine dollars at sigrix dot io.",
        }
    }

    clip = narrate.speak(lines, _voice("af_heart", kokoro), {"Sigrix": "Sigricks"})["price"]

    [(said, _)] = kokoro.spoken
    assert said == "Sigricks keeps seven dollars twenty of nine dollars at sigrix dot io."
    assert [w.text for w in clip.words] == lines["price"]["text"].split()
    assert clip.timed
    # The stand-in says each letter in 0.05 s and each space in 0.02 s, so every word's time is known.
    starts = {}
    at = 0.0
    for word in said.split():
        starts[word] = at
        at += 0.05 * len(word) + 0.02
    by = {w.text: w for w in clip.words}
    assert by["Sigrix"].start == pytest.approx(0.0)
    assert by["$7.20"].start == pytest.approx(starts["seven"])
    assert by["$7.20"].end == pytest.approx(starts["twenty"] + 0.05 * 6)
    assert by["$9"].start == pytest.approx(starts["nine"])
    assert by["sigrix.io."].start == pytest.approx(starts["sigrix"])
    assert by["sigrix.io."].end == pytest.approx(clip.words[-1].end)
    assert all(a.end <= b.start + 1e-9 for a, b in zip(clip.words, clip.words[1:], strict=False))
    assert all(0 <= w.start < w.end <= clip.seconds + 1e-9 for w in clip.words)
    assert clip.at("of $9") == pytest.approx(starts["of"])
    with pytest.raises(ValueError, match="does not say"):
        clip.at("a refund")


def test_a_voice_that_reports_no_times_shares_the_line_by_its_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))

    clip = narrate.speak({"a": {"text": "One two three."}}, _voice("af_heart", _Kokoro(timings=False)))["a"]

    assert not clip.timed
    assert [w.text for w in clip.words] == ["One", "two", "three."]
    assert clip.words[0].start == 0.0 and clip.words[-1].end == pytest.approx(clip.seconds)
    assert clip.words[0].end == pytest.approx(clip.words[1].start)


def test_a_line_whose_two_forms_cannot_be_matched_stops_before_anything_is_spoken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    kokoro = _Kokoro()
    lines = {"fine": {"text": "Fine."}, "odd": {"text": "Keep eighty percent.", "spoken": "Keep eighty."}}

    with pytest.raises(ValueError, match="'odd' cannot be timed.*percent"):
        narrate.speak(lines, _voice("af_heart", kokoro))
    assert kokoro.spoken == []


@pytest.mark.parametrize(
    ("written", "said", "spans"),
    [
        ("a b c", "a b c", [(0, 1), (1, 2), (2, 3)]),
        ("visit sigrix.io now", "visit sigrix dot io now", [(0, 1), (1, 4), (4, 5)]),
        ("$7.20 of $9", "seven dollars twenty of nine dollars", [(0, 3), (3, 4), (4, 6)]),
        ("That's it.", "Well, that's it.", [(0, 2), (2, 3)]),
        ("from it with pageant", "from it, with pageant", [(0, 1), (1, 2), (2, 3), (3, 4)]),
        ("one two three", "uno", [(0, 1), (0, 1), (0, 1)]),
    ],
    ids=[
        "same",
        "a word said in three",
        "numbers said in words",
        "a word added first",
        "punctuation",
        "more written than said",
    ],
)
def test_align(written: str, said: str, spans: list[tuple[int, int]]) -> None:
    assert narrate.align(written.split(), said.split()) == spans


def test_words_the_voice_runs_together_split_its_group_at_its_own_phonemes() -> None:
    # "top of the list": the voice says "of the" as one group, "ʌvðə", as Kokoro does.
    phonemes = [("t", 0.0, 0.1), ("ɑ", 0.1, 0.2), ("p", 0.2, 0.3), (" ", 0.3, 0.35)]
    phonemes += [("ʌ", 0.35, 0.4), ("v", 0.4, 0.5), ("ð", 0.5, 0.55), ("ə", 0.55, 0.6), (" ", 0.6, 0.65)]
    phonemes += [("l", 0.65, 0.7), ("ɪ", 0.7, 0.8), ("s", 0.8, 0.9), ("t", 0.9, 1.0), (".", 1.0, 1.1)]

    times, timed = narrate.spoken_word_times(["top", "of", "the", "list."], phonemes, 1.2, [3, 2, 2, 4])

    assert timed, "every time is still one of the voice's phoneme boundaries"
    assert [t for pair in times for t in pair] == pytest.approx([0.0, 0.3, 0.35, 0.5, 0.5, 0.6, 0.65, 1.0])


def test_more_groups_than_words_shares_the_line_by_phonemes() -> None:
    phonemes = [("a", 0.0, 0.1), (" ", 0.1, 0.2), ("b", 0.2, 0.3), (" ", 0.3, 0.4), ("c", 0.4, 0.5)]

    times, timed = narrate.spoken_word_times(["ab"], phonemes, 0.6, [2])

    assert not timed
    assert [t for pair in times for t in pair] == pytest.approx([0.0, 0.5])


class _Speaker:
    """Another engine's voice, as a product brings one: a tone a tenth of a second a letter, each word timed."""

    def __init__(self) -> None:
        self.said: list[tuple[str, float]] = []

    def identity(self, speed: float) -> str:
        return f"tone|{speed}"

    def say(self, words: str, path: Path, speed: float) -> narrate.Said:
        self.said.append((words, speed))
        times, at = [], 0.0
        for word in words.split():
            times.append((word, at, at + 0.1 * len(word) / speed))
            at += 0.1 * (len(word) + 1) / speed
        _wav(path, at, 24_000)
        return narrate.Said(tuple(times), True)


def _wav(path: Path, seconds: float, rate: int, channels: int = 1) -> None:
    t = np.arange(round(seconds * rate)) / rate
    tone = (np.sin(2 * np.pi * 220 * t) * 0.3 * 32767).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(np.repeat(tone, channels).tobytes())


class _Unloadable(_Kokoro):
    def create_timed(self, *args: Any, **options: Any) -> Any:
        raise AssertionError("Kokoro was asked to speak")


def test_a_lines_speed_and_the_lessons_reach_the_voice_and_each_names_its_own_clip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    kokoro = _Kokoro()
    voice = narrate.Voice("af_heart", lang="en-gb")
    voice._kokoro = kokoro
    lines = {"a": {"text": "Same words."}, "b": {"text": "Same words.", "speed": 1.3}}

    clips = narrate.speak(lines, voice, speed=1.1)

    assert kokoro.asked == [(1.1, "en-gb"), (1.3, "en-gb")]
    assert clips["a"].file != clips["b"].file, "a clip is named by its speed"
    assert clips["a"].file.stem == narrate.clip_name(voice, "Same words.", 1.1)
    with pytest.raises(ValueError, match=r"The line 'b'\'s speed is from 0.5 to 2"):
        narrate.speak({"b": {"text": "Too fast.", "speed": 3}}, voice)


def test_a_line_given_a_file_plays_it_and_its_words_share_its_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    take = tmp_path / "hook.wav"
    _wav(take, 2.0, 48_000, channels=2)  # a person's take: any rate, any channels, 16-bit

    clip = narrate.speak(
        {"hook": {"text": "Hello, I am Bailey.", "file": str(take)}}, _voice("af_heart", _Unloadable())
    )["hook"]

    assert clip.file == take and clip.seconds == pytest.approx(2.0)
    assert not clip.timed, "its words share its time"
    assert [w.text for w in clip.words] == ["Hello,", "I", "am", "Bailey."]
    assert [w.start for w in clip.words] == pytest.approx([0.0, 2 * 5 / 14, 2 * 6 / 14, 2 * 8 / 14]), "by their letters"
    assert clip.words[-1].end == pytest.approx(2.0)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="a take that is not 16-bit WAV is converted by ffmpeg")
def test_a_take_in_another_format_is_converted_once_into_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    take = tmp_path / "hook.flac"
    _wav(tmp_path / "source.wav", 1.5, 44_100)
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "source.wav"), str(take)], check=True)  # noqa: S603, S607

    clip = narrate.speak({"hook": {"text": "Hello.", "file": str(take)}}, _voice("af_heart", _Unloadable()))["hook"]

    assert clip.file.parent == tmp_path / "cache" / "pageant" / "takes"
    assert clip.seconds == pytest.approx(1.5, abs=0.01)


def test_another_engines_voice_speaks_a_lesson_by_the_protocol_and_names_its_clips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    speaker = _Speaker()
    assert isinstance(speaker, narrate.Speaker)
    lines = {"a": {"text": "Visit sigrix.io now.", "spoken": "Visit sigrix dot io now."}}

    clip = narrate.speak(lines, speaker, speed=2.0)["a"]
    again = narrate.speak(lines, speaker, speed=2.0)["a"]

    assert speaker.said == [("Visit sigrix dot io now.", 2.0)], "spoken once, then played from the cache"
    assert clip.file.stem == narrate.clip_name(speaker, "Visit sigrix dot io now.", 2.0) == again.file.stem
    assert clip.timed and [w.text for w in clip.words] == ["Visit", "sigrix.io", "now."]
    assert clip.words[1].start == pytest.approx(0.3) and clip.words[1].end == pytest.approx(0.95)


def test_a_voice_that_answers_other_words_than_it_was_given_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))

    class Short(_Speaker):
        def say(self, words: str, path: Path, speed: float) -> narrate.Said:
            said = super().say(words, path, speed)
            return narrate.Said(said.words[:-1], True)

    with pytest.raises(ValueError, match="answered 1 words for the 2"):
        narrate.speak({"a": {"text": "Two words."}}, Short())


@pytest.mark.parametrize(
    ("language", "tag"),
    [
        ("en-us", "eng"),
        ("en-gb", "eng"),
        ("fr-fr", "fra"),
        ("es", "spa"),
        ("pt-br", "por"),
        ("cmn", "zho"),
        ("xx", "und"),
    ],
)
def test_the_audio_tracks_tag_follows_the_lessons_language(language: str, tag: str) -> None:
    assert narrate.track_language(language) == tag


def test_the_narrate_command_writes_each_voices_reading_of_a_line_side_by_side(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    kokoro = _Kokoro()
    kokoro.tokenizer = SimpleNamespace(phonemize=lambda words, lang: words.lower())  # type: ignore[attr-defined]
    monkeypatch.setattr(narrate.Voice, "kokoro", lambda self: kokoro)
    out = tmp_path / "line.wav"

    assert (
        narrate.main(["A line.", "--voice", "af_heart", "--voice", "am_onyx", "--out", str(out), "--speed", "1.2"]) == 0
    )

    assert [voice for _, voice in kokoro.spoken] == ["af_heart", "am_onyx"]
    assert kokoro.asked == [(1.2, "en-us")] * 2
    assert (tmp_path / "line.af_heart.wav").is_file() and (tmp_path / "line.am_onyx.wav").is_file()
    printed = capsys.readouterr().out
    assert "line.af_heart.wav: af_heart" in printed and "line.am_onyx.wav: am_onyx" in printed
    assert narrate.readings(out, ["af_heart"]) == [out], "one voice writes where it is told"
