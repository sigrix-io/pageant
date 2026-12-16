"""The faces the wheel carries (``pageant.typeface``): small, licensed, and handed to a document under Pageant's names."""

from __future__ import annotations

import json
import re

from pageant import typeface


def test_the_wheel_carries_both_faces_under_a_megabyte_with_their_licences() -> None:
    sizes = {file: (typeface.FONTS / file).stat().st_size for file, _ in typeface.FACES.values()}

    assert all(size > 10_000 for size in sizes.values())
    assert sum(sizes.values()) < 1_000_000
    for licence in ("Inter-OFL.txt", "JetBrainsMono-OFL.txt"):
        assert "SIL Open Font License, Version 1.1" in (typeface.FONTS / licence).read_text(encoding="utf-8")
    notice = (typeface.FONTS.parent.parent.parent / "NOTICE").read_text(encoding="utf-8")
    assert "Inter" in notice and "JetBrains Mono" in notice


def test_the_script_adds_each_family_by_its_bytes_and_asks_for_nothing_by_address() -> None:
    script = typeface.script()
    faces = json.loads(re.search(r"const faces = (.*);\n", script).group(1))  # type: ignore[union-attr]

    assert set(faces) == {typeface.SANS, typeface.MONO} == {"Pageant Sans", "Pageant Mono"}
    assert "new FontFace(family, bytes.buffer" in script
    assert "url(" not in script and "fetch(" not in script
