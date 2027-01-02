"""The part of a vertical video that is clear of what each player lays over it, as data.

YouTube Shorts, Instagram Reels and TikTok each draw their own titles, buttons and progress bar over a
1080x1920 picture. An ``Inset`` is how much of each edge one of them covers, in the picture's pixels, with
the page that says so and the day it was read there; ``CLEAR`` is what none of them covers, which is where a
storyboard's large lines and its mark are drawn (``short.py``).

An inset whose ``read`` is empty has not been held to its source yet: its numbers are the widest margin
known for that player, and are to be read on the page it names.

Standard library only.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Box:
    """A rectangle of a picture, in its pixels."""

    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height


@dataclass(frozen=True)
class Inset:
    """What one player covers of a picture's edges, in pixels of a 1080x1920 one."""

    player: str
    top: int
    right: int
    bottom: int
    left: int
    #: The page the numbers are on.
    source: str
    #: The day they were read there, as ``2027-01-02``, or empty where nobody has yet.
    read: str = ""


#: The picture the insets are of.
UPRIGHT = (1080, 1920)
INSETS = (
    Inset("YouTube Shorts", 288, 192, 672, 48, "Google Ads Help, the safe area of a vertical video ad"),
    Inset("Instagram Reels", 269, 65, 672, 65, "Meta Business Help Center, safe zones for ads in Reels"),
    Inset("TikTok", 260, 140, 484, 60, "TikTok Business Help Center, the safe zone of an in-feed ad"),
)


def clear(insets: Sequence[Inset] = INSETS, size: tuple[int, int] = UPRIGHT) -> Box:
    """What none of ``insets`` covers of a picture of ``size``."""

    left, top = max(inset.left for inset in insets), max(inset.top for inset in insets)
    right, bottom = max(inset.right for inset in insets), max(inset.bottom for inset in insets)
    return Box(left, top, size[0] - left - right, size[1] - top - bottom)


CLEAR = clear()

__all__ = ["CLEAR", "INSETS", "UPRIGHT", "Box", "Inset", "clear"]
