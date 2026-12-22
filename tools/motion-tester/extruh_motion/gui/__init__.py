"""The window layout."""

from imgui_bundle import imgui

from ..files import parse_gcode_file
from ..state import ui
from .connection import draw_connection_panel
from .console import draw_console_panel
from .controls import draw_control_panel, draw_safety_row
from .drawing import draw_gcode_panel
from .picker import render_fallback_picker
from .stallguard import draw_stallguard
from .wizard import draw_wizard
from .widgets import em


def gui():
    if ui.open_dialog and ui.open_dialog.ready(0):
        res = ui.open_dialog.result()
        if res:
            parse_gcode_file(res[0])
        ui.open_dialog = None
    render_fallback_picker()

    draw_connection_panel()

    # Layout: controls and preview share the middle; the console keeps the bottom.
    # A panel that is too small gets a scroll bar, so nothing is cut off.
    avail = imgui.get_content_region_avail()
    gap = imgui.get_style().item_spacing.y
    console_h = min(max(avail.y * 0.24, em(9.5)), em(15))
    middle_h = max(avail.y - console_h - gap, em(14))
    left_w = min(max(avail.x * 0.40, em(24)), em(32))

    imgui.begin_child("left", imgui.ImVec2(left_w, middle_h), imgui.ChildFlags_.borders)
    footer_h = em(2.1) + gap
    imgui.begin_child("controls", imgui.ImVec2(0, -footer_h))
    draw_control_panel()
    imgui.end_child()
    draw_safety_row()
    imgui.end_child()
    imgui.same_line()
    imgui.begin_child("drawing", imgui.ImVec2(0, middle_h), imgui.ChildFlags_.borders)
    draw_gcode_panel()
    imgui.end_child()

    imgui.begin_child("console", imgui.ImVec2(0, console_h), imgui.ChildFlags_.borders)
    draw_console_panel()
    imgui.end_child()

    draw_wizard()
    draw_stallguard()
