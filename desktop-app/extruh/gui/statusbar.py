"""The status bar."""

from imgui_bundle import imgui

from ..state import state
from ..util import format_duration
from .layout import page_text
from .widgets import text_width


def show_status():
    cfg = state.cfg
    cx, cy = state.vp.cursor_mm
    total_segs = sum(len(l.segments) for l in state.layers)
    total_eta = sum(l.eta_seconds(cfg) for l in state.layers)
    # In a narrow window, leave out the last items and do not cut them
    text = ""
    for part in (
        f"Bed {cfg.bed_width:.0f}x{cfg.bed_height:.0f} mm",
        f"Page: {page_text(cfg)}",
        f"Cursor: X {cx:6.1f}  Y {cy:6.1f} mm",
        f"Layers: {len(state.layers)}",
        f"ETA: {format_duration(total_eta)}",
        f"Segs: {total_segs}",
        f"Theme: {state.theme_name}",
    ):
        longer = f"{text}  |  {part}" if text else part
        if text_width(longer) > imgui.get_content_region_avail().x:
            break
        text = longer
    imgui.text(text)
