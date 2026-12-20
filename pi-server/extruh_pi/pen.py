"""Pen lift modes. A servo takes M3 and M5. A stepper pen lift is the Z axis."""

import re

from .config import PEN_LIFT, PEN_SERVO_MID_S, PEN_Z_DOWN, PEN_Z_UP

PEN_DOWN_OR_UP_RE = re.compile(r"^M0?3\s*S(\d+\.?\d*)$")  # M3 S40, M03S40
PEN_OFF_RE = re.compile(r"^M0?5$")  # M5 (spindle off = pen up)


def to_machine(
    line: str, stepper: bool = PEN_LIFT == "stepper", z_down: float = PEN_Z_DOWN
) -> str:
    """Give the line that goes to the machine.

    With a servo, every line stays as it is. With a stepper pen lift, a line with only
    "M3 S..." or "M5" becomes a Z move: pen up is Z0, pen down is Z of `z_down`.
    Other lines are not changed.
    """
    if not stepper:
        return line
    text = line.strip().upper().replace(" ", "")
    if PEN_OFF_RE.match(text):
        return f"G0 Z{PEN_Z_UP:.2f}"
    found = PEN_DOWN_OR_UP_RE.match(text)
    if found:
        down = float(found.group(1)) < PEN_SERVO_MID_S
        return f"G0 Z{z_down if down else PEN_Z_UP:.2f}"
    return line
