"""What a rendered storyboard's video is, read from the video itself and held to its report.

    python tests/short_check.py notebook/out/notebook-short

CI's record job runs it on the example storyboard, and ``test_short.py`` on a storyboard of its own. It
needs ffmpeg and nothing but Python, and answers what it found wrong:

- the video is 1080x1920, H.264 at 60 frames a second, tagged BT.709 in TV range;
- it is as long as its lines, to the frame: each scene is its line, with 0.25 s before it and 0.45 s
  after, or what a silent one takes to read, rounded up to a whole frame, and the video is their sum;
- where the music has a beat (the report's ``beat``), a scene whose line is shown and not spoken starts on one
  and ends on one, the first by which its line has been up for as long as it takes to read, or for as long as
  the scene was given; a spoken scene before it runs on to that beat;
- each scene changes where its line starts: at a cut the picture above the captions changes in that frame
  and in none of the five on either side as much, and at a fade it starts to there and is another half a
  second on; and the caption changes in that frame, or a line in large comes up in the eight from it.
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
#: The rows above those a line in large is in, and those through it.
CLEAR_OF, LARGE = range(0, 56), range(60, 94)
#: The frames a line in large comes up over.
RISE = 8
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
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    scenes: list[dict[str, Any]] = report["scenes"]
    beat = report["beat"]
    found = []
    probe = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream", "-of", "json", str(video)]
    stream = json.loads(subprocess.run(probe, capture_output=True, check=True).stdout)["streams"][0]  # noqa: S603
    found += [f"{name} is {stream.get(name)}, not {held}" for name, held in TAGS.items() if stream.get(name) != held]

    shot = frames(video)
    at = 0
    for number, scene in enumerate(scenes, start=1):
        line = scene["line"]
        seconds = 0.0 if line is None else 0.25 + line + 0.45
        if line is None:
            seconds = max(2.4, len(scene["text"]) * 0.06) + (RISE / 60 if scene["style"] == "statement" else 0)
            seconds = max(seconds, scene["seconds"] or 0, (scene["beats"] or 0) * beat["seconds"] if beat else 0)
        # A millisecond's grace: the report's figure for a line is rounded.
        lasts = {math.ceil((seconds + slip) * 60) for slip in (-0.0005, 0.0005)}
        if beat and (line is None or (number < len(scenes) and scenes[number]["line"] is None)):
            # A frame's grace: a beat may be between two frames.
            beats = (math.floor((beat["first"] + n * beat["seconds"]) * 60 + 0.5) for n in range(-999, 9999))
            lasts = {next(frame for frame in beats if frame - at >= seconds * 60 - 1) - at}
        if scene["frame"] != at or scene["frames"] not in lasts:
            found.append(f"scene {number} is {scene['frames']} frames from {scene['frame']}, not {lasts} from {at}")
        at += scene["frames"]
    if len(shot) != at:
        found.append(f"the video has {len(shot)} frames, and its scenes {at}")
        return found

    for number, scene in enumerate(scenes[1:], start=2):
        start = scene["frame"]
        near = [frame for frame in range(start - 5, start + 6) if frame != start]
        above = ABOVE
        if "statement" in (scene["style"], scenes[number - 2]["style"]):
            above = CLEAR_OF
        caption = differs(shot[start - 1], shot[start], CAPTION)
        if scene["style"] == "statement":
            up = differs(shot[start], shot[start + RISE], LARGE)
            if up < 1:
                found.append(f"scene {number}'s line does not come up from frame {start} ({up:.2f})")
        elif caption < 1 or caption < 3 * max(differs(shot[frame - 1], shot[frame], CAPTION) for frame in near):
            found.append(f"scene {number}'s caption does not change at frame {start} ({caption:.2f})")
        if scene["join"] == "cut":
            cut = differs(shot[start - 1], shot[start], above)
            around = max(differs(shot[frame - 1], shot[frame], above) for frame in near)
            if cut < 1 or cut < 3 * around:
                found.append(f"scene {number} does not cut at frame {start} ({cut:.2f}, and {around:.2f} near it)")
        else:
            over = differs(shot[start - 1], shot[start + 30], above)
            before = differs(shot[start - 5], shot[start], above)
            into = differs(shot[start], shot[start + 5], above)
            if over < 1 or into < 2 * before:
                found.append(f"scene {number} does not fade from frame {start} ({before:.2f}, {into:.2f}, {over:.2f})")
    return found


if __name__ == "__main__":
    wrong = problems(Path(sys.argv[1]))
    sys.stdout.write("\n".join(wrong or ["The video is as long as its lines, and changes where they start."]) + "\n")
    sys.exit(bool(wrong))
