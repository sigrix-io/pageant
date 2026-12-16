"""The rules a recorded lesson's times keep (``pageant.timeline``): its captions, its chapters, and the MP4's markers.

Moved from sigrix-io/bailey's ``tests/test_lessons.py`` with the module, and the times they pin are
the ones they pinned there. Chapters follow YouTube's rules, since a video that breaks them shows
none: the first starts at 0:00, and none is shorter than ten seconds.
"""

from __future__ import annotations

import pytest

from pageant import timeline


def test_a_time_is_written_as_webvtt_writes_it_and_as_a_description_gives_it() -> None:
    assert timeline.vtt_time(0) == "00:00:00.000"
    assert timeline.vtt_time(79.6034) == "00:01:19.603"
    assert timeline.vtt_time(3725.5) == "01:02:05.500"
    assert timeline.vtt_time(-0.2) == "00:00:00.000"
    assert timeline.clock_time(0) == "0:00"
    assert timeline.clock_time(79.6) == "1:19"
    assert timeline.clock_time(3725) == "1:02:05"


def test_captions_are_numbered_in_the_order_they_start() -> None:
    on_screen = timeline.Cue(5.73, 14.28, "It has three places: Chat, Assistants and Settings.")
    over_the_card = timeline.Cue(0.76, 3.54, "Bailey, lesson one: your first solution.")

    assert timeline.webvtt([on_screen, over_the_card]) == (
        "WEBVTT\n\n"
        "1\n00:00:00.760 --> 00:00:03.540\nBailey, lesson one: your first solution.\n\n"
        "2\n00:00:05.730 --> 00:00:14.280\nIt has three places: Chat, Assistants and Settings.\n"
    )


def test_chapters_start_at_zero_and_a_short_one_runs_into_the_one_before() -> None:
    Mark, Cue = timeline.Mark, timeline.Cue
    marks = [
        Mark(4.6, "Finding your way"),
        Mark(19.6, "Choose your AI"),
        Mark(38.3, "Install a solution"),
        Mark(79.3, "A moment"),
        Mark(84.0, "Give it a job"),
        Mark(128.0, "Next lessons"),
    ]

    assert timeline.chapters(marks, 133.0) == [
        Cue(0.0, 19.6, "Finding your way"),
        Cue(19.6, 38.3, "Choose your AI"),
        Cue(38.3, 84.0, "Install a solution"),
        Cue(84.0, 133.0, "Give it a job"),
    ]


def test_a_first_chapter_too_short_gives_way_to_the_next() -> None:
    Mark, Cue = timeline.Mark, timeline.Cue
    marks = [Mark(0.5, "The title card"), Mark(6.0, "Finding your way"), Mark(30.0, "Choose your AI")]

    assert timeline.chapters(marks, 60.0) == [Cue(0.0, 30.0, "Finding your way"), Cue(30.0, 60.0, "Choose your AI")]
    assert timeline.chapters([], 60.0) == []


def test_the_chapters_go_into_a_description_and_into_the_mp4() -> None:
    parts = timeline.chapters([timeline.Mark(4.6, "Finding your way"), timeline.Mark(19.6, "Choose your AI")], 79.0)

    assert timeline.youtube_chapters(parts) == "0:00 Finding your way\n0:19 Choose your AI\n"
    metadata = timeline.ffmetadata("Lesson 1: a=b; #1 \\ more", parts)
    # "=", ";", "#" and a backslash are ffmpeg's syntax, so a title carrying one escapes it.
    assert metadata.startswith(";FFMETADATA1\ntitle=Lesson 1: a\\=b\\; \\#1 \\\\ more\n")
    assert "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=19600\ntitle=Finding your way\n" in metadata
    assert "[CHAPTER]\nTIMEBASE=1/1000\nSTART=19600\nEND=79000\ntitle=Choose your AI\n" in metadata


