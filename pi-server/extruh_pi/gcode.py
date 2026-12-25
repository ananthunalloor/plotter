"""Read G-code: clean a line, find the drawing bounds, make the preview lines."""

import math
import re
from pathlib import Path

from .config import (
    DRAW_SPEED_MAX,
    DRAW_SPEED_MIN,
    FEED_LIMIT_MAX,
    FEED_LIMIT_MIN,
    IDLE_RELEASE_MAX,
    IDLE_RELEASE_MIN,
)

COORD_RE = re.compile(r"([XY])([-+]?\d*\.?\d+)")
COMMENT_RE = re.compile(r"\(.*?\)")
MOVE_RE = re.compile(r"G0?[01](?!\d)")  # G0, G00, G1, G01. Not G10 or G17.
WORD_RE = re.compile(r"([A-Z])\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+))")
FEED_RE = re.compile(r"(?<![A-Za-z])[Ff]\s*[-+]?(?:\d+(?:\.\d*)?|\.\d+)")
NOT_A_MOVE = (4, 10, 28, 30, 53, 92, 92.1)  # G words with axis words that do not move


def clean_line(raw: str) -> str:
    """Remove (comments) and ;comments. Remove the spaces at both ends."""
    return COMMENT_RE.sub("", raw).split(";")[0].strip()


