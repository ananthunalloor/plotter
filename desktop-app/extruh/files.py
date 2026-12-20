"""Choose and load SVG and G-code files, with native, WSL and fallback dialogs."""

import shutil
import subprocess
import threading
from pathlib import Path

from imgui_bundle import portable_file_dialogs as pfd

from . import placement, project
from .gcode import (
    export_ordered_combined_gcode,
    export_single_layer_gcode,
    export_visible_layers_to_folder,
    parse_gcode_file,
)
from .models import GCodeLayerPreview, sanitize_config
from .state import state
from .util import (
    format_duration,
    has_linux_pfd_backend,
    is_wsl,
    run_in_background,
    win_to_wsl_path,
)


def apply_picked_path(mode: str, chosen_path: str):
    if not chosen_path:
        return
    try:
        _use_path(mode, chosen_path)
    except Exception as e:  # An error here must not close the app
        state.log(f"[ERROR] {e}")


def _use_path(mode: str, chosen_path: str):
    if mode == "svg":
        select_svg(chosen_path)
    elif mode == "gcode":
        p = Path(chosen_path)
        layer = parse_gcode_file(p, len(state.layers))
        if not layer.segments:
            state.log(f"[WARN] {p.name} has no X or Y moves. Not loaded.")
            return
        with state.lock:
            state.layers.append(layer)
        state.vp.needs_fit = True
        state.vp.scrub_pct = 1.0
        state.vp.view = "toolpaths"
        state.log(
            f"Loaded {p.name}: {len(layer.segments)} segs, "
            f"{layer.draw_mm / 1000:.2f}m draw, ETA {format_duration(layer.eta_seconds(state.cfg))}"
        )
        if layer.outside_bed(state.cfg):
            state.log(f"[WARN] {p.name} draws outside the bed.")
    elif mode == "dir":
        state.cfg.output_dir = chosen_path
        state.log(f"Selected Output Folder: {chosen_path}")
    elif mode == "save_gcode":
        dest = Path(chosen_path)
        if not dest.suffix:
            dest = dest.with_suffix(".gcode")
        layer, state.pending_save_layer = state.pending_save_layer, None
        if layer is not None:
            export_single_layer_gcode(layer, dest)
        else:
            export_ordered_combined_gcode(dest)
    elif mode == "export_dir":
        export_visible_layers_to_folder(Path(chosen_path))
    elif mode == "open_project":
        open_project(Path(chosen_path))
    elif mode == "save_project":
        dest = Path(chosen_path)
        if not dest.suffix:
            dest = dest.with_suffix(project.EXTENSION)
        save_project(dest)


def save_project(dest: Path):
    cfg = state.cfg
    sanitize_config(cfg)
    with state.lock:
        order, colors = list(state.layer_order), dict(state.layer_colors)
    try:
        project.write(dest, project.encode(cfg, dest, order, colors))
    except OSError as e:
        state.log(f"[ERROR] Cannot save the project: {e}")
        return
    state.project_path = str(dest)
    state.log(f"[OK] Project saved: {dest}")


