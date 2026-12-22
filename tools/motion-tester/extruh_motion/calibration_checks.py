"""The maths of the squareness check and the circle test. There is no screen code here.

Squareness: the pen draws a rectangle and both diagonals. If the Y axis is not at 90
degrees to X, the two diagonals have different lengths. The angle comes from them.

Circle: the pen draws a circle and four diameters (0, 90, 45 and 135 degrees). The four
measured diameters show the size of X and Y, and the angle between the axes.
"""

import math
from dataclasses import dataclass, field

from .calibration import ROOM_TOLERANCE, room_error
from .constants import (
    BED_HEIGHT,
    BED_WIDTH,
    CAL_CIRCLE_GAP_OK_MM,
    CAL_CIRCLE_SCALE_OK,
    CAL_CIRCLE_SEGMENTS,
    CAL_SQUARE_FINE_DEG,
    CAL_SQUARE_OK_DEG,
    PEN_DOWN_CMD,
    PEN_UP_CMD,
)

MAX_DIAGONAL_OFFSET = 0.10  # A diagonal 10 % from the expected one: a wrong measure
MAX_SKEW_SIN = 0.2  # About 11 degrees. More than this is a wrong measure
MAX_DIAMETER_OFFSET = 0.20  # A diameter 20 % from the drawn one: a wrong measure
PEN_SETTLE = "G4 P0.20"  # The pen lift needs a moment (servo)


def _n(value: float) -> str:
    return f"{value:.3f}"


def _finite(value: float, name: str) -> float:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"Type the {name} in mm. It must be more than 0.")
    return value


# ---------------------------------------------------------------------------
# Squareness
# ---------------------------------------------------------------------------
@dataclass
class SquareResult:
    angle_deg: float  # More than 0: the back edge is shifted to the left
    shift_mm: float  # The shift of the back edge over the height of the rectangle
    level: str  # "good", "fine" or "bad"
    text: str


def square_room_error(x: float, y: float, a: float, b: float) -> str | None:
    """A text if the rectangle (a to the right, b to the back) leaves the bed."""
    return room_error("X", x, a) or room_error("Y", y, b)


def square_commands(x: float, y: float, a: float, b: float, feed: int) -> list[str]:
    """G-code: a rectangle and both diagonals. The pen starts and ends at (x, y).

    Diagonal 1 goes from the front left to the back right. Diagonal 2 goes from the
    front right to the back left.
    """
    right, back = x + a, y + b
    return [
        "G21",
        "G90",
        PEN_UP_CMD,
        PEN_SETTLE,
        PEN_DOWN_CMD,
        PEN_SETTLE,
        f"G1 X{_n(right)} Y{_n(y)} F{feed}",
        f"G1 X{_n(right)} Y{_n(back)} F{feed}",
        f"G1 X{_n(x)} Y{_n(back)} F{feed}",
        f"G1 X{_n(x)} Y{_n(y)} F{feed}",
        f"G1 X{_n(right)} Y{_n(back)} F{feed}",  # Diagonal 1
        PEN_UP_CMD,
        PEN_SETTLE,
        f"G0 X{_n(right)} Y{_n(y)} F{feed}",
        PEN_DOWN_CMD,
        PEN_SETTLE,
        f"G1 X{_n(x)} Y{_n(back)} F{feed}",  # Diagonal 2
        PEN_UP_CMD,
        PEN_SETTLE,
        f"G0 X{_n(x)} Y{_n(y)} F{feed}",
    ]