def _whole_number(value, message: str) -> int:
    """A JSON number with no fraction. A bool, a string or a fraction gives an error."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(message)
    if not math.isfinite(value) or value != int(value):
        raise ValueError(message)
    return int(value)


def read_speed_options(data: dict) -> tuple[int, int]:
    """The draw speed (%) and the feed limit (mm/min) of a start request.

    A missing value means "no change": 100 % and no limit. Raise ValueError with a
    message for the user if a value is not good.
    """
    speed_text = f"The speed must be a whole number from {DRAW_SPEED_MIN} to {DRAW_SPEED_MAX} (%)."
    limit_text = (
        f"The limit must be 0 (off) or a whole number from {FEED_LIMIT_MIN} to "
        f"{FEED_LIMIT_MAX} (mm/min)."
    )
    speed, limit = data.get("speed"), data.get("limit")
    speed = 100 if speed is None else _whole_number(speed, speed_text)
    limit = 0 if limit is None else _whole_number(limit, limit_text)
    if not DRAW_SPEED_MIN <= speed <= DRAW_SPEED_MAX:
        raise ValueError(speed_text)
    if limit != 0 and not FEED_LIMIT_MIN <= limit <= FEED_LIMIT_MAX:
        raise ValueError(limit_text)
    return speed, limit


def read_idle_release(data: dict) -> int:
    """The idle time (seconds) before the motors release, from a request.

    0 means never. Raise ValueError with a message for the user if the value is not good.
    """
    message = (
        "The time must be 0 (never) or a whole number of seconds from "
        f"{IDLE_RELEASE_MIN} to {IDLE_RELEASE_MAX}."
    )
    seconds = _whole_number(data.get("seconds"), message)
    if seconds != 0 and not IDLE_RELEASE_MIN <= seconds <= IDLE_RELEASE_MAX:
        raise ValueError(message)
    return seconds


def scale_feeds(lines: list[str], percent: int = 100, limit: int = 0) -> list[str]:
    """Change the speed of the drawing moves. Return the new lines.

    percent: 100 keeps the speed of the file. limit: highest feed in mm/min, 0 is off.
    The G0 travel moves keep their speed. F is modal in G-code, so each drawing move
    gets its own F word. Then a line without F cannot use a wrong old value.
    The motion tester (tools/motion-tester) has the same function.
    """
    if percent == 100 and limit <= 0:
        return list(lines)
    out = []
    motion, feed = 0, None  # What the file says now: G0 to G3, and the last F
    for line in lines:
        words = [(w, float(v)) for w, v in WORD_RE.findall(line.upper())]
        found = [int(v) for w, v in words if w == "G" and v in (0, 1, 2, 3)]
        if found:
            motion = found[-1]
        given = [v for w, v in words if w == "F"]
        if given:
            feed = given[-1]
        moves = any(w in "XYZIJK" for w, _ in words) or bool(given)
        other = any(w == "G" and v in NOT_A_MOVE for w, v in words)
        if motion == 0 or feed is None or not moves or other:
            out.append(line)
            continue
        new = feed * percent / 100.0
        if limit > 0:
            new = min(new, float(limit))
        word = f"F{max(1, round(new))}"
        if given:
            line = FEED_RE.sub(word, line, count=1)
        else:
            line = f"{line} {word}"
        out.append(line)
    return out


def check_bed(
    filepath: Path, width: float, height: float, tolerance: float = 0.5
) -> str | None:
    """Find a move that leaves the bed (0..width, 0..height).

    Return a message that says where the file goes, or None if all moves are inside.
    Only G0 and G1 are read, in G90 (absolute) or G91 (relative) mode.
    """
    x = y = 0.0
    relative = False
    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")

    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        for raw in f:
            line = clean_line(raw).upper()
            if line.startswith("G91") and not line.startswith("G91."):
                relative = True
            elif line.startswith("G90") and not line.startswith("G90."):
                relative = False
            if not MOVE_RE.match(line):
                continue
            for axis, val in COORD_RE.findall(line):
                value = float(val)
                if axis == "X":
                    x = x + value if relative else value
                else:
                    y = y + value if relative else value
            min_x, max_x = min(min_x, x), max(max_x, x)
            min_y, max_y = min(min_y, y), max(max_y, y)

    if min_x > max_x:  # no moves
        return None
    if (
        min_x >= -tolerance
        and max_x <= width + tolerance
        and min_y >= -tolerance
        and max_y <= height + tolerance
    ):
        return None
    return (
        f"The file goes outside the bed ({width:g} x {height:g} mm): "
        f"X {min_x:.1f} to {max_x:.1f}, Y {min_y:.1f} to {max_y:.1f}. "
        "Move the drawing inside the page and generate the G-code again."
    )


def analyze_gcode(filepath: Path):
    """Find the bounding box and the lines for the 2D preview.

    Return (bounds, segments). Each segment is [x1, y1, x2, y2, is_draw].
    """
    min_x, max_x = float("inf"), float("-inf")
    min_y, max_y = float("inf"), float("-inf")
    cx, cy = 0.0, 0.0
    pen_down = False
    segments = []

    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        for raw in f:
            line = clean_line(raw).upper()
            if not line:
                continue
            if line.startswith("M5"):
                pen_down = False
                continue
            if line.startswith("M3"):
                m = re.search(r"S(\d+\.?\d*)", line)
                if m:
                    pen_down = float(m.group(1)) < 80.0
                continue
            if line.startswith(("G0", "G1")):
                nx, ny = cx, cy
                for axis, val in COORD_RE.findall(line):
                    if axis == "X":
                        nx = float(val)
                    elif axis == "Y":
                        ny = float(val)
                if nx != cx or ny != cy:
                    is_draw = pen_down and line.startswith("G1")
                    if is_draw:
                        min_x = min(min_x, cx, nx)
                        max_x = max(max_x, cx, nx)
                        min_y = min(min_y, cy, ny)
                        max_y = max(max_y, cy, ny)
                    segments.append(
                        [
                            round(cx, 2),
                            round(cy, 2),
                            round(nx, 2),
                            round(ny, 2),
                            1 if is_draw else 0,
                        ]
                    )
                    cx, cy = nx, ny

    bounds = None
    if min_x <= max_x and min_y <= max_y:
        bounds = {
            "min_x": round(min_x, 2),
            "max_x": round(max_x, 2),
            "min_y": round(min_y, 2),
            "max_y": round(max_y, 2),
        }
    return bounds, segments
