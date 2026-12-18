"""The menu bar."""

from pathlib import Path

from imgui_bundle import imgui

from ..files import save_project, trigger_browse
from ..state import any_stale, state
from ..theme import THEMES, apply_theme


def undo():
    if state.history.undo(state.cfg):
        state.log("[Undo] The page and the drawing are back as before.")


def redo():
    if state.history.redo(state.cfg):
        state.log("[Redo] The change is done again.")


def save_project_action(ask: bool = False):
    """Save to the open project file. Ask for a file name if there is none yet."""
    if state.project_path and not ask:
        save_project(Path(state.project_path))
    else:
        trigger_browse("save_project")


def handle_shortcuts():
    """Ctrl+Z is Undo. Ctrl+Y and Ctrl+Shift+Z are Redo. Ctrl+S saves the project.
    A text field keeps its own Undo."""
    io = imgui.get_io()
    if io.want_text_input or not io.key_ctrl:
        return
    if imgui.is_key_pressed(imgui.Key.z):
        redo() if io.key_shift else undo()
    elif imgui.is_key_pressed(imgui.Key.y):
        redo()
    elif imgui.is_key_pressed(imgui.Key.s):
        save_project_action(ask=io.key_shift)


def show_menus():
    if imgui.begin_menu("File"):
        if imgui.menu_item_simple("Open Project..."):
            trigger_browse("open_project")
        if imgui.menu_item_simple("Save Project", "Ctrl+S"):
            save_project_action()
        if imgui.menu_item_simple("Save Project As...", "Ctrl+Shift+S"):
            save_project_action(ask=True)
        imgui.separator()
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

    if imgui.begin_menu("Edit"):
        if imgui.menu_item_simple("Undo", "Ctrl+Z", False, state.history.can_undo):
            undo()
        if imgui.menu_item_simple("Redo", "Ctrl+Y", False, state.history.can_redo):
            redo()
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
