"""The fallback file browser and the per-frame work that all windows share."""

from pathlib import Path

from imgui_bundle import imgui

from ..files import apply_picked_path
from ..models import sanitize_config
from ..state import state
from ..util import is_wsl
from .menus import handle_shortcuts
from .widgets import button_row, muted


def _is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:  # Some Windows system files cannot be read from WSL
        return False


def render_fallback_picker_modal():
    p = state.picker
    if p.active:
        imgui.open_popup("Browse Files##fallback_picker")
        p.active = False

    view = imgui.get_main_viewport()
    em = imgui.get_font_size()
    imgui.set_next_window_pos(
        view.get_center(), imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5)
    )
    imgui.set_next_window_size(
        imgui.ImVec2(min(em * 40, view.size.x * 0.9), min(em * 32, view.size.y * 0.9)),
        imgui.Cond_.appearing,
    )
    opened, _ = imgui.begin_popup_modal("Browse Files##fallback_picker", None)
    if not opened:
        return

    title = {
        "svg": "Select SVG File",
        "gcode": "Select G-Code File",
        "dir": "Select Output Folder",
        "export_dir": "Export Visible Layers to Folder",
        "save_gcode": "Save G-Code As",
        "open_project": "Open Project",
        "save_project": "Save Project As",
    }[p.mode]
    imgui.text(title)
    muted(str(p.current_dir))

    places = [".. (Parent)", "Home"]
    if is_wsl() and Path("/mnt/c").exists():
        places.append("/mnt/c")
    place = button_row(places)
    if place:
        p.current_dir = {
            ".. (Parent)": p.current_dir.parent,
            "Home": Path.home(),
            "/mnt/c": Path("/mnt/c"),
        }[place]
        p.selected_name = ""

    saving = p.mode in ("save_gcode", "save_project")
    rows_below = 2 if saving else 1
    footer = imgui.get_frame_height_with_spacing() * rows_below
    imgui.begin_child(
        "picker_list", imgui.ImVec2(0, -footer), imgui.ChildFlags_.borders
    )
    try:
        entries = sorted(
            p.current_dir.iterdir(),
            key=lambda e: (not _is_dir(e), e.name.lower()),
        )
        for entry in entries:
            if entry.name.startswith("."):
                continue
            is_dir = _is_dir(entry)
            if not is_dir and p.mode in ("dir", "export_dir"):
                continue
            if not is_dir and p.extensions and entry.suffix.lower() not in p.extensions:
                continue

            label = f"[DIR] {entry.name}" if is_dir else entry.name
            clicked, _ = imgui.selectable(
                label,
                p.selected_name == entry.name,
                imgui.SelectableFlags_.allow_double_click,
            )
            if clicked:
                double = imgui.is_mouse_double_clicked(0)
                p.selected_name = entry.name
                if is_dir and double:
                    p.current_dir = entry
                    p.selected_name = ""
                elif not is_dir and saving:
                    p.save_filename = entry.name
                elif not is_dir and double:
                    apply_picked_path(p.mode, str(entry))
                    imgui.close_current_popup()
    except OSError as e:
        imgui.text_wrapped(f"Cannot read this folder: {e}")
    imgui.end_child()

    if p.mode in ("dir", "export_dir"):
        btn_lbl = "Select This Folder" if p.mode == "dir" else "Export Here"
        choice = button_row([btn_lbl, "Cancel"])
        if choice == btn_lbl:
            target = (
                p.current_dir / p.selected_name if p.selected_name else p.current_dir
            )
            apply_picked_path(p.mode, str(target if _is_dir(target) else p.current_dir))
    elif saving:
        imgui.set_next_item_width(-1)
        _, p.save_filename = imgui.input_text("##filename", p.save_filename)
        name = p.save_filename.strip()
        choice = button_row(["Save", "Cancel"], disabled=() if name else ("Save",))
        if choice == "Save":
            apply_picked_path(p.mode, str(p.current_dir / name))
    else:
        chosen = p.current_dir / p.selected_name if p.selected_name else None
        can_open = chosen is not None and not _is_dir(chosen)
        choice = button_row(["Open", "Cancel"], disabled=() if can_open else ("Open",))
        if choice == "Open":
            apply_picked_path(p.mode, str(chosen))

    if choice:
        imgui.close_current_popup()
    imgui.end_popup()


def poll_dialogs():
    for attr, mode in (
        ("open_svg_dialog", "svg"),
        ("open_gcode_dialog", "gcode"),
        ("select_dir_dialog", "dir"),
        ("save_gcode_dialog", "save_gcode"),
        ("export_dir_dialog", "export_dir"),
        ("open_project_dialog", "open_project"),
        ("save_project_dialog", "save_project"),
    ):
        dialog = getattr(state, attr)
        if dialog is not None and dialog.ready():
            setattr(state, attr, None)
            res = dialog.result()
            if res:  # "open" dialogs give a list, the others give a string
                apply_picked_path(mode, res[0] if isinstance(res, list) else res)


def gui_global():
    """Work for each frame. It must run also when a panel is closed or hidden."""
    poll_dialogs()
    render_fallback_picker_modal()
    busy = imgui.is_any_item_active() or state.vp.drag is not None
    if not busy:  # Do not change a value while the user types it
        sanitize_config(state.cfg)
    handle_shortcuts()
    state.history.update(state.cfg, busy)
