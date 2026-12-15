"""Placement of the drawing on the page: cache, handles, mouse operations."""

import math

from imgui_bundle import imgui

from .. import placement
from ..colors import LAYER_PALETTE, hex_to_rgba
from ..models import PlotterConfig
from ..state import state
from ..util import wrap_angle


_placement_cache: list = [None, None]  # [key, Placement]
_screen_cache: list = [None, []]  # [key, screen points of the SVG]
LAYOUT_BUTTONS = ["Turn Left 90", "Turn Right 90", "Centre", "Fit to Area"]
SHORT_LAYOUT_BUTTONS = ["Left 90", "Right 90", "Centre", "Fit"]  # For a narrow panel
MAX_PREVIEW_LINES = 6000  # More lines make the screen slow. The G-code keeps all lines.
MAX_DRAG_LINES = 1500  # While the mouse button is down


def preview_step(art, dragging: bool) -> int:
    """Draw 1 line in this many, to keep a very large drawing fast on the screen."""
    count = sum(len(lines) for _, lines in art.preview)
    return max(
        1, math.ceil(count / (MAX_DRAG_LINES if dragging else MAX_PREVIEW_LINES))
    )


def current_placement() -> placement.Placement | None:
    """Position of the loaded SVG with the current settings. None if there is none."""
    art, cfg = state.art, state.cfg
    if art is None:
        return None
    key = (art, placement.signature(cfg), cfg.art_scale)
    if _placement_cache[0] != key:
        _placement_cache[:] = [key, placement.solve(art.points, cfg)]
    placed = _placement_cache[1]
    if placed is not None and cfg.auto_fit:
        cfg.art_scale = placed.scale * 100.0  # Show the size that "fit" gives
    return placed


def page_text(cfg: PlotterConfig) -> str:
    width, height = placement.page_size(cfg)
    name = cfg.page_name
    if name in placement.PAPER_SIZES:
        name += " landscape" if cfg.page_landscape else " portrait"
    return f"{name}  {width:g} x {height:g} mm"


def art_screen_lines(
    art, placed, ox: float, oy: float, zoom: float, step: int = 1
) -> list:
    """Screen points of the placed SVG. Kept until the view or the placement changes."""
    key = (art, placed, ox, oy, zoom, step)
    if _screen_cache[0] != key:
        layers = []
        for index, (color_text, lines) in enumerate(art.preview):
            rgba = (color_text and hex_to_rgba(color_text)) or LAYER_PALETTE[
                index % len(LAYER_PALETTE)
            ]
            polylines = []
            for line in lines[::step]:
                points = placed.apply(line)
                screen = [
                    imgui.ImVec2(x, y)
                    for x, y in zip(
                        (points.real * zoom + ox).tolist(),
                        (points.imag * zoom + oy).tolist(),
                    )
                ]
                # Short pieces: one very long polyline is too large for ImGui
                polylines += [
                    screen[i : i + 2001] for i in range(0, len(screen) - 1, 2000)
                ]
            layers.append((rgba, polylines))
        _screen_cache[:] = [key, layers]
    return _screen_cache[1]


def art_handles(placed, to_screen):
    """Screen positions of the frame around the drawing and of its handles."""
    x0, y0, x1, y1 = placed.bbox
    top_left, bottom_right = to_screen(x0, y1), to_screen(x1, y0)
    gap = 5.0  # The frame must not cover the outer lines of the drawing
    top_left = imgui.ImVec2(top_left.x - gap, top_left.y - gap)
    bottom_right = imgui.ImVec2(bottom_right.x + gap, bottom_right.y + gap)
    corners = [
        top_left,
        imgui.ImVec2(bottom_right.x, top_left.y),
        bottom_right,
        imgui.ImVec2(top_left.x, bottom_right.y),
    ]
    top = imgui.ImVec2((top_left.x + bottom_right.x) / 2, top_left.y)
    knob = imgui.ImVec2(top.x, top.y - 22.0)
    return top_left, bottom_right, corners, top, knob


def hit_test(mouse, handles) -> str | None:
    top_left, bottom_right, corners, _, knob = handles

    def near(point):
        return math.hypot(mouse.x - point.x, mouse.y - point.y) <= 9.0

    if near(knob):
        return "rotate"
    if any(near(c) for c in corners):
        return "scale"
    if (
        top_left.x - 4 <= mouse.x <= bottom_right.x + 4
        and top_left.y - 4 <= mouse.y <= bottom_right.y + 4
    ):
        return "move"
    return None


def apply_drag(drag: dict, mouse, zoom: float, snap: bool):
    """Move, scale or turn the drawing with the mouse."""
    cfg = state.cfg
    sx, sy = drag["start"]
    if not drag["moved"] and math.hypot(mouse.x - sx, mouse.y - sy) < 3.0:
        return  # A click must not change the drawing
    drag["moved"] = True
    cx, cy = drag["center"]
    if drag["mode"] == "move":
        cfg.art_dx = drag["dx"] + (mouse.x - sx) / zoom
        cfg.art_dy = drag["dy"] - (mouse.y - sy) / zoom
    elif drag["mode"] == "scale":
        ratio = math.hypot(mouse.x - cx, mouse.y - cy) / max(
            math.hypot(sx - cx, sy - cy), 1.0
        )
        cfg.auto_fit = False
        cfg.art_scale = min(max(drag["scale"] * ratio, 1.0), 10000.0)
    elif drag["mode"] == "rotate":
        turn = math.degrees(
            math.atan2(mouse.y - cy, mouse.x - cx) - math.atan2(sy - cy, sx - cx)
        )
        angle = drag["angle"] + turn
        cfg.art_angle = wrap_angle(
            round(angle / 15.0) * 15.0 if snap else round(angle, 1)
        )


def layout_action(label: str):
    cfg = state.cfg
    if label.endswith("Left 90"):
        cfg.art_angle = wrap_angle(cfg.art_angle - 90.0)
    elif label.endswith("Right 90"):
        cfg.art_angle = wrap_angle(cfg.art_angle + 90.0)
    else:  # "Centre" or "Fit"
        cfg.art_dx = cfg.art_dy = 0.0
        if label.startswith("Fit"):
            cfg.auto_fit = True
