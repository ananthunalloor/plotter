#!/usr/bin/env python3
"""
ExtruH Studio — Blender-Inspired Desktop App for ExtruH A3 Pen Plotter
Stack: Python + uv + imgui-bundle (hello_imgui docking) + vpype + vpype-gcode
Features:
  - Multi-panel Blender-style docking workspace (2D Viewport, Outliner, Properties, Console)
  - 3 switchable Blender-inspired design themes (Blender Dark, Midnight Slate, Studio Light)
  - Interactive 2D A3 Bed Viewport (pan/zoom, mm grid, X/Y axes, per-layer G-code toolpaths)
  - Animated Toolpath Timeline Scrubber (0-100% playback with simulated pen head)
  - Plot Time & Ink Distance Estimator (draw mm, travel mm, pen lifts, ETA)
  - Pen Presets (JSON save/load for Micron, Sharpie, Fountain Pen, etc.)
  - Live Pi Zero W Machine Control & real-time pen crosshair overlay
  - WSL-safe file/folder picker + Console Copy/Clear Log
"""

import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, replace
from importlib.metadata import entry_points
from pathlib import Path

from imgui_bundle import hello_imgui, imgui, immapp, portable_file_dialogs as pfd


PRESETS_FILE = Path(__file__).resolve().parent / "pen_presets.json"

DEFAULT_PRESETS = {
    "Sakura Micron 0.3": {"pen_up_s": 120, "pen_down_s": 40, "dwell_sec": 0.15, "draw_feed": 2200, "travel_feed": 4000},
    "Sharpie Fine": {"pen_up_s": 120, "pen_down_s": 45, "dwell_sec": 0.12, "draw_feed": 2800, "travel_feed": 4500},
    "Fountain Pen": {"pen_up_s": 125, "pen_down_s": 38, "dwell_sec": 0.22, "draw_feed": 1500, "travel_feed": 3500},
}


MAX_LOG_LINES = 1000
CLEAN_MARKER = "; --- Pen Clean / Prime ---"
# The "occult" step needs the vpype-occult plugin.
OCCULT_AVAILABLE = any(ep.name == "occult" for ep in entry_points(group="vpype.plugins"))


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass
class GCodeLayerPreview:
    name: str
    filepath: str
    visible: bool = True
    color: tuple[float, float, float, float] = (0.28, 0.65, 0.95, 1.0)
    # Segments: list of ((x1, y1), (x2, y2), is_draw)
    segments: list[tuple[tuple[float, float], tuple[float, float], bool]] = field(
        default_factory=list
    )
    draw_mm: float = 0.0
    travel_mm: float = 0.0
    pen_lifts: int = 0
    # Drawn area as (min_x, max_x, min_y, max_y). None if the pen never draws.
    bounds: tuple[float, float, float, float] | None = None

    def eta_seconds(self, cfg: "PlotterConfig") -> float:
        """Calculated on demand, so it follows the current feed and dwell settings."""
        return (
            self.draw_mm / max(100, cfg.draw_feed) * 60.0
            + self.travel_mm / max(100, cfg.travel_feed) * 60.0
            + self.pen_lifts * cfg.dwell_sec * 2.0
        )

    def outside_bed(self, cfg: "PlotterConfig") -> bool:
        if not self.bounds:
            return False
        x0, x1, y0, y1 = self.bounds
        return x0 < -0.5 or y0 < -0.5 or x1 > cfg.bed_width + 0.5 or y1 > cfg.bed_height + 0.5


@dataclass
class PlotterConfig:
    svg_path: str = ""
    output_dir: str = str(Path.home() / "Desktop")
    pi_server_url: str = "http://extruh.local:5000"

    # ExtruH A3 defaults (mm)
    bed_width: float = 420.0
    bed_height: float = 297.0
    auto_fit: bool = True
    margin_mm: float = 10.0

    # grblHAL Servo settings
    pen_up_s: int = 120
    pen_down_s: int = 40
    dwell_sec: float = 0.15
    draw_feed: int = 2500
    travel_feed: int = 4000
    return_zero: bool = True
    park_x: float = 210.0
    park_y: float = 10.0
    clean_x: float = 10.0
    clean_y: float = 10.0
    auto_clean_pen: bool = False

    # vpype pipeline options
    linemerge: bool = True
    linesort: bool = True
    reloop: bool = True
    occult: bool = False
    splitall: bool = False
    split_layers: bool = True


LAYER_PALETTE = [
    (0.32, 0.72, 1.00, 1.0),  # Blender Blue
    (0.95, 0.55, 0.18, 1.0),  # Blender Orange
    (0.35, 0.85, 0.48, 1.0),  # Emerald
    (0.92, 0.34, 0.42, 1.0),  # Crimson
    (0.75, 0.48, 0.95, 1.0),  # Violet
    (0.95, 0.82, 0.25, 1.0),  # Amber
]


@dataclass
class ViewportState:
    zoom: float = 1.6              # pixels per mm
    pan_x: float = 40.0            # screen offset X
    pan_y: float = 40.0            # screen offset Y
    show_grid: bool = True
    show_travels: bool = True
    show_margins: bool = True
    cursor_mm: tuple[float, float] = (0.0, 0.0)
    needs_fit: bool = True
    auto_view: bool = True         # Refit on resize until the user pans or zooms
    canvas_key: tuple = ()
    scrub_pct: float = 1.0         # 0.0..1.0 timeline scrubber
    playing: bool = False


@dataclass
class PiLiveState:
    poll_enabled: bool = False
    connected: bool = False
    machine_state: str = "Offline"
    wpos: tuple[float, float] = (0.0, 0.0)
    sent: int = 0
    total: int = 0


@dataclass
class FallbackPickerState:
    active: bool = False
    mode: str = "svg"              # "svg" | "gcode" | "dir" | "save_gcode" | "export_dir"
    current_dir: Path = field(default_factory=Path.home)
    selected_name: str = ""
    save_filename: str = "extruh_output.gcode"
    extensions: tuple[str, ...] = ()


@dataclass
class AppState:
    cfg: PlotterConfig = field(default_factory=PlotterConfig)
    vp: ViewportState = field(default_factory=ViewportState)
    pi: PiLiveState = field(default_factory=PiLiveState)
    picker: FallbackPickerState = field(default_factory=FallbackPickerState)
    presets: dict[str, dict] = field(default_factory=lambda: dict(DEFAULT_PRESETS))
    preset_name_input: str = "Custom Pen"
    theme_name: str = "Blender Dark"
    logs: list[str] = field(
        default_factory=lambda: [
            "[ExtruH Studio] Ready. Load an SVG or .gcode file to preview."
        ]
    )
    copy_feedback_until: float = 0.0
    is_running: bool = False
    dialog_busy: bool = False
    layers: list[GCodeLayerPreview] = field(default_factory=list)
    open_svg_dialog: pfd.open_file | None = None
    open_gcode_dialog: pfd.open_file | None = None
    select_dir_dialog: pfd.select_folder | None = None
    save_gcode_dialog: pfd.save_file | None = None
    export_dir_dialog: pfd.select_folder | None = None
    pending_save_layer: GCodeLayerPreview | None = None  # None = all visible layers
    lock: threading.RLock = field(default_factory=threading.RLock)

    def log(self, msg: str):
        with self.lock:
            self.logs.append(msg)
            del self.logs[:-MAX_LOG_LINES]


state = AppState()


