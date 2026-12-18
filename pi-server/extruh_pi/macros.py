"""G-code command lists for the pen and bounds actions. No serial code here."""

from .config import PEN_CHANGE_POS, PEN_CLEAN_POS, PEN_DOWN_CMD, PEN_UP_CMD


def trace_commands(bounds: dict) -> list[str]:
    """Move the pen (up) around the bounding box of the drawing."""
    x0, x1 = bounds["min_x"], bounds["max_x"]
    y0, y1 = bounds["min_y"], bounds["max_y"]
    return [
        "G21",
        "G90",
        PEN_UP_CMD,
        "G4 P0.20",
        f"G0 X{x0:.2f} Y{y0:.2f} F3500",
        f"G0 X{x1:.2f} Y{y0:.2f} F3500",
        f"G0 X{x1:.2f} Y{y1:.2f} F3500",
        f"G0 X{x0:.2f} Y{y1:.2f} F3500",
        f"G0 X{x0:.2f} Y{y0:.2f} F3500",
    ]


def pen_change_commands(
    x: float | None, y: float | None
) -> tuple[float, float, list[str]]:
    """Lock the steppers, lift the pen and park at the pen-swap position."""
    px = PEN_CHANGE_POS[0] if x is None else float(x)
    py = PEN_CHANGE_POS[1] if y is None else float(y)
    cmds = [
        "$1=255",  # Keep the steppers locked, so the position stays correct
        "G21",
        "G90",
        PEN_UP_CMD,
        "G4 P0.20",
        f"G0 X{px:.2f} Y{py:.2f} F4000",
    ]
    return px, py, cmds


def pen_clean_commands(
    x: float | None, y: float | None, size: float
) -> tuple[float, float, float, list[str]]:
    """Move to the clean zone and draw a small zigzag, so the ink flows."""
    cx = PEN_CLEAN_POS[0] if x is None else float(x)
    cy = PEN_CLEAN_POS[1] if y is None else float(y)
    w = max(4.0, min(30.0, float(size)))
    h = w * 0.5
    cmds = [
        "G21",
        "G90",
        PEN_UP_CMD,
        "G4 P0.20",
        f"G0 X{cx:.2f} Y{cy:.2f} F4000",
        PEN_DOWN_CMD,
        "G4 P0.20",
        f"G1 X{cx + w:.2f} Y{cy:.2f} F2000",
        f"G1 X{cx:.2f} Y{cy + h * 0.5:.2f} F2000",
        f"G1 X{cx + w:.2f} Y{cy + h * 0.5:.2f} F2000",
        f"G1 X{cx:.2f} Y{cy + h:.2f} F2000",
        f"G1 X{cx + w:.2f} Y{cy + h:.2f} F2000",
        PEN_UP_CMD,
        "G4 P0.20",
        "G0 X0 Y0 F4000",
    ]
    return cx, cy, w, cmds