#: A spoken line and the cues it is cut into (a new line is a cue's second line). Sigrix basics' longest line,
#: the 122-character one, is among them: at its sentence's end first, then each piece at its commas or middle.
CUTS = [
    (
        "Prompts and skills are building blocks. Each one sells on its own.",
        ["Prompts and skills are building\nblocks. Each one sells on its own."],
    ),
    (
        "Sigrix is a marketplace for AI work: prompts, assistants, agents and more. You list what you built, and buyers pay for it.",
        [
            "Sigrix is a marketplace for AI work:\nprompts, assistants, agents and more.",
            "You list what you built,\nand buyers pay for it.",
        ],
    ),
    (
        "Payouts come through Stripe. This page shows what's available, what's still clearing, and what's been paid out.",
        [
            "Payouts come through Stripe.",
            "This page shows what's available, what's\nstill clearing, and what's been paid out.",
        ],
    ),
    (
        "To recap: you keep most of every sale, a listing takes a few minutes, a person checks it, and Stripe pays you.",
        [
            "To recap: you keep most of every\nsale, a listing takes a few minutes,",
            "a person checks it, and Stripe pays you.",
        ],
    ),
    ("Give it a title.", ["Give it a title."]),
    ("", []),
    # No punctuation: the middle, and not after "of" where the next gap is as good.
    (
        "aaaaa bbbbb ccccc ddddd eeeee fffff ggggg hhhhh of iiiii jjjjj kkkkk lllll mmmmm nnnnn ooooo ppppp qqqqq",
        [
            "aaaaa bbbbb ccccc ddddd\neeeee fffff ggggg hhhhh",
            "of iiiii jjjjj kkkkk lllll\nmmmmm nnnnn ooooo ppppp qqqqq",
        ],
    ),
    # "e.g." is no sentence's end.
    (
        "Pick a tool, e.g. a prompt or a skill from the list, then press the button that says add to cart now.",
        ["Pick a tool, e.g. a prompt\nor a skill from the list,", "then press the button\nthat says add to cart now."],
    ),
]


@pytest.mark.parametrize(("line", "cues"), CUTS)
def test_a_line_is_cut_to_cues_of_two_lines_of_42(line: str, cues: list[str]) -> None:
    assert timeline.cut(line) == cues
    for cue in cues:
        shown = cue.split("\n")
        assert len(shown) <= timeline.LINES
        assert all(len(row) <= timeline.LINE_LENGTH for row in shown)
    assert " ".join(cue.replace("\n", " ") for cue in cues) == " ".join(line.split())


def test_a_word_longer_than_a_line_is_kept_whole() -> None:
    long = "x" * 60
    assert timeline.cut(long) == [long]
    assert " ".join(timeline.cut(f"see {long} for the details of how it all works")).replace("\n", " ").count(long) == 1


def _spoken(text: str, start: float, per_word: float = 0.4) -> timeline.Cue:
    words = tuple(
        (word, start + 1 + index * per_word, start + 1 + (index + 1) * per_word)
        for index, word in enumerate(text.split())
    )
    return timeline.Cue(start, words[-1][2] + 5, text, words)


def test_each_cue_starts_as_its_first_word_is_said_and_ends_as_the_next_starts() -> None:
    text = "Payouts come through Stripe. This page shows what's available, what's still clearing, and what's been paid out."
    cue = _spoken(text, 10.0)
    first, second = timeline.phrases(cue)

    assert first.start == 10.0
    assert second.start == cue.words[4][1] == pytest.approx(12.6)
    assert first.end == second.start
    # The last stops a breath after its last word, not where the caption's hold ended.
    assert second.end == pytest.approx(cue.words[-1][2] + timeline.BREATH)
    assert second.end < cue.end


def test_a_cue_ends_no_later_than_the_line_does() -> None:
    cue = timeline.Cue(0.0, 2.0, "A short one.", (("A", 0.0, 0.5), ("short", 0.5, 1.0), ("one.", 1.0, 1.9)))
    assert timeline.phrases(cue) == [timeline.Cue(0.0, 2.0, "A short one.")]


def test_a_line_with_no_word_times_shares_its_time_by_characters() -> None:
    text = "Payouts come through Stripe. This page shows what's available, what's still clearing, and what's been paid out."
    first, second = timeline.phrases(timeline.Cue(5.0, 15.0, text))

    assert (first.start, second.end) == (5.0, 15.0)
    assert first.end == second.start
    assert first.end - first.start == pytest.approx(
        10.0 * len("Payouts come through Stripe.") / (len(text) - 1), abs=0.1
    )


def test_a_line_that_fits_with_no_times_is_unchanged() -> None:
    assert timeline.phrases(timeline.Cue(1.0, 4.0, "Create the draft.")) == [
        timeline.Cue(1.0, 4.0, "Create the draft.")
    ]


def test_a_cut_cue_is_written_as_webvtt_with_its_two_lines() -> None:
    parts = timeline.phrases(timeline.Cue(0.0, 6.0, CUTS[1][0]))
    written = timeline.webvtt(parts)

    assert "Sigrix is a marketplace for AI work:\nprompts, assistants, agents and more.\n" in written
    assert written.count("-->") == 2