def open_project(path: Path):
    try:
        data = project.decode(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        state.log(f"[ERROR] Cannot open {path.name}: {e}")
        return
    cfg = state.cfg
    unused = project.apply_settings(cfg, data["settings"])
    cfg.layer_repeats = project.layer_repeats_from(data)
    cfg.layer_speeds = project.layer_speeds_from(data)
    if unused:
        state.log(f"[WARN] These saved values were not used: {', '.join(unused)}.")
    with state.lock:
        state.layers.clear()  # They belong to the old settings
        state.layer_order = project.layer_order_from(data)
        state.layer_colors = project.layer_colors_from(data)
    svg = project.find_svg(data, path)
    if svg is not None:
        select_svg(str(svg), keep_layout=True)
    else:
        cfg.svg_path = ""
        with state.lock:
            state.art = None
            state.art_loading = ""
        if data.get("svg"):
            state.log("[WARN] The SVG of this project is not found. Load it again.")
    state.history.reset(cfg)
    state.project_path = str(path)
    state.vp.needs_fit = True
    state.log(f"[OK] Project opened: {path.name}")


def select_svg(path: str, keep_layout: bool = False):
    """Load an SVG. keep_layout=True keeps the position (a project sets its own)."""
    cfg = state.cfg
    if (
        path != cfg.svg_path and not keep_layout
    ):  # The same file again keeps its position
        # A new drawing starts in the centre of the page, fitted to it
        cfg.auto_fit, cfg.art_scale, cfg.art_angle, cfg.art_dx, cfg.art_dy = (
            True,
            100.0,
            0.0,
            0.0,
            0.0,
        )
        with state.lock:
            state.layer_order = []  # The layer numbers of the old file do not apply
            state.layer_colors = {}
        cfg.layer_repeats = {}
        cfg.layer_speeds = {}
        state.history.reset(cfg)  # Undo must not go back to the old drawing
    cfg.svg_path = path
    with state.lock:
        state.art = None
        state.art_loading = path
    state.vp.view = "layout"
    state.log(f"Selected SVG: {path}")
    run_in_background(load_art_worker, path)


def load_art_worker(path: str):
    try:
        art = placement.load_artwork(path)
    except Exception as e:
        art = None
        state.log(f"[ERROR] Cannot read {Path(path).name}: {e}")
    with state.lock:
        if state.cfg.svg_path != path:
            return  # The user selected a different file during the read
        state.art = art
        state.art_loading = ""
    if art is not None and not art.layers:
        state.log(f"[WARN] {Path(path).name} has no lines to draw.")


def _wsl_powershell_dialog_worker(mode: str, default_name: str = "extruh_output.gcode"):
    try:
        if mode in ("dir", "export_dir"):
            desc = (
                "Select Output Folder"
                if mode == "dir"
                else "Select Folder to Export G-Code Layers"
            )
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$f = New-Object System.Windows.Forms.Form; $f.TopMost = $true; "
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                f"$d.Description = '{desc}'; "
                "if ($d.ShowDialog($f) -eq 'OK') { [Console]::Out.Write($d.SelectedPath) }"
            )
        elif mode in ("save_gcode", "save_project"):
            safe_name = default_name.replace("'", "")
            if mode == "save_gcode":
                title = "Save G-Code As"
                filt = "G-Code Files (*.gcode)|*.gcode|NC Files (*.nc)|*.nc|All Files (*.*)|*.*"
                ext = "gcode"
            else:
                title = "Save Project As"
                filt = "ExtruH Projects (*.extruh)|*.extruh|All Files (*.*)|*.*"
                ext = "extruh"
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$f = New-Object System.Windows.Forms.Form; $f.TopMost = $true; "
                "$d = New-Object System.Windows.Forms.SaveFileDialog; "
                f"$d.Title = '{title}'; "
                f"$d.Filter = '{filt}'; "
                f"$d.FileName = '{safe_name}'; $d.DefaultExt = '{ext}'; "
                "if ($d.ShowDialog($f) -eq 'OK') { [Console]::Out.Write($d.FileName) }"
            )
        else:
            if mode == "svg":
                filt = "SVG Files (*.svg)|*.svg|All Files (*.*)|*.*"
                title = "Select SVG"
            elif mode == "open_project":
                filt = "ExtruH Projects (*.extruh)|*.extruh|All Files (*.*)|*.*"
                title = "Open Project"
            else:
                filt = "G-Code Files (*.gcode;*.nc;*.gc)|*.gcode;*.nc;*.gc|All Files (*.*)|*.*"
                title = "Select G-Code"
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$f = New-Object System.Windows.Forms.Form; $f.TopMost = $true; "
                "$d = New-Object System.Windows.Forms.OpenFileDialog; "
                f"$d.Title = '{title}'; $d.Filter = '{filt}'; "
                "if ($d.ShowDialog($f) -eq 'OK') { [Console]::Out.Write($d.FileName) }"
            )

        # UTF-8 output, so paths with non-English characters stay correct
        utf8 = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", utf8 + ps_script],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        win_path = res.stdout.strip()
        if win_path:
            apply_picked_path(mode, win_to_wsl_path(win_path))
        elif res.returncode != 0:
            state.log(
                f"[WARN] Windows dialog unavailable ({res.stderr.strip()}). Opening built-in browser."
            )
            _open_fallback_picker(mode, default_name)
    except Exception as e:
        state.log(f"[WARN] WSL dialog failed ({e}). Opening built-in browser.")
        _open_fallback_picker(mode, default_name)
    finally:
        state.dialog_busy = False