def load_presets():
    if PRESETS_FILE.is_file():
        try:
            data = json.loads(PRESETS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                state.presets.update(data)
        except Exception as e:
            state.log(f"[WARN] Could not load presets: {e}")


def save_presets():
    try:
        PRESETS_FILE.write_text(json.dumps(state.presets, indent=2), encoding="utf-8")
    except Exception as e:
        state.log(f"[ERROR] Could not save presets: {e}")


def sanitize_config(cfg: PlotterConfig):
    """Keep the settings in a safe range. Bad values give bad G-code."""
    def clamp(v, low, high):
        return low if not math.isfinite(v) else min(max(v, low), high)

    cfg.bed_width = clamp(cfg.bed_width, 50.0, 2000.0)
    cfg.bed_height = clamp(cfg.bed_height, 50.0, 2000.0)
    cfg.margin_mm = clamp(cfg.margin_mm, 0.0, min(cfg.bed_width, cfg.bed_height) / 2 - 5.0)
    cfg.dwell_sec = clamp(cfg.dwell_sec, 0.0, 10.0)
    cfg.draw_feed = int(clamp(cfg.draw_feed, 100, 20000))
    cfg.travel_feed = int(clamp(cfg.travel_feed, 100, 20000))
    cfg.park_x = clamp(cfg.park_x, 0.0, cfg.bed_width)
    cfg.park_y = clamp(cfg.park_y, 0.0, cfg.bed_height)
    # The clean pattern is 12 x 6 mm
    cfg.clean_x = clamp(cfg.clean_x, 0.0, cfg.bed_width - 12.0)
    cfg.clean_y = clamp(cfg.clean_y, 0.0, cfg.bed_height - 6.0)


def format_duration(sec: float) -> str:
    s = int(round(sec))
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else f"{m}m {s:02d}s"


# ---------------------------------------------------------------------------
# WSL-Safe File & Folder Dialogs
# ---------------------------------------------------------------------------
def is_wsl() -> bool:
    return (
        "microsoft" in platform.release().lower()
        or os.path.exists("/proc/sys/fs/binfmt_misc/WSLInterop")
    )


def has_linux_pfd_backend() -> bool:
    if sys.platform != "linux":
        return True
    return any(shutil.which(cmd) for cmd in ("zenity", "kdialog", "matedialog", "qarma"))


def _win_to_wsl_path(win_path: str) -> str:
    try:
        out = subprocess.check_output(
            ["wslpath", "-u", win_path], text=True, stderr=subprocess.DEVNULL
        ).strip()
        return out or win_path
    except Exception:
        return win_path


def _apply_picked_path(mode: str, chosen_path: str):
    if not chosen_path:
        return
    try:
        _use_path(mode, chosen_path)
    except Exception as e:  # An error here must not close the app
        state.log(f"[ERROR] {e}")


def _use_path(mode: str, chosen_path: str):
    if mode == "svg":
        state.cfg.svg_path = chosen_path
        state.log(f"Selected SVG: {chosen_path}")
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
        state.log(
            f"Loaded {p.name}: {len(layer.segments)} segs, "
            f"{layer.draw_mm/1000:.2f}m draw, ETA {format_duration(layer.eta_seconds(state.cfg))}"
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


def _wsl_powershell_dialog_worker(mode: str, default_name: str = "extruh_output.gcode"):
    try:
        if mode in ("dir", "export_dir"):
            desc = "Select Output Folder" if mode == "dir" else "Select Folder to Export G-Code Layers"
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$f = New-Object System.Windows.Forms.Form; $f.TopMost = $true; "
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                f"$d.Description = '{desc}'; "
                "if ($d.ShowDialog($f) -eq 'OK') { [Console]::Out.Write($d.SelectedPath) }"
            )
        elif mode == "save_gcode":
            safe_name = default_name.replace("'", "")
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$f = New-Object System.Windows.Forms.Form; $f.TopMost = $true; "
                "$d = New-Object System.Windows.Forms.SaveFileDialog; "
                "$d.Title = 'Save G-Code As'; "
                "$d.Filter = 'G-Code Files (*.gcode)|*.gcode|NC Files (*.nc)|*.nc|All Files (*.*)|*.*'; "
                f"$d.FileName = '{safe_name}'; $d.DefaultExt = 'gcode'; "
                "if ($d.ShowDialog($f) -eq 'OK') { [Console]::Out.Write($d.FileName) }"
            )
        else:
            if mode == "svg":
                filt = "SVG Files (*.svg)|*.svg|All Files (*.*)|*.*"
                title = "Select SVG"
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
            _apply_picked_path(mode, _win_to_wsl_path(win_path))
        elif res.returncode != 0:
            state.log(f"[WARN] Windows dialog unavailable ({res.stderr.strip()}). Opening built-in browser.")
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


def _open_fallback_picker(mode: str, default_name: str = "extruh_output.gcode"):
    p = state.picker
    p.mode = mode
    p.selected_name = ""
    p.save_filename = default_name
    if mode == "svg":
        p.extensions = (".svg",)
    elif mode in ("gcode", "save_gcode"):
        p.extensions = (".gcode", ".nc", ".gc")
    else:
        p.extensions = ()
    out_dir = Path(state.cfg.output_dir)
    if mode in ("save_gcode", "export_dir") and out_dir.is_dir():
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
    )
    return state.dialog_busy or any(d is not None for d in native)


def trigger_browse(mode: str, layer: GCodeLayerPreview | None = None):
    if dialog_pending():
        return
    if mode == "save_gcode":
        state.pending_save_layer = layer
    default_name = _default_gcode_filename(layer) if mode == "save_gcode" else "extruh_output.gcode"

    if is_wsl() and shutil.which("powershell.exe"):
        state.dialog_busy = True  # Set here, so a second click cannot open a second dialog
        threading.Thread(
            target=_wsl_powershell_dialog_worker, args=(mode, default_name), daemon=True
        ).start()
        return
    if has_linux_pfd_backend():
        if mode == "svg":
            state.open_svg_dialog = pfd.open_file("Select SVG", filters=["SVG Files", "*.svg"])
        elif mode == "gcode":
            state.open_gcode_dialog = pfd.open_file(
                "Select G-Code", filters=["G-Code Files", "*.gcode *.nc *.gc"]
            )
        elif mode == "dir":
            state.select_dir_dialog = pfd.select_folder("Select Output Folder")
        elif mode == "export_dir":
            state.export_dir_dialog = pfd.select_folder("Select Folder to Export G-Code Layers")
        elif mode == "save_gcode":
            default_path = str(Path(state.cfg.output_dir) / default_name)
            state.save_gcode_dialog = pfd.save_file(
                "Save G-Code As", default_path, filters=["G-Code Files", "*.gcode *.nc"]
            )
        return
    _open_fallback_picker(mode, default_name)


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
    imgui.set_next_window_pos(view.get_center(), imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5))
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

    rows_below = 2 if p.mode == "save_gcode" else 1
    footer = imgui.get_frame_height_with_spacing() * rows_below
    imgui.begin_child("picker_list", imgui.ImVec2(0, -footer), imgui.ChildFlags_.borders)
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
                elif not is_dir and p.mode == "save_gcode":
                    p.save_filename = entry.name
                elif not is_dir and double:
                    _apply_picked_path(p.mode, str(entry))
                    imgui.close_current_popup()
    except OSError as e:
        imgui.text_wrapped(f"Cannot read this folder: {e}")
    imgui.end_child()

    if p.mode in ("dir", "export_dir"):
        btn_lbl = "Select This Folder" if p.mode == "dir" else "Export Here"
        choice = button_row([btn_lbl, "Cancel"])
        if choice == btn_lbl:
            target = p.current_dir / p.selected_name if p.selected_name else p.current_dir
            _apply_picked_path(p.mode, str(target if _is_dir(target) else p.current_dir))
    elif p.mode == "save_gcode":
        imgui.set_next_item_width(-1)
        _, p.save_filename = imgui.input_text("##filename", p.save_filename)
        name = p.save_filename.strip()
        choice = button_row(["Save", "Cancel"], disabled=() if name else ("Save",))
        if choice == "Save":
            _apply_picked_path("save_gcode", str(p.current_dir / name))
    else:
        chosen = p.current_dir / p.selected_name if p.selected_name else None
        can_open = chosen is not None and not _is_dir(chosen)
        choice = button_row(["Open", "Cancel"], disabled=() if can_open else ("Open",))
        if choice == "Open":
            _apply_picked_path(p.mode, str(chosen))

    if choice:
        imgui.close_current_popup()
    imgui.end_popup()


# ---------------------------------------------------------------------------
# Blender-Inspired Themes
# ---------------------------------------------------------------------------
THEMES = {
    "Blender Dark": {
        "window_bg": (0.19, 0.19, 0.19, 1.0),
        "child_bg": (0.15, 0.15, 0.15, 1.0),
        "frame_bg": (0.25, 0.25, 0.25, 1.0),
        "frame_hover": (0.31, 0.31, 0.31, 1.0),
        "header": (0.24, 0.24, 0.24, 1.0),
        "accent": (0.28, 0.45, 0.70, 1.0),
        "accent_hover": (0.34, 0.53, 0.80, 1.0),
        "orange": (0.90, 0.50, 0.14, 1.0),
        "text": (0.90, 0.90, 0.90, 1.0),
        "text_dim": (0.58, 0.58, 0.58, 1.0),
        "border": (0.11, 0.11, 0.11, 1.0),
        "vp_bg": (0.12, 0.12, 0.12, 1.0),
        "vp_paper": (0.16, 0.16, 0.17, 1.0),
        "vp_grid": (0.22, 0.22, 0.23, 0.8),
        "vp_travel": (0.85, 0.45, 0.15, 0.25),
    },
    "Midnight Slate": {
        "window_bg": (0.11, 0.12, 0.15, 1.0),
        "child_bg": (0.08, 0.09, 0.12, 1.0),
        "frame_bg": (0.16, 0.18, 0.22, 1.0),
        "frame_hover": (0.21, 0.24, 0.30, 1.0),
        "header": (0.15, 0.17, 0.21, 1.0),
        "accent": (0.18, 0.62, 0.72, 1.0),
        "accent_hover": (0.24, 0.72, 0.82, 1.0),
        "orange": (0.95, 0.65, 0.18, 1.0),
        "text": (0.92, 0.94, 0.97, 1.0),
        "text_dim": (0.55, 0.60, 0.68, 1.0),
        "border": (0.06, 0.07, 0.09, 1.0),
        "vp_bg": (0.07, 0.08, 0.10, 1.0),
        "vp_paper": (0.11, 0.12, 0.15, 1.0),
        "vp_grid": (0.17, 0.20, 0.25, 0.85),
        "vp_travel": (0.95, 0.65, 0.20, 0.25),
    },
    "Studio Light": {
        "window_bg": (0.86, 0.86, 0.86, 1.0),
        "child_bg": (0.81, 0.81, 0.81, 1.0),
        "frame_bg": (0.94, 0.94, 0.94, 1.0),
        "frame_hover": (0.98, 0.98, 0.98, 1.0),
        "header": (0.78, 0.78, 0.78, 1.0),
        "accent": (0.22, 0.46, 0.78, 1.0),
        "accent_hover": (0.28, 0.54, 0.88, 1.0),
        "orange": (0.88, 0.44, 0.10, 1.0),
        "text": (0.12, 0.12, 0.12, 1.0),
        "text_dim": (0.42, 0.42, 0.42, 1.0),
        "border": (0.68, 0.68, 0.68, 1.0),
        "vp_bg": (0.75, 0.76, 0.78, 1.0),
        "vp_paper": (0.97, 0.97, 0.96, 1.0),
        "vp_grid": (0.85, 0.86, 0.88, 0.9),
        "vp_travel": (0.85, 0.40, 0.10, 0.30),
    },
}


