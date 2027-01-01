"""Pageant's example storyboard: Notebook in five scenes, a vertical video made from files and no footage.

    pageant example notebook
    pageant short notebook/short.py

Its cards are drawn by Pageant, and its picture, ``notebook.png``, is the page in ``site/`` on a phone's
screen, 390x694 at 3, with three notes added. A clip of your own is ``Footage("clip.mp4", start=2)``. Every
file is found from this one's folder, and its page is in ``pages.py``, beside it.
"""

from __future__ import annotations

import pages

from pageant.storyboard import Card, Scene, Still, Storyboard

STORYBOARD = Storyboard(
    page=pages.NOTEBOOK_SHORT,
    mark="site/mark.svg",
    scenes=(
        Scene(
            "This is Notebook, a page for your notes.", Card("Notebook", kicker="One page", sub="Every note you keep")
        ),
        Scene("The newest note is always at the top.", Still("notebook.png", focus=(0.5, 0.35)), join="fade"),
        Scene("And the count tells you how many you have.", Still("notebook.png", focus=(0.85, 0.06))),
        # Shown and not spoken: its scene lasts as long as the line takes to read.
        Scene(
            "Three steps, and nothing to set up.",
            Card("How it works", points=("Write a note", "Add it", "Find it on top")),
            silent=True,
        ),
        Scene(
            "Start your own video from this one.",
            Card("Your turn", sub="pageant example, then pageant short", mark=False),
            join="fade",
        ),
    ),
)