def _default_gcode_filename(layer: GCodeLayerPreview | None = None) -> str:
    if layer is not None:
        return Path(layer.name).name
    stem = Path(state.cfg.svg_path).stem if state.cfg.svg_path else "extruh_plot"
    return f"{stem}_ordered.gcode"


def _default_project_filename() -> str:
    stem = Path(state.cfg.svg_path).stem if state.cfg.svg_path else "extruh_project"
    return stem + project.EXTENSION


def _open_fallback_picker(mode: str, default_name: str = "extruh_output.gcode"):
    p = state.picker
    p.mode = mode
    p.selected_name = ""
    p.save_filename = default_name
    if mode == "svg":
        p.extensions = (".svg",)
    elif mode in ("gcode", "save_gcode"):
        p.extensions = (".gcode", ".nc", ".gc")
    elif mode in ("open_project", "save_project"):
        p.extensions = (project.EXTENSION,)
    else:
        p.extensions = ()
    out_dir = Path(state.cfg.output_dir)
    svg_dir = Path(state.cfg.svg_path).parent if state.cfg.svg_path else None
    if mode in ("open_project", "save_project") and svg_dir and svg_dir.is_dir():
        p.current_dir = svg_dir
    elif mode in ("save_gcode", "export_dir") and out_dir.is_dir():
        p.current_dir = out_dir
    elif not p.current_dir.exists():
        p.current_dir = Path.home()
    p.active = True


def dialog_pending() -> bool:
    native = (
        state.open_svg_dialog,
        state.open_gcode_dialog,
        state.select_dir_dialog,
        state.save_gcode_dialog,
        state.export_dir_dialog,
        state.open_project_dialog,
        state.save_project_dialog,
    )
    return state.dialog_busy or any(d is not None for d in native)


def trigger_browse(mode: str, layer: GCodeLayerPreview | None = None):
    if dialog_pending():
        return
    if mode == "save_gcode":
        state.pending_save_layer = layer
    if mode == "save_gcode":
        default_name = _default_gcode_filename(layer)
    elif mode == "save_project":
        default_name = _default_project_filename()
    else:
        default_name = "extruh_output.gcode"

    if is_wsl() and shutil.which("powershell.exe"):
        state.dialog_busy = (
            True  # Set here, so a second click cannot open a second dialog
        )
        threading.Thread(
            target=_wsl_powershell_dialog_worker, args=(mode, default_name), daemon=True
        ).start()
        return
    if has_linux_pfd_backend():
        if mode == "svg":
            state.open_svg_dialog = pfd.open_file(
                "Select SVG", filters=["SVG Files", "*.svg"]
            )
        elif mode == "gcode":
            state.open_gcode_dialog = pfd.open_file(
                "Select G-Code", filters=["G-Code Files", "*.gcode *.nc *.gc"]
            )
        elif mode == "dir":
            state.select_dir_dialog = pfd.select_folder("Select Output Folder")
        elif mode == "export_dir":
            state.export_dir_dialog = pfd.select_folder(
                "Select Folder to Export G-Code Layers"
            )
        elif mode == "save_gcode":
            default_path = str(Path(state.cfg.output_dir) / default_name)
            state.save_gcode_dialog = pfd.save_file(
                "Save G-Code As", default_path, filters=["G-Code Files", "*.gcode *.nc"]
            )
        elif mode == "open_project":
            state.open_project_dialog = pfd.open_file(
                "Open Project", filters=["ExtruH Projects", "*" + project.EXTENSION]
            )
        elif mode == "save_project":
            folder = (
                Path(state.cfg.svg_path).parent if state.cfg.svg_path else Path.home()
            )
            state.save_project_dialog = pfd.save_file(
                "Save Project As",
                str(folder / default_name),
                filters=["ExtruH Projects", "*" + project.EXTENSION],
            )
        return
    _open_fallback_picker(mode, default_name)