def apply_theme(name: str | None = None):
    if name:
        state.theme_name = name
    t = THEMES[state.theme_name]
    s = imgui.get_style()

    # Start from a complete palette, so no colors stay from another theme
    if state.theme_name == "Studio Light":
        imgui.style_colors_light()
    else:
        imgui.style_colors_dark()

    s.window_rounding = 4.0
    s.child_rounding = 4.0
    s.frame_rounding = 4.0
    s.popup_rounding = 4.0
    s.grab_rounding = 3.0
    s.tab_rounding = 4.0
    s.scrollbar_rounding = 6.0
    s.window_padding = imgui.ImVec2(12, 10)
    s.frame_padding = imgui.ImVec2(8, 5)
    s.item_spacing = imgui.ImVec2(8, 7)
    s.item_inner_spacing = imgui.ImVec2(8, 4)
    s.cell_padding = imgui.ImVec2(4, 3)
    s.scrollbar_size = 14.0
    s.window_border_size = 1.0
    s.child_border_size = 1.0
    s.frame_border_size = 0.0

    def c(rgba):
        return imgui.ImVec4(*rgba)

    Col = imgui.Col_
    s.set_color_(Col.window_bg, c(t["window_bg"]))
    s.set_color_(Col.child_bg, c(t["child_bg"]))
    s.set_color_(Col.popup_bg, c(t["window_bg"]))
    s.set_color_(Col.border, c(t["border"]))
    s.set_color_(Col.separator, c(t["frame_hover"]))
    s.set_color_(Col.frame_bg, c(t["frame_bg"]))
    s.set_color_(Col.frame_bg_hovered, c(t["frame_hover"]))
    s.set_color_(Col.frame_bg_active, c(t["accent"]))
    s.set_color_(Col.title_bg, c(t["child_bg"]))
    s.set_color_(Col.title_bg_active, c(t["header"]))
    s.set_color_(Col.title_bg_collapsed, c(t["child_bg"]))
    s.set_color_(Col.menu_bar_bg, c(t["child_bg"]))
    s.set_color_(Col.header, c(t["header"]))
    s.set_color_(Col.header_hovered, c(t["accent"]))
    s.set_color_(Col.header_active, c(t["accent_hover"]))
    s.set_color_(Col.button, c(t["frame_bg"]))
    s.set_color_(Col.button_hovered, c(t["accent"]))
    s.set_color_(Col.button_active, c(t["accent_hover"]))
    s.set_color_(Col.tab, c(t["child_bg"]))
    s.set_color_(Col.tab_hovered, c(t["accent_hover"]))
    s.set_color_(Col.tab_selected, c(t["accent"]))
    s.set_color_(Col.tab_dimmed, c(t["child_bg"]))
    s.set_color_(Col.tab_dimmed_selected, c(t["header"]))
    s.set_color_(Col.check_mark, c(t["orange"]))
    s.set_color_(Col.slider_grab, c(t["accent"]))
    s.set_color_(Col.slider_grab_active, c(t["orange"]))
    s.set_color_(Col.text, c(t["text"]))
    s.set_color_(Col.text_disabled, c(t["text_dim"]))


# ---------------------------------------------------------------------------
# Color Helpers (SVG Stroke Extraction & Hex Conversion)
# ---------------------------------------------------------------------------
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

    if abs(luma(rgba) - luma(paper)) >= 0.15:
        return rgba
    target = 1.0 if luma(paper) < 0.5 else 0.0
    return tuple(v + (target - v) * 0.6 for v in rgba[:3]) + (rgba[3],)


# ---------------------------------------------------------------------------
# G-Code Parser & Plot Time / Ink Distance Estimator
# ---------------------------------------------------------------------------
WORD_RE = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
PAREN_RE = re.compile(r"\([^)]*\)")


def parse_gcode_file(
    filepath: Path,
    color_idx: int,
    override_color: tuple[float, float, float, float] | None = None,
) -> GCodeLayerPreview:
    """Read G-code into preview segments. Positions are in mm."""
    segments = []
    x = y = 0.0
    off_x = off_y = 0.0  # Origin offset from G92 or G10 L20
    pen_down = False
    absolute = True
    unit = 1.0           # 25.4 after G20
    motion = 0           # G0..G3 stay active until a new one appears
    draw_mm = 0.0
    travel_mm = 0.0
    pen_lifts = 0

    pen_mid = (state.cfg.pen_up_s + state.cfg.pen_down_s) / 2.0
    down_is_lower = state.cfg.pen_down_s < state.cfg.pen_up_s

    embedded_color = None
    try:
        with open(filepath, "r", encoding="utf-8-sig", errors="ignore") as f:
            for raw in f:
                if embedded_color is None and ";" in raw and "color" in raw.lower():
                    embedded_color = hex_to_rgba(raw.split(";", 1)[1])
                line = PAREN_RE.sub(" ", raw.split(";")[0]).strip().upper()
                if not line or line.startswith("$"):
                    continue
                words = WORD_RE.findall(line)
                # Compare numbers, so that G1 and G01 are the same
                gcodes = {float(v) for k, v in words if k == "G"}
                mcodes = {float(v) for k, v in words if k == "M"}
                args = {k: float(v) for k, v in words if k not in "GM"}

                if 20 in gcodes:
                    unit = 25.4
                if 21 in gcodes:
                    unit = 1.0
                if 90 in gcodes:
                    absolute = True
                if 91 in gcodes:
                    absolute = False
                if mcodes & {3, 4} and "S" in args:
                    new_down = (args["S"] < pen_mid) if down_is_lower else (args["S"] > pen_mid)
                    if pen_down and not new_down:
                        pen_lifts += 1
                    pen_down = new_down
                if 5 in mcodes:
                    if pen_down:
                        pen_lifts += 1
                    pen_down = False
                for g in (0, 1, 2, 3):
                    if g in gcodes:
                        motion = g

                if gcodes & {10, 92}:  # Sets the origin. It is not a move.
                    if "X" in args:
                        off_x = x - args["X"] * unit
                    if "Y" in args:
                        off_y = y - args["Y"] * unit
                    continue
                if gcodes & {4, 28, 30, 53} or ("X" not in args and "Y" not in args):
                    continue

                if absolute:
                    nx = off_x + args["X"] * unit if "X" in args else x
                    ny = off_y + args["Y"] * unit if "Y" in args else y
                else:
                    nx = x + args.get("X", 0.0) * unit
                    ny = y + args.get("Y", 0.0) * unit
                if nx != x or ny != y:
                    dist = math.hypot(nx - x, ny - y)
                    is_draw = pen_down and motion != 0  # Arcs show as straight lines
                    if is_draw:
                        draw_mm += dist
                    else:
                        travel_mm += dist
                    segments.append(((x, y), (nx, ny), is_draw))
                    x, y = nx, ny
    except Exception as e:
        state.log(f"[ERROR] Failed parsing {filepath.name}: {e}")

    drawn = [p for a, b, is_draw in segments if is_draw for p in (a, b)]
    bounds = None
    if drawn:
        xs = [p[0] for p in drawn]
        ys = [p[1] for p in drawn]
        bounds = (min(xs), max(xs), min(ys), max(ys))

    final_color = override_color or embedded_color or LAYER_PALETTE[color_idx % len(LAYER_PALETTE)]
    return GCodeLayerPreview(
        name=filepath.name,
        filepath=str(filepath),
        visible=True,
        color=final_color,
        segments=segments,
        draw_mm=draw_mm,
        travel_mm=travel_mm,
        pen_lifts=pen_lifts,
        bounds=bounds,
    )


