"""The menu bar."""

from imgui_bundle import imgui

from ..files import trigger_browse
from ..state import any_stale, state
from ..theme import THEMES, apply_theme


def show_menus():
    if imgui.begin_menu("File"):
        if imgui.menu_item_simple("Open SVG..."):
            trigger_browse("svg")
        if imgui.menu_item_simple("Import G-Code Preview..."):
            trigger_browse("gcode")
        if imgui.menu_item_simple("Select Output Folder..."):
            trigger_browse("dir")
        imgui.separator()
        has_layers = len(state.layers) > 0 and not any_stale()
        if imgui.menu_item_simple("Save Combined G-Code As...", "", False, has_layers):
            trigger_browse("save_gcode", None)
        if imgui.menu_item_simple(
            "Export Visible Layers to Folder...", "", False, has_layers
        ):
            trigger_browse("export_dir")
        imgui.end_menu()

    if imgui.begin_menu("Design Theme"):
        for theme_name in THEMES:
            selected = state.theme_name == theme_name
            if imgui.menu_item_simple(theme_name, "", selected):
                apply_theme(theme_name)
        imgui.end_menu()

    if imgui.begin_menu("Viewport"):
        _, state.vp.show_grid = imgui.menu_item(
            "Show 10mm Grid", "", state.vp.show_grid
        )
        _, state.vp.show_margins = imgui.menu_item(
            "Show Margins", "", state.vp.show_margins
        )
        _, state.vp.show_travels = imgui.menu_item(
            "Show Pen-Up Travels", "", state.vp.show_travels
        )
        if imgui.menu_item_simple("Fit Bed to View"):
            state.vp.needs_fit = True
        imgui.end_menu()
