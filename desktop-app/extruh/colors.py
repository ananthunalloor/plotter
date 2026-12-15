"""Layer colors and the conversion of SVG colors."""

import re


LAYER_PALETTE = [
    (0.32, 0.72, 1.00, 1.0),  # Blender Blue
    (0.95, 0.55, 0.18, 1.0),  # Blender Orange
    (0.35, 0.85, 0.48, 1.0),  # Emerald
    (0.92, 0.34, 0.42, 1.0),  # Crimson
    (0.75, 0.48, 0.95, 1.0),  # Violet
    (0.95, 0.82, 0.25, 1.0),  # Amber
]

NAMED_SVG_COLORS = {
    "black": "#1a1a1a",
    "white": "#f0f0f0",
    "red": "#e53935",
    "green": "#43a047",
    "blue": "#1e88e5",
    "cyan": "#00acc1",
    "magenta": "#d81b60",
    "yellow": "#fdd835",
    "orange": "#fb8c00",
    "purple": "#8e24aa",
    "pink": "#ec407a",
    "brown": "#6d4c41",
    "gray": "#757575",
    "grey": "#757575",
}
HEX_COLOR_RE = re.compile(r"#([0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?|[0-9a-fA-F]{3})\b")


def hex_to_rgba(hex_str: str) -> tuple[float, float, float, float] | None:
    s = hex_str.strip().lower()
    if s in NAMED_SVG_COLORS:
        s = NAMED_SVG_COLORS[s]
    m = HEX_COLOR_RE.search(s)
    if not m:
        return None
    h = m.group(1)
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    h = h[:6]  # vpype can add two alpha digits
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return (r, g, b, 1.0)


def display_color(
    rgba: tuple[float, float, float, float], paper: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    """For the screen only: change a color that is too close to the paper color."""

    def luma(c):
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    if luma(paper) < 0.5:  # Dark page: only dark colors are hard to see
        if max(rgba[:3]) >= 0.6:
            return rgba
        target = 1.0
    else:  # Light page: only light colors are hard to see
        if luma(rgba) <= 0.75:
            return rgba
        target = 0.0
    return tuple(v + (target - v) * 0.6 for v in rgba[:3]) + (rgba[3],)