# ---------------------------------------------------------------------------
# vpype Worker & Pi Server Communication
# ---------------------------------------------------------------------------
def _clean_scribble_gcode(cfg: PlotterConfig) -> str:
    cx, cy = cfg.clean_x, cfg.clean_y
    return (
        f"{CLEAN_MARKER}\n"
        f"M3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
        f"G0 F{cfg.travel_feed} X{cx:.2f} Y{cy:.2f}\n"
        f"M3 S{cfg.pen_down_s}\nG4 P{cfg.dwell_sec:.2f}\n"
        f"G1 F{cfg.draw_feed} X{cx + 12.0:.2f} Y{cy:.2f}\n"
        f"G1 F{cfg.draw_feed} X{cx:.2f} Y{cy + 3.0:.2f}\n"
        f"G1 F{cfg.draw_feed} X{cx + 12.0:.2f} Y{cy + 3.0:.2f}\n"
        f"G1 F{cfg.draw_feed} X{cx:.2f} Y{cy + 6.0:.2f}\n"
        f"M3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
    )


def build_vpype_toml(cfg: PlotterConfig) -> str:
    doc_end = f"M3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
    if cfg.return_zero:
        doc_end += "G0 X0 Y0\n"

    clean_block = _clean_scribble_gcode(cfg) if cfg.auto_clean_pen else ""
    layer_start = (
        clean_block
        if cfg.split_layers
        else (
            f"; --- Pen Change ---\nM3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
            f"G0 F{cfg.travel_feed} X{cfg.park_x:.2f} Y{cfg.park_y:.2f}\n"
            f"M0 ; Swap pen and resume\n"
            + clean_block
        )
    )

    # vpype knows the stroke color of each layer. Keep it in the file for the preview.
    layer_start = "; color: {vp_color}\n" + layer_start

    return f"""
[gwrite.extruh]
unit = "mm"
vertical_flip = true
invert_y = false
document_start = \"\"\"G21 ; mm
G90 ; absolute
$1=255 ; lock steppers for multi-layer registration
M3 S{cfg.pen_up_s}
G4 P{cfg.dwell_sec:.2f}
\"\"\"
layer_start = \"\"\"{layer_start}\"\"\"
segment_first = \"\"\"G0 F{cfg.travel_feed} X{{x:.3f}} Y{{y:.3f}}
M3 S{cfg.pen_down_s}
G4 P{cfg.dwell_sec:.2f}
\"\"\"
segment = "G1 F{cfg.draw_feed} X{{x:.3f}} Y{{y:.3f}}\\n"
line_end = \"\"\"M3 S{cfg.pen_up_s}
G4 P{cfg.dwell_sec:.2f}
\"\"\"
document_end = \"\"\"{doc_end}\"\"\"

[gwrite.extruh.default_values]
vp_color = "none"
"""


def run_vpype_worker(cfg: PlotterConfig):
    state.is_running = True
    state.log("--- Starting vpype pipeline ---")
    try:
        _run_vpype(cfg)
    except Exception as e:
        state.log(f"[ERROR] vpype pipeline failed: {e}")
    finally:
        state.is_running = False