def square_check(a: float, b: float, diag1: float, diag2: float) -> SquareResult:
    """The angle error of the axes from the two measured diagonals.

    The Y axis leans by the angle e. Then diagonal 1 is sqrt(a^2 + b^2 - 2ab sin e) long
    and diagonal 2 is sqrt(a^2 + b^2 + 2ab sin e). So sin e = (d2^2 - d1^2) / (4ab).
    """
    _finite(a, "width")
    _finite(b, "height")
    expected = math.hypot(a, b)
    for number, diag in ((1, diag1), (2, diag2)):
        _finite(diag, f"diagonal {number}")
        if abs(diag - expected) / expected > MAX_DIAGONAL_OFFSET:
            raise ValueError(
                f"Diagonal {number} is {diag:g} mm. It must be near {expected:.0f} mm. "
                "Measure again."
            )
    sin_e = (diag2 * diag2 - diag1 * diag1) / (4.0 * a * b)
    if abs(sin_e) > MAX_SKEW_SIN:
        raise ValueError("The two diagonals differ too much. Measure again.")
    angle = math.degrees(math.asin(sin_e))
    shift = b * sin_e
    side = "left" if shift > 0 else "right"
    where = f"The back edge is shifted {abs(shift):.2f} mm to the {side} over {b:g} mm."
    if abs(angle) <= CAL_SQUARE_OK_DEG:
        return SquareResult(
            angle, shift, "good", f"Square. The axes are {abs(angle):.2f} deg from 90."
        )
    if abs(angle) <= CAL_SQUARE_FINE_DEG:
        return SquareResult(
            angle,
            shift,
            "fine",
            f"Almost square ({abs(angle):.2f} deg off). {where} This is fine for most drawings.",
        )
    return SquareResult(
        angle,
        shift,
        "bad",
        f"Not square ({abs(angle):.2f} deg off). {where} Check that the frame and the "
        "gantry are square, and that both belts have the same tension. Then draw again.",
    )


# ---------------------------------------------------------------------------
# Circle
# ---------------------------------------------------------------------------
@dataclass
class CircleResult:
    x_error: float  # Percent: the horizontal diameter against the drawn one
    y_error: float  # Percent: the vertical diameter against the drawn one
    scale_gap: float  # Percent: horizontal against vertical
    skew_deg: float | None  # From the two diagonals, if both were typed
    gap_mm: float  # Where the circle closes. 0 if not measured
    notes: list[str] = field(default_factory=list)  # Things to fix. Empty = good

    @property
    def ok(self) -> bool:
        return not self.notes


def circle_room_error(cx: float, cy: float, diameter: float) -> str | None:
    """A text if the circle around the pen leaves the bed."""
    r = diameter / 2.0
    if (
        cx - r < -ROOM_TOLERANCE
        or cy - r < -ROOM_TOLERANCE
        or cx + r > BED_WIDTH + ROOM_TOLERANCE
        or cy + r > BED_HEIGHT + ROOM_TOLERANCE
    ):
        return (
            f"Not enough room. The pen is at X {cx:.1f} Y {cy:.1f}. A circle of "
            f"{diameter:g} mm needs {r:g} mm on every side. Move the pen toward the "
            "middle of the bed first."
        )
    return None


def circle_commands(
    cx: float,
    cy: float,
    diameter: float,
    feed: int,
    segments: int = CAL_CIRCLE_SEGMENTS,
) -> list[str]:
    """G-code: a circle around (cx, cy) and four diameters. The pen ends at the centre.

    The circle is made of short straight lines, because the Arduino Nano firmware has no
    arcs (G2, G3). The pen starts at the right of the circle and goes counter-clockwise.
    """
    r = diameter / 2.0
    cmds = ["G21", "G90", PEN_UP_CMD, PEN_SETTLE]
    cmds += [f"G0 X{_n(cx + r)} Y{_n(cy)} F{feed}", PEN_DOWN_CMD, PEN_SETTLE]
    for k in range(1, segments + 1):
        t = 2.0 * math.pi * k / segments
        cmds.append(
            f"G1 X{_n(cx + r * math.cos(t))} Y{_n(cy + r * math.sin(t))} F{feed}"
        )
    # The diameters. The first one starts where the circle ends.
    k = r / math.sqrt(2.0)
    cmds.append(f"G1 X{_n(cx - r)} Y{_n(cy)} F{feed}")  # 0 degrees (X)
    lines = (
        ((cx, cy + r), (cx, cy - r)),  # 90 degrees (Y)
        ((cx + k, cy + k), (cx - k, cy - k)),  # 45 degrees
        ((cx - k, cy + k), (cx + k, cy - k)),  # 135 degrees
    )
    for (x1, y1), (x2, y2) in lines:
        cmds += [PEN_UP_CMD, PEN_SETTLE, f"G0 X{_n(x1)} Y{_n(y1)} F{feed}"]
        cmds += [PEN_DOWN_CMD, PEN_SETTLE, f"G1 X{_n(x2)} Y{_n(y2)} F{feed}"]
    cmds += [PEN_UP_CMD, PEN_SETTLE, f"G0 X{_n(cx)} Y{_n(cy)} F{feed}"]
    return cmds


