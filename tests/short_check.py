"""What a rendered storyboard's video is, read from the video itself and held to its report.

    python tests/short_check.py notebook/out/notebook-short

CI's record job runs it on the example storyboard, and ``test_short.py`` on a storyboard of its own. It
needs ffmpeg and nothing but Python, and answers what it found wrong:

- the video is 1080x1920, H.264 at 60 frames a second, tagged BT.709 in TV range;
- it is as long as its lines, to the frame: each scene is its line, with 0.25 s before it and 0.45 s
  after, or what a silent one takes to read, rounded up to a whole frame, and the video is their sum;
- each scene changes where its line starts: at a cut the picture above the captions changes in that frame
  and in none of the five on either side as much, and at a fade it starts to there and is another half a
  second on; and the caption changes in that frame.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

#: The size the frames are compared at, and the rows of it above the captions and through them.
WIDTH, HEIGHT = 108, 192
ABOVE, CAPTION = range(0, 118), range(128, 150)
TAGS = {
    "codec_name": "h264", "width": 1080, "height": 1920, "r_frame_rate": "60/1", "color_space": "bt709",
    "color_primaries": "bt709", "color_transfer": "bt709", "color_range": "tv",
}  # fmt: skip


def frames(video: Path, *arguments: str) -> list[bytes]:
    """Each of the video's frames in grey, small."""

    command = ["ffmpeg", "-v", "error", "-i", str(video), *arguments, "-vf", f"scale={WIDTH}:{HEIGHT}:flags=area"]
    done = subprocess.run([*command, "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True)  # noqa: S603, S607
    size = WIDTH * HEIGHT
    return [done.stdout[at : at + size] for at in range(0, len(done.stdout), size)]


def differs(one: bytes, other: bytes, rows: range) -> float:
    """How far apart two frames are over ``rows``, as the mean difference of a pixel."""

    a, b = one[rows.start * WIDTH : rows.stop * WIDTH], other[rows.start * WIDTH : rows.stop * WIDTH]
    return sum(abs(x - y) for x, y in zip(a, b, strict=True)) / len(a)


def problems(folder: Path) -> list[str]:
    video = folder / "video.mp4"
    scenes: list[dict[str, Any]] = json.loads((folder / "report.json").read_text(encoding="utf-8"))["scenes"]
    found = []
    probe = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream", "-of", "json", str(video)]
    stream = json.loads(subprocess.run(probe, capture_output=True, check=True).stdout)["streams"][0]  # noqa: S603
    found += [f"{name} is {stream.get(name)}, not {held}" for name, held in TAGS.items() if stream.get(name) != held]

    shot = frames(video)
    at = 0
    for number, scene in enumerate(scenes, start=1):
        line = scene["line"]
        seconds = max(2.4, len(scene["text"]) * 0.06) if line is None else 0.25 + line + 0.45
        # A millisecond's grace: the report's figure for a line is rounded.
        lasts = {math.ceil((seconds + slip) * 60) for slip in (-0.0005, 0.0005)}
        if scene["frame"] != at or scene["frames"] not in lasts:
            found.append(f"scene {number} is {scene['frames']} frames from {scene['frame']}, not {lasts} from {at}")
        at += scene["frames"]
    if len(shot) != at:
        found.append(f"the video has {len(shot)} frames, and its scenes {at}")
        return found

    for number, scene in enumerate(scenes[1:], start=2):
        start = scene["frame"]
        near = [frame for frame in range(start - 5, start + 6) if frame != start]
        caption = differs(shot[start - 1], shot[start], CAPTION)
        if caption < 1 or caption < 3 * max(differs(shot[frame - 1], shot[frame], CAPTION) for frame in near):
            found.append(f"scene {number}'s caption does not change at frame {start} ({caption:.2f})")
        if scene["join"] == "cut":
            cut = differs(shot[start - 1], shot[start], ABOVE)
            around = max(differs(shot[frame - 1], shot[frame], ABOVE) for frame in near)
            if cut < 1 or cut < 3 * around:
                found.append(f"scene {number} does not cut at frame {start} ({cut:.2f}, and {around:.2f} near it)")
        else:
            over = differs(shot[start - 1], shot[start + 30], ABOVE)
            before = differs(shot[start - 5], shot[start], ABOVE)
            into = differs(shot[start], shot[start + 5], ABOVE)
            if over < 1 or into < 2 * before:
                found.append(f"scene {number} does not fade from frame {start} ({before:.2f}, {into:.2f}, {over:.2f})")
    return found


if __name__ == "__main__":
    wrong = problems(Path(sys.argv[1]))
    sys.stdout.write("\n".join(wrong or ["The video is as long as its lines, and changes where they start."]) + "\n")
    sys.exit(bool(wrong))
