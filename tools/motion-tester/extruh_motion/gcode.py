"""Read a G-code file and build the preview of the toolpath. No GUI code."""

import math
import re
from dataclasses import dataclass, field

from .constants import (
    BED_HEIGHT,
    BED_TOLERANCE,
    BED_WIDTH,
    NANO_G_CODES,
    NANO_LINE_MAX,
    PREVIEW_MIN_MM,
    FEED_RE,
    REALTIME_CMDS,
    WORD_RE,
)


@dataclass
class LoadedGCode:
    filepath: str = ""
    name: str = ""
    commands: list[str] = field(default_factory=list)
    segments: list[tuple[tuple[float, float], tuple[float, float], bool]] = field(
        default_factory=list
    )
    draw_mm: float = 0.0
    travel_mm: float = 0.0
    line_numbers: list[int] = field(default_factory=list)  # File line of each command
    bounds: tuple[float, float, float, float] | None = (
        None  # min x, max x, min y, max y
    )
    warnings: list[str] = field(default_factory=list)


def simplify_segments(segments, min_mm: float):
    """Merge very short neighbour segments of the same type, for the preview only."""
    out = []
    pending = None  # [start, end, is_draw]
    for start, end, is_draw in segments:
        if pending and (pending[2] != is_draw or pending[1] != start):
            out.append(tuple(pending))
            pending = None
        if pending:
            pending[1] = end
        else:
            pending = [start, end, is_draw]
        if math.dist(pending[0], pending[1]) >= min_mm:
            out.append(tuple(pending))
            pending = None
    if pending:
        out.append(tuple(pending))
    return out


def is_pen_change(cmd: str) -> bool:
    """True for M0 (a pause to change the pen). M00 and M0x with a digit are not M0."""
    cmd = cmd.strip().upper()
    return cmd.startswith("M0") and (len(cmd) == 2 or not cmd[2].isdigit())


def check_bed(
    g: LoadedGCode,
    origin: tuple[float, float] = (0.0, 0.0),
    width: float = BED_WIDTH,
    height: float = BED_HEIGHT,
    tolerance: float = BED_TOLERANCE,
    margins: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
) -> str | None:
    """Find out if the plot leaves the bed. origin is the work origin (Set Origin).

    margins: left, top, right and bottom safe margin in mm (top is the back, Y+).
    Return a message that says where the plot goes, or None if all moves are inside.
    """
    if not g.bounds:
        return None
    x1, x2 = g.bounds[0] + origin[0], g.bounds[1] + origin[0]
    y1, y2 = g.bounds[2] + origin[1], g.bounds[3] + origin[1]
    left, top, right, bottom = margins
    if (
        x1 < -tolerance
        or x2 > width + tolerance
        or y1 < -tolerance
        or y2 > height + tolerance
    ):
        return (
            f"Outside the bed: X {x1:.0f} to {x2:.0f}, Y {y1:.0f} to {y2:.0f} mm. "
            f"The bed is {width:.0f} x {height:.0f} mm."
        )
    if (
        x1 < left - tolerance
        or x2 > width - right + tolerance
        or y1 < bottom - tolerance
        or y2 > height - top + tolerance
    ):
        return (
            f"Inside a margin: X {x1:.0f} to {x2:.0f}, Y {y1:.0f} to {y2:.0f} mm. "
            f"The safe area is X {left:.0f} to {width - right:.0f}, "
            f"Y {bottom:.0f} to {height - top:.0f} mm."
        )
    return None


NOT_A_MOVE = (4, 10, 28, 30, 53, 92, 92.1)  # G words with axis words that do not move