def _run_vpype(cfg: PlotterConfig):
    sanitize_config(cfg)
    svg = Path(cfg.svg_path)
    if not svg.is_file():
        state.log(f"[ERROR] SVG file not found: {svg}")
        return
    out_dir = Path(cfg.output_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    # vpype reads {...} and %...% in its arguments as expressions. A file name
    # such as "art {v2}.svg" then fails, so vpype works on copies with safe names.
    # A new folder for each run also keeps old layer files out of the result.
    with tempfile.TemporaryDirectory(prefix="extruh_") as tmp_name:
        tmp = Path(tmp_name)
        shutil.copyfile(svg, tmp / "input.svg")
        (tmp / "profile.toml").write_text(build_vpype_toml(cfg), encoding="utf-8")

        steps = ["read", str(tmp / "input.svg")]
        if cfg.auto_fit:
            steps += ["layout"]
            if cfg.bed_width >= cfg.bed_height:
                steps += ["--landscape"]  # Without this, "layout" turns the page to portrait
            steps += [
                "--fit-to-margins",
                f"{cfg.margin_mm}mm",
                f"{cfg.bed_width}mmx{cfg.bed_height}mm",
            ]
        if cfg.occult and OCCULT_AVAILABLE:
            steps += ["occult"]
        if cfg.splitall:
            steps += ["splitall"]
        if cfg.linemerge:
            steps += ["linemerge"]
        if cfg.linesort:
            steps += ["linesort"]
        if cfg.reloop:
            steps += ["reloop"]
        if cfg.split_layers:
            steps += ["forlayer", "gwrite", "--profile", "extruh", str(tmp / "layer_%_lid%.gcode"), "end"]
        else:
            steps += ["gwrite", "--profile", "extruh", str(tmp / "combined.gcode")]

        shown = " ".join(steps).replace(str(tmp / "input.svg"), svg.name).replace(str(tmp) + os.sep, "")
        state.log(f"$ vpype {shown}")
        cmd = [sys.executable, "-m", "vpype_cli", "--config", str(tmp / "profile.toml"), *steps]
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace"
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip():
                state.log(line.rstrip())
        proc.wait()
        if proc.returncode != 0:
            state.log(f"[ERROR] vpype exited with code {proc.returncode}")
            return

        if cfg.split_layers:
            made = sorted(tmp.glob("layer_*.gcode"), key=lambda p: int(p.stem.split("_")[1]))
            targets = [(p, out_dir / f"{svg.stem}_{p.name}") for p in made]
        else:
            targets = [(tmp / "combined.gcode", out_dir / f"{svg.stem}_combined.gcode")]
        files = []
        for source, dest in targets:
            if source.exists():
                shutil.move(str(source), str(dest))
                files.append(dest)

    parsed = [parse_gcode_file(f, i) for i, f in enumerate(files)]
    with state.lock:
        state.layers = parsed
    state.vp.needs_fit = True
    state.vp.scrub_pct = 1.0
    if not parsed:
        state.log("[WARN] vpype made no output. The SVG has no lines to draw.")
        return
    total_eta = sum(l.eta_seconds(cfg) for l in parsed)
    state.log(
        f"[OK] Loaded {len(parsed)} layer(s) into 2D Viewport "
        f"(Total ETA: {format_duration(total_eta)})."
    )
    for layer in parsed:
        if layer.outside_bed(cfg):
            state.log(f"[WARN] {layer.name} draws outside the bed.")


def _rgba_to_hex(rgba: tuple[float, float, float, float]) -> str:
    r, g, b, _ = rgba
    return f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"


def export_single_layer_gcode(layer: GCodeLayerPreview, dest_path: Path) -> Path | None:
    """Save a single layer's G-code to dest_path, embedding its assigned color comment."""
    try:
        body = Path(layer.filepath).read_text(encoding="utf-8", errors="ignore")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        header = f"; ExtruH Layer: {layer.name} | Color: {_rgba_to_hex(layer.color)}\n"
        dest_path.write_text(header + body, encoding="utf-8", newline="\n")
        state.log(f"[OK] Saved layer G-code: {dest_path}")
        return dest_path
    except Exception as e:
        state.log(f"[ERROR] Failed saving {layer.name}: {e}")
        return None


def export_visible_layers_to_folder(dest_dir: Path) -> list[Path]:
    """Export all visible layers in their current Outliner order as numbered .gcode files."""
    with state.lock:
        visible = [l for l in state.layers if l.visible]
    if not visible:
        state.log("[WARN] No visible layers to export.")
        return []

    saved: list[Path] = []
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        # Read every source first. A new file can have the same name as a source.
        bodies = [Path(l.filepath).read_text(encoding="utf-8", errors="ignore") for l in visible]
        for idx, (layer, body) in enumerate(zip(visible, bodies), start=1):
            # Remove only the two-digit number that an earlier export added
            clean_name = re.sub(r"^\d{2}_", "", Path(layer.name).name)
            out_path = dest_dir / f"{idx:02d}_{clean_name}"
            if not out_path.suffix:
                out_path = out_path.with_suffix(".gcode")
            header = f"; ExtruH Layer {idx}: {layer.name} | Color: {_rgba_to_hex(layer.color)}\n"
            out_path.write_text(header + body, encoding="utf-8", newline="\n")
            saved.append(out_path)
    except Exception as e:
        state.log(f"[ERROR] Export stopped after {len(saved)} file(s): {e}")
        return saved
    state.log(f"[OK] Exported {len(saved)} ordered layer file(s) to {dest_dir}")
    return saved


def export_ordered_combined_gcode(dest_path: Path | None = None) -> Path | None:
    """Combine visible layers in their current Outliner order into one multi-color .gcode file."""
    cfg = state.cfg
    sanitize_config(cfg)
    with state.lock:
        visible = [l for l in state.layers if l.visible]
    if not visible:
        state.log("[WARN] No visible layers to export.")
        return None

    if dest_path is None:
        stem = Path(cfg.svg_path).stem if cfg.svg_path else "extruh_ordered"
        out_path = Path(cfg.output_dir) / f"{stem}_ordered_combined.gcode"
    else:
        out_path = dest_path

    clean_block = _clean_scribble_gcode(cfg) if cfg.auto_clean_pen else ""
    chunks: list[str] = [
        f"; ExtruH Ordered Combined G-Code ({len(visible)} layers)\n",
        f"G21 ; mm\nG90 ; absolute\n$1=255 ; lock steppers\nM3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n",
    ]

    try:
        for idx, layer in enumerate(visible):
            hex_col = _rgba_to_hex(layer.color)
            body = Path(layer.filepath).read_text(encoding="utf-8", errors="ignore")
            chunks.append(f"\n; === Layer {idx + 1}: {layer.name} | Color: {hex_col} ===\n")
            if idx > 0:
                chunks.append(
                    f"; --- Pen Change ---\n"
                    f"M3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
                    f"G0 F{cfg.travel_feed} X{cfg.park_x:.2f} Y{cfg.park_y:.2f}\n"
                    f"M0 ; Swap to {layer.name} ({hex_col}) and resume\n"
                )
            if clean_block and CLEAN_MARKER not in body:  # A layer file can have it already
                chunks.append(clean_block)
            chunks.append(body.rstrip() + "\n")

        chunks.append(f"\nM3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n")
        if cfg.return_zero:
            chunks.append("G0 X0 Y0\n")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("".join(chunks), encoding="utf-8", newline="\n")
    except Exception as e:  # Do not save a file with a missing layer
        state.log(f"[ERROR] Combined export failed: {e}")
        return None
    state.log(f"[OK] Exported ordered combined G-code: {out_path}")
    return out_path


def _pi_request(req: urllib.request.Request, timeout: float) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:  # The server gives the reason in the body
        try:
            detail = json.loads(e.read().decode("utf-8"))
            reason = detail.get("error") or detail.get("message")
        except Exception:
            reason = None
        raise RuntimeError(reason or f"HTTP {e.code}") from e


def upload_to_pi_worker(filepath: str, base_url: str):
    path = Path(filepath)
    boundary = "----ExtruHStudioBoundary"
    try:
        file_bytes = path.read_bytes()
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8") + file_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

        req = urllib.request.Request(
            base_url.rstrip("/") + "/upload",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        # A large file to a Pi Zero W over Wi-Fi can take much more than 5 s
        data = _pi_request(req, timeout=60)
        state.log(f"[Pi Server] {data.get('message', 'Upload OK')}")
    except Exception as e:
        state.log(f"[Pi Server ERROR] Upload of {path.name}: {e}")


def pi_post_worker(endpoint: str, payload: dict | None = None):
    try:
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers = {"Content-Type": "application/json"}
        else:
            data = b""
            headers = {}
        url = state.cfg.pi_server_url.rstrip("/") + endpoint
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        reply = _pi_request(req, timeout=5)
        # The server answers 200 also when it refuses, so read the answer
        if False in (reply.get("ok"), reply.get("started"), reply.get("traced")):
            state.log(
                f"[Pi Server ERROR] {endpoint} was refused. "
                "Check that the machine is connected and not busy."
            )
        else:
            state.log(f"[Pi Server] {endpoint}: OK")
    except Exception as e:
        state.log(f"[Pi Server ERROR] {endpoint}: {e}")


def pi_poll_loop():
    while True:
        if state.pi.poll_enabled:
            url = state.cfg.pi_server_url.rstrip("/") + "/status"
            try:
                with urllib.request.urlopen(url, timeout=1.2) as resp:
                    d = json.loads(resp.read().decode("utf-8"))
                    state.pi.connected = bool(d.get("connected", False))
                    state.pi.machine_state = str(d.get("state", "Unknown"))
                    wpos = d.get("wpos", [0.0, 0.0])
                    state.pi.wpos = (float(wpos[0]), float(wpos[1]))
                    state.pi.sent = int(d.get("sent", 0))
                    state.pi.total = int(d.get("total", 0))
            except Exception:
                state.pi.connected = False
                state.pi.machine_state = "Unreachable"
        time.sleep(0.5)


# ---------------------------------------------------------------------------
# GUI Panels (Blender Layout)
# ---------------------------------------------------------------------------
# Layout helpers: components wrap or shrink, so a narrow panel does not cut them
def text_width(text: str) -> float:
    return imgui.calc_text_size(text).x


def button_width(label: str) -> float:
    return text_width(label.split("##")[0]) + imgui.get_style().frame_padding.x * 2


def checkbox_width(label: str) -> float:
    return imgui.get_frame_height() + imgui.get_style().item_inner_spacing.x + text_width(label)


def same_line_if_fits(width: float):
    """Put the next item on the same line only if all of it fits."""
    right_edge = imgui.get_cursor_screen_pos().x + imgui.get_content_region_avail().x
    if imgui.get_item_rect_max().x + imgui.get_style().item_spacing.x + width <= right_edge:
        imgui.same_line()


def button_columns(labels: list[str]) -> int:
    gap = imgui.get_style().item_spacing.x
    widest = max(button_width(label) for label in labels)
    fit = int((imgui.get_content_region_avail().x + gap) // (widest + gap))
    return max(1, min(len(labels), fit))


def button_row(labels: list[str], disabled: tuple[str, ...] = ()) -> str | None:
    """Buttons of equal width. They go to more rows in a narrow panel. Returns the click."""
    gap = imgui.get_style().item_spacing.x
    cols = button_columns(labels)
    width = (imgui.get_content_region_avail().x - gap * (cols - 1)) / cols
    clicked = None
    for i, label in enumerate(labels):
        if i % cols:
            imgui.same_line()
        imgui.begin_disabled(label in disabled)
        if imgui.button(label, imgui.ImVec2(width, 0)):
            clicked = label
        imgui.end_disabled()
    return clicked


def button_row_height(labels: list[str]) -> float:
    rows = math.ceil(len(labels) / button_columns(labels))
    return rows * imgui.get_frame_height_with_spacing()


def colored_text(rgba: tuple, text: str):
    imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(*rgba))
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def muted(text: str):
    colored_text(THEMES[state.theme_name]["text_dim"], text)


def shorten(text: str, width: float) -> str:
    """Cut the middle of a long name, so the start and the end stay visible."""
    if text_width(text) <= width:
        return text
    for keep in range(len(text) - 1, 3, -1):
        short = text[: keep - keep // 2] + "..." + text[len(text) - keep // 2 :]
        if text_width(short) <= width:
            return short
    return "..."


def wrapped_checkbox(label: str, value: bool) -> bool:
    """A checkbox with a label that wraps."""
    _, value = imgui.checkbox(f"##{label}", value)
    imgui.same_line()
    imgui.text_wrapped(label)
    if imgui.is_item_clicked():
        value = not value
    return value


def begin_form(name: str) -> bool:
    """Two columns: label on the left, input on the right."""
    if not imgui.begin_table(name, 2):
        return False
    imgui.table_setup_column("label", imgui.TableColumnFlags_.width_fixed)
    imgui.table_setup_column("value", imgui.TableColumnFlags_.width_stretch)
    return True


def form_row(label: str):
    imgui.table_next_row()
    imgui.table_next_column()
    imgui.align_text_to_frame_padding()
    imgui.text(label)
    imgui.table_next_column()
    imgui.set_next_item_width(-1)


def input_with_button(input_id: str, value: str, button: str) -> tuple[str, bool]:
    """A text field and a button. The button moves below the field if space is small."""
    width = imgui.get_content_region_avail().x - button_width(button) - imgui.get_style().item_spacing.x
    same_line = width >= imgui.get_font_size() * 5
    imgui.set_next_item_width(width if same_line else -1)
    _, value = imgui.input_text(input_id, value)
    if same_line:
        imgui.same_line()
    return value, imgui.button(button)


def run_in_background(target, *args):
    threading.Thread(target=target, args=args, daemon=True).start()


def poll_dialogs():
    for attr, mode in (
        ("open_svg_dialog", "svg"),
        ("open_gcode_dialog", "gcode"),
        ("select_dir_dialog", "dir"),
        ("save_gcode_dialog", "save_gcode"),
        ("export_dir_dialog", "export_dir"),
    ):
        dialog = getattr(state, attr)
        if dialog is not None and dialog.ready():
            setattr(state, attr, None)
            res = dialog.result()
            if res:  # "open" dialogs give a list, the others give a string
                _apply_picked_path(mode, res[0] if isinstance(res, list) else res)


def gui_global():
    """Work for each frame. It must run also when a panel is closed or hidden."""
    poll_dialogs()
    render_fallback_picker_modal()
    if not imgui.is_any_item_active():  # Do not change a value while the user types it
        sanitize_config(state.cfg)


def show_menus():
    if imgui.begin_menu("File"):
        if imgui.menu_item_simple("Open SVG..."):
            trigger_browse("svg")
        if imgui.menu_item_simple("Import G-Code Preview..."):
            trigger_browse("gcode")
        if imgui.menu_item_simple("Select Output Folder..."):
            trigger_browse("dir")
        imgui.separator()
        has_layers = len(state.layers) > 0
        if imgui.menu_item_simple("Save Combined G-Code As...", "", False, has_layers):
            trigger_browse("save_gcode", None)
        if imgui.menu_item_simple("Export Visible Layers to Folder...", "", False, has_layers):
            trigger_browse("export_dir")
        imgui.end_menu()

    if imgui.begin_menu("Design Theme"):
        for theme_name in THEMES:
            selected = state.theme_name == theme_name
            if imgui.menu_item_simple(theme_name, "", selected):
                apply_theme(theme_name)
        imgui.end_menu()

    if imgui.begin_menu("Viewport"):
        _, state.vp.show_grid = imgui.menu_item("Show 10mm Grid", "", state.vp.show_grid)
        _, state.vp.show_margins = imgui.menu_item("Show Margins", "", state.vp.show_margins)
        _, state.vp.show_travels = imgui.menu_item("Show Pen-Up Travels", "", state.vp.show_travels)
        if imgui.menu_item_simple("Fit Bed to View"):
            state.vp.needs_fit = True
        imgui.end_menu()


def gui_viewport():
    t = THEMES[state.theme_name]
    vp = state.vp
    cfg = state.cfg

    # Toolbar. Items move to the next line if the panel is narrow.
    if imgui.button("Fit View"):
        vp.needs_fit = True
    for label, attr in (("Grid", "show_grid"), ("Travels", "show_travels"), ("Margins", "show_margins")):
        same_line_if_fits(checkbox_width(label))
        _, value = imgui.checkbox(label, getattr(vp, attr))
        setattr(vp, attr, value)

    # The canvas uses all the space, except one row for the timeline
    avail = imgui.get_content_region_avail()
    timeline_h = imgui.get_frame_height() + imgui.get_style().item_spacing.y
    canvas_size = imgui.ImVec2(max(avail.x, 1.0), max(avail.y - timeline_h, 40.0))
    origin = imgui.get_cursor_screen_pos()
    imgui.invisible_button(
        "vp_canvas",
        canvas_size,
        imgui.ButtonFlags_.mouse_button_left
        | imgui.ButtonFlags_.mouse_button_middle
        | imgui.ButtonFlags_.mouse_button_right,
    )
    hovered = imgui.is_item_hovered()
    active = imgui.is_item_active()

    # Fit again after a resize, unless the user has set a view
    key = (round(canvas_size.x), round(canvas_size.y), cfg.bed_width, cfg.bed_height)
    if key != vp.canvas_key:
        vp.canvas_key = key
        if vp.auto_view:
            vp.needs_fit = True
    if vp.needs_fit:
        pad = 24.0
        zx = (canvas_size.x - pad * 2) / max(1.0, cfg.bed_width)
        zy = (canvas_size.y - pad * 2) / max(1.0, cfg.bed_height)
        vp.zoom = max(0.1, min(zx, zy))
        vp.pan_x = (canvas_size.x - cfg.bed_width * vp.zoom) * 0.5
        vp.pan_y = (canvas_size.y - cfg.bed_height * vp.zoom) * 0.5
        vp.needs_fit = False
        vp.auto_view = True

    io = imgui.get_io()
    if hovered and io.mouse_wheel != 0.0:
        mx = io.mouse_pos.x - origin.x
        my = io.mouse_pos.y - origin.y
        old_zoom = vp.zoom
        vp.zoom = max(0.1, min(15.0, vp.zoom * (1.12 ** io.mouse_wheel)))
        scale = vp.zoom / old_zoom
        vp.pan_x = mx - (mx - vp.pan_x) * scale
        vp.pan_y = my - (my - vp.pan_y) * scale
        vp.auto_view = False

    if active and (io.mouse_delta.x or io.mouse_delta.y):
        if any(
            imgui.is_mouse_dragging(button)
            for button in (imgui.MouseButton_.left, imgui.MouseButton_.middle, imgui.MouseButton_.right)
        ):
            vp.pan_x += io.mouse_delta.x
            vp.pan_y += io.mouse_delta.y
            vp.auto_view = False

    if hovered:
        cx_mm = (io.mouse_pos.x - origin.x - vp.pan_x) / vp.zoom
        cy_mm = cfg.bed_height - ((io.mouse_pos.y - origin.y - vp.pan_y) / vp.zoom)
        vp.cursor_mm = (cx_mm, cy_mm)

    if vp.playing:
        vp.scrub_pct += io.delta_time * 0.15
        if vp.scrub_pct >= 1.0:
            vp.scrub_pct = 1.0
            vp.playing = False

    def to_screen(x_mm: float, y_mm: float) -> imgui.ImVec2:
        sx = origin.x + vp.pan_x + x_mm * vp.zoom
        sy = origin.y + vp.pan_y + (cfg.bed_height - y_mm) * vp.zoom
        return imgui.ImVec2(sx, sy)

    def color(rgba) -> int:
        return imgui.get_color_u32(imgui.ImVec4(*rgba))

    canvas_end = imgui.ImVec2(origin.x + canvas_size.x, origin.y + canvas_size.y)
    dl = imgui.get_window_draw_list()
    dl.push_clip_rect(origin, canvas_end, True)

    # Background and paper
    dl.add_rect_filled(origin, canvas_end, color(t["vp_bg"]))
    dl.add_rect_filled(to_screen(0, cfg.bed_height), to_screen(cfg.bed_width, 0), color(t["vp_paper"]))

    # Grid
    if vp.show_grid:
        grid_col = color(t["vp_grid"])
        step = 10 if vp.zoom >= 1.0 else 50
        x = step
        while x < cfg.bed_width:
            dl.add_line(to_screen(x, 0), to_screen(x, cfg.bed_height), grid_col, 1.0)
            x += step
        y = step
        while y < cfg.bed_height:
            dl.add_line(to_screen(0, y), to_screen(cfg.bed_width, y), grid_col, 1.0)
            y += step

    # X (red) and Y (green) axes
    dl.add_line(to_screen(0, 0), to_screen(cfg.bed_width, 0), color((0.85, 0.25, 0.25, 0.9)), 2.0)
    dl.add_line(to_screen(0, 0), to_screen(0, cfg.bed_height), color((0.30, 0.80, 0.30, 0.9)), 2.0)

    # Margins
    if vp.show_margins and cfg.margin_mm > 0:
        m = cfg.margin_mm
        dl.add_rect(
            to_screen(m, cfg.bed_height - m),
            to_screen(cfg.bed_width - m, m),
            color(t["orange"][:3] + (0.45,)),
            rounding=0.0,
            thickness=1.0,
        )

    # Toolpaths up to the timeline position
    travel_col = color(t["vp_travel"])
    sim_head = None
    with state.lock:
        visible_layers = [l for l in state.layers if l.visible]
        total_segs = sum(len(l.segments) for l in visible_layers)
        max_segs = int(total_segs * vp.scrub_pct)
        drawn = 0
        for layer in visible_layers:
            # A black pen on dark paper is hard to see, so adjust the screen color only
            draw_col = color(display_color(layer.color, t["vp_paper"]))
            for (x1, y1), (x2, y2), is_draw in layer.segments:
                if drawn >= max_segs:
                    break
                if is_draw:
                    dl.add_line(to_screen(x1, y1), to_screen(x2, y2), draw_col, 1.5)
                elif vp.show_travels:
                    dl.add_line(to_screen(x1, y1), to_screen(x2, y2), travel_col, 1.0)
                sim_head = (x2, y2)
                drawn += 1

    # Simulated pen head while the timeline is below 100%
    if sim_head and vp.scrub_pct < 0.999:
        dl.add_circle_filled(to_screen(*sim_head), 5.0, color(t["orange"]))

    # Live position of the machine
    if state.pi.poll_enabled and state.pi.connected:
        sp = to_screen(*state.pi.wpos)
        live_col = color((0.30, 0.90, 0.45, 1.0))
        dl.add_line(imgui.ImVec2(sp.x - 9, sp.y), imgui.ImVec2(sp.x + 9, sp.y), live_col, 2.0)
        dl.add_line(imgui.ImVec2(sp.x, sp.y - 9), imgui.ImVec2(sp.x, sp.y + 9), live_col, 2.0)
        dl.add_circle(sp, 6.0, live_col, 16, 1.5)

    # Help text inside the canvas, only if it fits
    hint = f"{vp.zoom:.2f} px/mm   Drag: pan   Scroll: zoom"
    if text_width(hint) + 16 <= canvas_size.x:
        dl.add_text(imgui.ImVec2(origin.x + 8, origin.y + 4), color(t["text_dim"]), hint)

    dl.pop_clip_rect()

    # Timeline
    play_width = max(button_width("Play"), button_width("Pause")) + 8
    if imgui.button("Pause##timeline" if vp.playing else "Play##timeline", imgui.ImVec2(play_width, 0)):
        if vp.scrub_pct >= 0.999:
            vp.scrub_pct = 0.0
        vp.playing = not vp.playing
    imgui.same_line()
    imgui.set_next_item_width(-1)
    changed, val = imgui.slider_float("##timeline", vp.scrub_pct * 100.0, 0.0, 100.0, "Timeline: %.1f%%")
    if changed:
        vp.scrub_pct = val / 100.0
        vp.playing = False


def gui_outliner():
    cfg = state.cfg
    imgui.separator_text("Scene / Layers")
    clicked = button_row(["Load SVG", "Load G-Code", "Clear"])
    if clicked == "Load SVG":
        trigger_browse("svg")
    elif clicked == "Load G-Code":
        trigger_browse("gcode")
    elif clicked == "Clear":
        with state.lock:
            state.layers.clear()

    if cfg.svg_path:
        muted(f"SVG: {Path(cfg.svg_path).name}")
    imgui.separator()

    # The layer list scrolls. The export buttons stay at the bottom.
    export_labels = ["Save G-Code As...", "Export Layers..."]
    footer = button_row_height(export_labels) + imgui.get_style().item_spacing.y if state.layers else 0.0
    imgui.begin_child("layer_list", imgui.ImVec2(0, -footer), imgui.ChildFlags_.borders)
    swap_pair: tuple[int, int] | None = None
    with state.lock:
        count = len(state.layers)
        if count == 0:
            muted("No toolpaths loaded.")
        for i, layer in enumerate(state.layers):
            imgui.push_id(i)
            _, layer.visible = imgui.checkbox("##vis", layer.visible)
            imgui.same_line()
            changed_col, new_col = imgui.color_edit4(
                "##col",
                list(layer.color),
                imgui.ColorEditFlags_.no_inputs | imgui.ColorEditFlags_.no_label,
            )
            if changed_col:
                layer.color = (new_col[0], new_col[1], new_col[2], new_col[3])
            imgui.same_line()
            imgui.align_text_to_frame_padding()
            imgui.text(shorten(f"{i + 1}. {layer.name}", imgui.get_content_region_avail().x))
            if imgui.is_item_hovered():
                imgui.set_tooltip(layer.name)

            off = ("Up",) if i == 0 else ()
            off += ("Down",) if i == count - 1 else ()
            action = button_row(["Up", "Down", "Save", "Send Pi"], disabled=off)
            if action == "Up":
                swap_pair = (i, i - 1)
            elif action == "Down":
                swap_pair = (i, i + 1)
            elif action == "Save":
                trigger_browse("save_gcode", layer)
            elif action == "Send Pi":
                run_in_background(upload_to_pi_worker, layer.filepath, cfg.pi_server_url)

            muted(
                f"Draw {layer.draw_mm/1000:.2f} m   Travel {layer.travel_mm/1000:.2f} m   "
                f"Lifts {layer.pen_lifts}   ETA {format_duration(layer.eta_seconds(cfg))}"
            )
            if layer.outside_bed(cfg):
                colored_text(THEMES[state.theme_name]["orange"], "Warning: draws outside the bed.")
            imgui.separator()
            imgui.pop_id()

        if swap_pair is not None:
            a, b = swap_pair
            state.layers[a], state.layers[b] = state.layers[b], state.layers[a]
    imgui.end_child()

    if state.layers:
        clicked = button_row(export_labels)
        if clicked == export_labels[0]:
            trigger_browse("save_gcode", None)
        elif clicked == export_labels[1]:
            trigger_browse("export_dir")


def apply_preset(name: str, values: dict):
    cfg = state.cfg
    try:
        cfg.pen_up_s = int(values.get("pen_up_s", cfg.pen_up_s))
        cfg.pen_down_s = int(values.get("pen_down_s", cfg.pen_down_s))
        cfg.dwell_sec = float(values.get("dwell_sec", cfg.dwell_sec))
        cfg.draw_feed = int(values.get("draw_feed", cfg.draw_feed))
        cfg.travel_feed = int(values.get("travel_feed", cfg.travel_feed))
    except (AttributeError, TypeError, ValueError) as e:
        state.log(f"[WARN] Preset '{name}' has a bad value: {e}")
        return
    state.log(f"Applied preset: {name}")


def _bed_tab(cfg: PlotterConfig):
    if begin_form("bed_form"):
        form_row("Width (mm)")
        _, cfg.bed_width = imgui.input_float("##bed_w", cfg.bed_width, 10.0, format="%.1f")
        form_row("Height (mm)")
        _, cfg.bed_height = imgui.input_float("##bed_h", cfg.bed_height, 10.0, format="%.1f")
        form_row("Margin (mm)")
        imgui.begin_disabled(not cfg.auto_fit)
        _, cfg.margin_mm = imgui.input_float("##margin", cfg.margin_mm, 1.0, format="%.1f")
        imgui.end_disabled()
        form_row("Output folder")
        cfg.output_dir, browse = input_with_button("##out_dir", cfg.output_dir, "Browse")
        if browse:
            trigger_browse("dir")
        imgui.end_table()
    cfg.auto_fit = wrapped_checkbox("Auto-fit SVG to bed", cfg.auto_fit)


def _servo_tab(cfg: PlotterConfig):
    if begin_form("servo_form"):
        form_row("Pen preset")
        if imgui.begin_combo("##preset", "Select preset..."):
            for name, values in list(state.presets.items()):
                if imgui.selectable(name, False)[0]:
                    apply_preset(name, values)
            imgui.end_combo()
        form_row("Pen up (M3 S)")
        _, cfg.pen_up_s = imgui.slider_int("##pen_up", cfg.pen_up_s, 0, 255)
        form_row("Pen down (M3 S)")
        _, cfg.pen_down_s = imgui.slider_int("##pen_down", cfg.pen_down_s, 0, 255)
        form_row("Dwell (s)")
        _, cfg.dwell_sec = imgui.input_float("##dwell", cfg.dwell_sec, 0.05, format="%.2f")
        form_row("Draw feed")
        _, cfg.draw_feed = imgui.input_int("##draw_feed", cfg.draw_feed, 100)
        form_row("Travel feed")
        _, cfg.travel_feed = imgui.input_int("##travel_feed", cfg.travel_feed, 100)
        imgui.end_table()

    imgui.separator()
    muted("Save these values as a preset:")
    state.preset_name_input, save = input_with_button("##pname", state.preset_name_input, "Save Preset")
    name = state.preset_name_input.strip()
    if save and name:
        state.presets[name] = {
            "pen_up_s": cfg.pen_up_s,
            "pen_down_s": cfg.pen_down_s,
            "dwell_sec": cfg.dwell_sec,
            "draw_feed": cfg.draw_feed,
            "travel_feed": cfg.travel_feed,
        }
        save_presets()
        state.log(f"Saved pen preset: {name}")


def _pipeline_tab(cfg: PlotterConfig):
    cfg.linemerge = wrapped_checkbox("linemerge (join paths)", cfg.linemerge)
    cfg.linesort = wrapped_checkbox("linesort (optimize travel)", cfg.linesort)
    cfg.reloop = wrapped_checkbox("reloop (randomize seams)", cfg.reloop)
    imgui.begin_disabled(not OCCULT_AVAILABLE)
    cfg.occult = wrapped_checkbox("occult (hidden-line removal)", cfg.occult)
    imgui.end_disabled()
    if not OCCULT_AVAILABLE:
        muted("Install the vpype-occult package to use occult.")
    cfg.splitall = wrapped_checkbox("splitall (split all segments)", cfg.splitall)
    cfg.return_zero = wrapped_checkbox("Return to X0 Y0", cfg.return_zero)
    cfg.split_layers = wrapped_checkbox("Split layers to files", cfg.split_layers)
    cfg.auto_clean_pen = wrapped_checkbox("Auto-clean pen at layer start", cfg.auto_clean_pen)
    imgui.separator()
    if begin_form("pipeline_form"):
        for label, attr in (
            ("Park X (mm)", "park_x"),
            ("Park Y (mm)", "park_y"),
            ("Clean X (mm)", "clean_x"),
            ("Clean Y (mm)", "clean_y"),
        ):
            form_row(label)
            _, value = imgui.input_float(f"##{attr}", getattr(cfg, attr), 5.0, format="%.1f")
            setattr(cfg, attr, value)
        imgui.end_table()


def _pi_tab(cfg: PlotterConfig):
    if begin_form("pi_form"):
        form_row("URL")
        _, cfg.pi_server_url = imgui.input_text("##url", cfg.pi_server_url)
        imgui.end_table()
    state.pi.poll_enabled = wrapped_checkbox("Live poll and viewport crosshair", state.pi.poll_enabled)
    if state.pi.poll_enabled:
        muted(f"State: {state.pi.machine_state}")
        muted(f"Position: X {state.pi.wpos[0]:.1f}   Y {state.pi.wpos[1]:.1f}")
        muted(f"Lines: {state.pi.sent} / {state.pi.total}")

    imgui.separator()
    clicked = button_row(["Start", "Trace"])
    if clicked:
        run_in_background(pi_post_worker, "/start" if clicked == "Start" else "/trace")
    clicked = button_row(["Pen Change (Park)", "Clean / Prime Pen"])
    if clicked == "Pen Change (Park)":
        run_in_background(pi_post_worker, "/pen/change", {"x": cfg.park_x, "y": cfg.park_y})
    elif clicked == "Clean / Prime Pen":
        run_in_background(pi_post_worker, "/pen/clean", {"x": cfg.clean_x, "y": cfg.clean_y})


def _pi_stop_row():
    """Pause, Resume and ABORT. This row does not scroll, so it is always in view."""
    gap = imgui.get_style().item_spacing.x
    size = imgui.ImVec2((imgui.get_content_region_avail().x - gap * 2) / 3, 0)
    if imgui.button("Pause", size):
        run_in_background(pi_post_worker, "/pause")
    imgui.same_line()
    if imgui.button("Resume", size):
        run_in_background(pi_post_worker, "/resume")
    imgui.same_line()
    imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.66, 0.20, 0.20, 1.0))
    imgui.push_style_color(imgui.Col_.button_hovered, imgui.ImVec4(0.82, 0.25, 0.25, 1.0))
    imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(1.0, 1.0, 1.0, 1.0))
    if imgui.button("ABORT", size):
        run_in_background(pi_post_worker, "/abort")
    imgui.pop_style_color(3)


