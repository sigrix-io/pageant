"""A storyboard read, held to its format and said back (``pageant.storyboard``), with nothing but Python.

Its schema and its case table are held to the checker and to a reference implementation in
``test_schemas.py``; here the same table is run through ``storyboard.check``, the check a draft is held to,
with the rules no schema can state (the table's ``beyond``).
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from test_schemas import DOCUMENTS, TABLES, _apply

from pageant import bundle, cli, schema, storyboard
from pageant.storyboard import Card, Footage, Music, Scene, Still, Stock, Storyboard

TABLE, TAKEN = TABLES[schema.STORYBOARD], DOCUMENTS[schema.STORYBOARD]
FULL = TAKEN["a storyboard with every member"]
PAGE = bundle.Page(folder="a-short", slug="a-short", title="A short", summary="One.", body="")


@pytest.mark.parametrize("name", TAKEN)
def test_the_check_takes_what_the_table_takes(name: str) -> None:
    storyboard.check(TAKEN[name])


@pytest.mark.parametrize("case", TABLE["invalid"], ids=lambda case: case["name"])
def test_the_check_refuses_what_the_schema_refuses(case: dict[str, Any]) -> None:
    with pytest.raises(storyboard.Refused) as refused:
        storyboard.check(_apply(TAKEN[case["base"]], case))

    assert len(refused.value.reasons) == 1


@pytest.mark.parametrize("case", TABLE["beyond"], ids=lambda case: case["name"])
def test_the_check_refuses_what_only_a_reader_can(case: dict[str, Any]) -> None:
    document = _apply(TAKEN[case["base"]], case)

    assert schema.problems(document, schema.load(schema.STORYBOARD)) == [], "the schema takes it"
    assert [problem.at for problem in storyboard.rules(document)] == [case["reason"]["at"]]
    with pytest.raises(storyboard.Refused):
        storyboard.check(document)


def test_a_refusal_names_its_scene_by_number_and_line_and_gives_every_reason() -> None:
    document = json.loads(json.dumps(FULL))
    document["scenes"][1]["join"] = "wipe"
    del document["scenes"][2]["card"]["title"]

    with pytest.raises(storyboard.Refused) as refused:
        storyboard.check(document)

    first, second = refused.value.reasons
    assert first.startswith("Scene 2 (“Notebook keeps them on one page.”), /join: must be one of")
    assert second.startswith("Scene 3 (“Try it today.”), /card/title: is missing.")
    assert first in str(refused.value) and second in str(refused.value)


def test_a_document_is_read_and_said_back_as_it_was() -> None:
    board = storyboard.read(FULL)

    assert board.scenes[0].show == Footage("desk.mp4", start=2.5, focus=(0.5, 0.4))
    assert board.scenes[1].show == Still("page.png", focus=(0.5, 0.3))
    assert isinstance(board.scenes[2].show, Card) and board.scenes[2].show.points == ("Write a note", "Add it")
    assert board.scenes[3].show == Stock("typing on a laptop", pick="pexels:123", start=1.5, focus=(0.5, 0.6))
    assert board.picked
    said = storyboard.document(board)
    # What the document left to its default is said back as that.
    assert said["scenes"][2].pop("join") == "cut"
    for scene in said["scenes"][:2]:
        assert scene.pop("silent") is False
    for scene in said["scenes"]:
        assert scene.pop("style") == "caption"
    assert said == FULL


def test_a_storyboard_of_statements_is_read_and_said_back_as_it_was() -> None:
    document = TAKEN["a storyboard of statements"]

    board = storyboard.read(document)

    assert board.music == Music(file="score.mp3", tempo=120, first_beat=0.25) and board.mark_corner == "top-left"
    assert board.scenes[0].style == "statement" and board.scenes[0].beats == 8 and board.scenes[1].seconds == 4
    assert board.scenes[0].line == "Every note on one page.", "the stars are not part of the line"
    assert dataclasses.replace(board.scenes[0], style="caption").line == "Every note on *one page*."
    again = storyboard.document(board)
    storyboard.check(again)
    assert storyboard.read(again) == board


def test_a_member_a_reader_does_not_know_is_passed_over() -> None:
    document = json.loads(json.dumps(FULL))
    for part in (document["music"], document["scenes"][0], document["scenes"][0]["footage"]):
        part["later"] = 1

    assert storyboard.read(document) == storyboard.read(FULL)


def test_the_least_a_document_may_say_is_a_storyboard_with_its_defaults() -> None:
    board = storyboard.read(TAKEN["the least a storyboard may say"])

    assert board.page.folder == board.page.slug == "notebook-short"
    assert board.page.category == "tutorials"
    assert (board.voice, board.speed, board.language, board.music) == ("af_heart", 1.0, "en-us", Music())
    assert board.scenes == (Scene("Notes pile up.", Footage("desk.mp4")),)


def test_a_python_storyboard_is_held_to_the_format_but_for_what_only_python_says() -> None:
    board = Storyboard(
        page=PAGE, scenes=(Scene("One.", Card("One")),), voice={"am_onyx": 1}, pronounce={"io": "eye oh"}
    )
    storyboard.check(storyboard.document(board))

    wrong = dataclasses.replace(board, scenes=(Scene("One.", Card("One"), join="fade"), Scene("", Card("Two"))))
    with pytest.raises(storyboard.Refused, match=r"Scene 2 .*/text"):
        storyboard.check(storyboard.document(wrong))
    with pytest.raises(storyboard.Refused, match="shows nothing"):
        storyboard.check(storyboard.document(dataclasses.replace(board, scenes=(Scene("One.", "a.mp4"),))))  # type: ignore[arg-type]


def test_its_files_are_found_from_its_own_folder(tmp_path: Path) -> None:
    file = tmp_path / "board.json"
    file.write_text(json.dumps({**FULL, "music": {"file": "/music/score.mp3"}}), encoding="utf-8")

    board = storyboard.read_file(file)

    folder = tmp_path.resolve()
    assert board.mark == folder / "site/mark.svg"
    assert board.scenes[0].show == Footage(folder / "desk.mp4", start=2.5, focus=(0.5, 0.4))
    assert isinstance(board.scenes[2].show, Card) and board.scenes[2].show.picture == folder / "wave.svg"
    assert board.music.file == folder / "/music/score.mp3", "an absolute path stays one"


@pytest.mark.parametrize("text", ["{", '{"format": NaN}', "\u00e9"], ids=["cut off", "no number", "no JSON"])
def test_a_file_that_is_no_json_is_refused_by_name(tmp_path: Path, text: str) -> None:
    file = tmp_path / "board.json"
    file.write_text(text, encoding="utf-8")

    with pytest.raises(storyboard.Refused, match=r"board\.json is not a JSON document"):
        storyboard.read_file(file)


def test_the_example_storyboard_is_one_the_format_takes_and_its_files_are_there(tmp_path: Path) -> None:
    target = tmp_path / "notebook"
    assert cli.main(["example", str(target)]) == 0
    board = cli.load(target / "short.py").STORYBOARD
    storyboard.check(storyboard.document(board))

    found = board.within(target)
    files = [scene.show.file for scene in found.scenes if isinstance(scene.show, Still)]
    assert files and all(Path(file).is_file() for file in [*files, found.mark])
    assert {scene.join for scene in board.scenes} == {"cut", "fade"}
    assert {scene.silent for scene in board.scenes} == {True, False}
    assert {scene.shade for scene in board.scenes if scene.style == "statement"} == {None, "graded"}
