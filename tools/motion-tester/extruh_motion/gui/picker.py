"""The file list that opens when the system has no file dialog."""

from pathlib import Path

from imgui_bundle import imgui

from ..files import list_picker_entries, parse_gcode_file
from ..state import ui
from .widgets import em


def render_fallback_picker():
    p = ui.picker
    title = "Select G-Code File##picker"
    if p.active:
        imgui.open_popup(title)
        p.active = False

    center = imgui.get_main_viewport().get_center()
    imgui.set_next_window_pos(center, imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5))
    imgui.set_next_window_size(imgui.ImVec2(em(34), em(28)), imgui.Cond_.appearing)
    opened, _ = imgui.begin_popup_modal(title, None)
    if not opened:
        return

    imgui.text_wrapped(str(p.current_dir))
    if imgui.button(".. (Parent)"):
        p.current_dir = p.current_dir.parent
        p.selected_name = ""
    imgui.same_line()
    if imgui.button("Home"):
        p.current_dir = Path.home()
        p.selected_name = ""

    footer = imgui.get_frame_height_with_spacing()
    imgui.begin_child("fp_list", imgui.ImVec2(0, -footer), imgui.ChildFlags_.borders)
    try:
        for entry, is_dir in list_picker_entries(p.current_dir):
            label = f"[DIR] {entry.name}" if is_dir else entry.name
            clicked, _ = imgui.selectable(
                label,
                p.selected_name == entry.name,
                imgui.SelectableFlags_.allow_double_click,
            )
            if not clicked:
                continue
            if is_dir:  # One click opens a folder
                p.current_dir = entry
                p.selected_name = ""
                break
            p.selected_name = entry.name
            if imgui.is_mouse_double_clicked(0):
                parse_gcode_file(str(entry))
                imgui.close_current_popup()
    except OSError:
        imgui.text_colored(
            imgui.ImVec4(0.95, 0.35, 0.35, 1.0), "Cannot read this folder."
        )
    imgui.end_child()

    chosen = p.current_dir / p.selected_name if p.selected_name else None
    imgui.begin_disabled(not (chosen and chosen.is_file()))
    if imgui.button("Open", imgui.ImVec2(em(7), 0)):
        parse_gcode_file(str(chosen))
        imgui.close_current_popup()
    imgui.end_disabled()
    imgui.same_line()
    if imgui.button("Cancel", imgui.ImVec2(em(7), 0)):
        imgui.close_current_popup()
    imgui.end_popup()
