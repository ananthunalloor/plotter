"""Read G-code: clean a line, find the drawing bounds, make the preview lines."""

import re
from pathlib import Path

COORD_RE = re.compile(r"([XY])([-+]?\d*\.?\d+)")
COMMENT_RE = re.compile(r"\(.*?\)")
MOVE_RE = re.compile(r"G0?[01](?!\d)")  # G0, G00, G1, G01. Not G10 or G17.


def clean_line(raw: str) -> str:
    """Remove (comments) and ;comments. Remove the spaces at both ends."""
    return COMMENT_RE.sub("", raw).split(";")[0].strip()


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