def scale_feeds(commands: list[str], percent: int = 100, limit: int = 0) -> list[str]:
    """Change the speed of the drawing moves. Return the new lines.

    percent: 100 keeps the speed of the file. limit: highest feed in mm/min, 0 is off.
    The G0 travel moves keep their speed. F is modal in G-code, so each drawing move
    gets its own F word. Then a line without F cannot use a wrong old value.
    """
    if percent == 100 and limit <= 0:
        return list(commands)
    out = []
    motion, feed = 0, None  # What the file says now: G0 to G3, and the last F
    for cmd in commands:
        words = [(w, float(v)) for w, v in WORD_RE.findall(cmd.upper())]
        found = [int(v) for w, v in words if w == "G" and v in (0, 1, 2, 3)]
        if found:
            motion = found[-1]
        given = [v for w, v in words if w == "F"]
        if given:
            feed = given[-1]
        moves = any(w in "XYZIJK" for w, _ in words) or bool(given)
        other = any(w == "G" and v in NOT_A_MOVE for w, v in words)
        if motion == 0 or feed is None or not moves or other:
            out.append(cmd)
            continue
        new = feed * percent / 100.0
        if limit > 0:
            new = min(new, float(limit))
        word = f"F{max(1, round(new))}"
        if given:
            cmd = FEED_RE.sub(word, cmd, count=1)
        else:
            cmd = f"{cmd} {word}"
        out.append(cmd)
    return out


def read_gcode(lines):
    """Follow the G-code the same way the firmware does, to build the preview."""
    g = LoadedGCode()
    segments = []
    x, y = 0.0, 0.0  # Position in preview (work) coordinates
    ox, oy = 0.0, 0.0  # G92 offset made inside the file
    pen_down, absolute, unit, motion = False, True, 1.0, 0
    unsupported, too_long = [], []

    for number, raw in enumerate(lines, 1):
        clean = re.sub(r"\(.*?\)", "", raw).split(";")[0]
        clean = clean.encode("ascii", "ignore").decode().strip()
        if not clean or clean == "%" or clean in REALTIME_CMDS:
            continue
        g.commands.append(clean)
        g.line_numbers.append(number)
        if len("".join(clean.split())) > NANO_LINE_MAX:
            too_long.append(number)

        words = [
            (letter, float(value)) for letter, value in WORD_RE.findall(clean.upper())
        ]
        values = dict(words)
        g_codes = [v for letter, v in words if letter == "G"]
        for code in g_codes:
            if code not in NANO_G_CODES:
                unsupported.append((number, f"G{code:g}"))
            if code in (20, 21):
                unit = 25.4 if code == 20 else 1.0
            elif code in (90, 91):
                absolute = code == 90
            elif code in (0, 1, 2, 3):
                motion = int(code)
        for letter, value in words:
            if letter == "M" and value == 3:
                pen_down = values.get("S", 120.0) < 80.0
            elif letter == "M" and value in (2, 5, 30):
                pen_down = False

        has_x, has_y = "X" in values, "Y" in values
        if 92.1 in g_codes:
            ox, oy = 0.0, 0.0
        if 92 in g_codes or (10 in g_codes and values.get("L") == 20):
            if has_x:
                ox = x - values["X"] * unit
            if has_y:
                oy = y - values["Y"] * unit
            continue
        if any(c in (4, 10, 28, 30, 53, 92.1) for c in g_codes) or not (has_x or has_y):
            continue

        nx, ny = x, y
        if has_x:
            nx = values["X"] * unit + ox if absolute else x + values["X"] * unit
        if has_y:
            ny = values["Y"] * unit + oy if absolute else y + values["Y"] * unit
        if (nx, ny) == (x, y):
            continue
        is_draw = pen_down and motion != 0
        if is_draw:
            g.draw_mm += math.hypot(nx - x, ny - y)
        else:
            g.travel_mm += math.hypot(nx - x, ny - y)
        segments.append(((x, y), (nx, ny), is_draw))
        x, y = nx, ny

    if segments:
        xs = [end[0] for _, end, _ in segments]
        ys = [end[1] for _, end, _ in segments]
        g.bounds = (min(xs), max(xs), min(ys), max(ys))

    min_mm = PREVIEW_MIN_MM
    g.segments = simplify_segments(segments, min_mm)
    while len(g.segments) > 30000 and min_mm < 20:
        min_mm *= 2
        g.segments = simplify_segments(segments, min_mm)

    if unsupported:
        number, code = unsupported[0]
        g.warnings.append(
            f"Line {number}: the Nano test firmware does not accept {code} "
            f"({len(unsupported)} in total). The plot stops there. Arcs show as straight lines."
        )
    if too_long:
        g.warnings.append(f"Line {too_long[0]} is too long for the Nano firmware.")
    if g.commands and g.draw_mm == 0:
        g.warnings.append(
            "No pen-down moves. This app uses M3 S40 (down) and M3 S120 (up)."
        )
    return g