def gui_properties():
    cfg = state.cfg
    gap = imgui.get_style().item_spacing.y

    # The Generate button stays at the bottom. The tab content scrolls above it.
    hint = ""
    if state.is_running:
        hint = "Running vpype..."
    elif not cfg.svg_path:
        hint = "Load an SVG file first."
    generate_h = imgui.get_frame_height() * 1.4
    footer = generate_h + gap * 2 + 1
    if hint:
        footer += imgui.calc_text_size(hint, wrap_width=imgui.get_content_region_avail().x).y + gap

    if imgui.begin_tab_bar("prop_tabs", imgui.TabBarFlags_.fitting_policy_scroll):
        for title, draw_tab in (
            ("Bed", _bed_tab),
            ("Servo", _servo_tab),
            ("Pipeline", _pipeline_tab),
            ("Pi Server", _pi_tab),
        ):
            if imgui.begin_tab_item(title)[0]:
                pinned = imgui.get_frame_height_with_spacing() if draw_tab is _pi_tab else 0.0
                imgui.begin_child(
                    f"tab_{title}", imgui.ImVec2(0, -(footer + pinned)), imgui.ChildFlags_.none
                )
                draw_tab(cfg)
                imgui.end_child()
                if pinned:
                    _pi_stop_row()
                imgui.end_tab_item()
        imgui.end_tab_bar()

    imgui.separator()
    imgui.begin_disabled(state.is_running or not cfg.svg_path)
    if imgui.button("Generate G-Code (vpype)", imgui.ImVec2(-1, generate_h)):
        sanitize_config(cfg)
        state.is_running = True  # Set here, so a second click cannot start a second run
        run_in_background(run_vpype_worker, replace(cfg))  # A copy: edits do not change this run
    imgui.end_disabled()
    if hint:
        muted(hint)