def circle_check(
    diameter: float,
    horizontal: float,
    vertical: float,
    diag45: float = 0.0,
    diag135: float = 0.0,
    gap: float = 0.0,
) -> CircleResult:
    """What the four measured diameters (and the gap where the circle closes) tell.

    Diameter 0 is along X, 90 along Y. The 45 degree diameter goes from the front left
    to the back right. A skew of the axes (angle e) gives
    sin e = (d135^2 - d45^2) / (2 h v). A diagonal of 0 means "not measured".
    """
    _finite(diameter, "drawn diameter")
    _finite(horizontal, "horizontal diameter")
    _finite(vertical, "vertical diameter")
    for name, value in (("horizontal", horizontal), ("vertical", vertical)):
        if abs(value - diameter) / diameter > MAX_DIAMETER_OFFSET:
            raise ValueError(
                f"The {name} diameter {value:g} mm is far from {diameter:g} mm. "
                "Measure again."
            )
    if (diag45 > 0) != (diag135 > 0):
        raise ValueError("Type both diagonal diameters, or none.")
    if not math.isfinite(gap) or gap < 0:
        raise ValueError("The gap cannot be less than 0 mm.")

    x_error = (horizontal - diameter) / diameter * 100.0
    y_error = (vertical - diameter) / diameter * 100.0
    mean = (horizontal + vertical) / 2.0
    scale_gap = (horizontal - vertical) / mean * 100.0
    result = CircleResult(x_error, y_error, scale_gap, None, gap)

    if diag45 > 0:
        for name, value in (("45", diag45), ("135", diag135)):
            if abs(value - diameter) / diameter > MAX_DIAMETER_OFFSET:
                raise ValueError(
                    f"The {name} degree diameter {value:g} mm is far from "
                    f"{diameter:g} mm. Measure again."
                )
        sin_e = (diag135**2 - diag45**2) / (2.0 * horizontal * vertical)
        if abs(sin_e) > MAX_SKEW_SIN:
            raise ValueError("The diagonal diameters differ too much. Measure again.")
        result.skew_deg = math.degrees(math.asin(sin_e))

    if abs(scale_gap) > CAL_CIRCLE_SCALE_OK:
        bigger = "X" if scale_gap > 0 else "Y"
        result.notes.append(
            f"The circle is not round: {bigger} is {abs(scale_gap):.2f} % bigger. "
            "The axes do not move the same. Check the belts and the pulleys, and run "
            "the Measure X and Measure Y steps."
        )
    elif abs(x_error + y_error) / 2.0 > CAL_CIRCLE_SCALE_OK:
        word = "big" if x_error + y_error > 0 else "small"
        result.notes.append(
            f"The circle is {abs((x_error + y_error) / 2.0):.2f} % too {word} on both "
            "axes. The steps per mm are not right. Use the Measure X and Measure Y steps."
        )
    if result.skew_deg is not None and abs(result.skew_deg) > CAL_SQUARE_FINE_DEG:
        result.notes.append(
            f"The circle leans: the axes are {abs(result.skew_deg):.2f} deg from square. "
            "See the squareness step."
        )
    if gap > CAL_CIRCLE_GAP_OK_MM:
        result.notes.append(
            f"The circle does not close: {gap:g} mm gap. Steps were lost, or the belts "
            "have play. Check the belt tension, or draw slower."
        )
    return result
