"""Read G-code: clean a line, find the drawing bounds, make the preview lines."""

import re
from pathlib import Path

COORD_RE = re.compile(r"([XY])([-+]?\d*\.?\d+)")
COMMENT_RE = re.compile(r"\(.*?\)")


def clean_line(raw: str) -> str:
    """Remove (comments) and ;comments. Remove the spaces at both ends."""
    return COMMENT_RE.sub("", raw).split(";")[0].strip()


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
                        [round(cx, 2), round(cy, 2), round(nx, 2), round(ny, 2), 1 if is_draw else 0]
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