def gui_console():
    if imgui.button("Copy Log"):
        with state.lock:
            log_text = "\n".join(state.logs)
        imgui.set_clipboard_text(log_text)
        state.copy_feedback_until = time.monotonic() + 1.5

    imgui.same_line()
    if imgui.button("Clear Log"):
        with state.lock:
            state.logs.clear()

    if time.monotonic() < state.copy_feedback_until:
        same_line_if_fits(text_width("Copied to clipboard!"))
        imgui.align_text_to_frame_padding()
        imgui.text_colored(imgui.ImVec4(0.35, 0.85, 0.48, 1.0), "Copied to clipboard!")

    imgui.begin_child("console_scroll", imgui.ImVec2(0, 0), imgui.ChildFlags_.borders)
    with state.lock:
        for line in state.logs:
            imgui.text_wrapped(line)
    if imgui.get_scroll_y() >= imgui.get_scroll_max_y():
        imgui.set_scroll_here_y(1.0)
    imgui.end_child()


def show_status():
    cfg = state.cfg
    cx, cy = state.vp.cursor_mm
    total_segs = sum(len(l.segments) for l in state.layers)
    total_eta = sum(l.eta_seconds(cfg) for l in state.layers)
    # In a narrow window, leave out the last items and do not cut them
    text = ""
    for part in (
        f"Bed {cfg.bed_width:.0f}x{cfg.bed_height:.0f} mm",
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


# ---------------------------------------------------------------------------
# Entry Point & Blender Docking Layout
# ---------------------------------------------------------------------------
def main():
    load_presets()
    threading.Thread(target=pi_poll_loop, daemon=True).start()

    runner_params = hello_imgui.RunnerParams()
    runner_params.app_window_params.window_title = "ExtruH Studio — Blender-Style Plotter Suite"
    runner_params.app_window_params.window_geometry.size = (1320, 820)

    win_params = runner_params.imgui_window_params
    win_params.default_imgui_window_type = (
        hello_imgui.DefaultImGuiWindowType.provide_full_screen_dock_space
    )
    win_params.show_menu_bar = True
    win_params.show_menu_app = False
    win_params.show_menu_view = True
    win_params.show_status_bar = True
    win_params.show_status_fps = False  # It covers the status text in a narrow window
    # The app has its own "Design Theme" menu. A theme that Hello ImGui saved
    # in the .ini file must not replace the app theme and padding.
    win_params.show_menu_view_themes = False
    win_params.remember_theme = False
    win_params.remember_status_bar_settings = False

    runner_params.callbacks.setup_imgui_style = lambda: apply_theme("Midnight Slate")
    runner_params.callbacks.show_gui = gui_global
    runner_params.callbacks.show_menus = show_menus
    runner_params.callbacks.show_status = show_status

    split_right = hello_imgui.DockingSplit()
    split_right.initial_dock = "MainDockSpace"
    split_right.new_dock = "RightTop"
    split_right.direction = imgui.Dir_.right
    split_right.ratio = 0.29

    split_props = hello_imgui.DockingSplit()
    split_props.initial_dock = "RightTop"
    split_props.new_dock = "RightBottom"
    split_props.direction = imgui.Dir_.down
    split_props.ratio = 0.50

    split_bottom = hello_imgui.DockingSplit()
    split_bottom.initial_dock = "MainDockSpace"
    split_bottom.new_dock = "BottomConsole"
    split_bottom.direction = imgui.Dir_.down
    split_bottom.ratio = 0.22

    w_vp = hello_imgui.DockableWindow()
    w_vp.label = "2D Viewport"
    w_vp.dock_space_name = "MainDockSpace"
    w_vp.gui_function = gui_viewport
    # The canvas fills the panel, and the mouse wheel is for zoom
    w_vp.imgui_window_flags = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse

    w_outliner = hello_imgui.DockableWindow()
    w_outliner.label = "Outliner"
    w_outliner.dock_space_name = "RightTop"
    w_outliner.gui_function = gui_outliner

    w_props = hello_imgui.DockableWindow()
    w_props.label = "Properties"
    w_props.dock_space_name = "RightBottom"
    w_props.gui_function = gui_properties

    w_console = hello_imgui.DockableWindow()
    w_console.label = "Console"
    w_console.dock_space_name = "BottomConsole"
    w_console.gui_function = gui_console

    runner_params.docking_params.docking_splits = [split_right, split_props, split_bottom]
    # A new name, so that a layout saved by an older version does not replace this one.
    # Changes that the user makes to this layout are still saved.
    runner_params.docking_params.layout_name = "Default v2"
    runner_params.docking_params.dockable_windows = [w_vp, w_outliner, w_props, w_console]

    immapp.run(runner_params)


if __name__ == "__main__":
    main()
