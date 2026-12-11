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
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from imgui_bundle import hello_imgui, imgui, immapp, portable_file_dialogs as pfd


PRESETS_FILE = Path(__file__).resolve().parent / "pen_presets.json"

DEFAULT_PRESETS = {
    "Sakura Micron 0.3": {"pen_up_s": 120, "pen_down_s": 40, "dwell_sec": 0.15, "draw_feed": 2200, "travel_feed": 4000},
    "Sharpie Fine": {"pen_up_s": 120, "pen_down_s": 45, "dwell_sec": 0.12, "draw_feed": 2800, "travel_feed": 4500},
    "Fountain Pen": {"pen_up_s": 125, "pen_down_s": 38, "dwell_sec": 0.22, "draw_feed": 1500, "travel_feed": 3500},
}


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
    est_seconds: float = 0.0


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
    pending_save_layer_idx: int | None = None  # None = combined visible layers; int = single layer
    lock: threading.Lock = field(default_factory=threading.Lock)

    def log(self, msg: str):
        with self.lock:
            self.logs.append(msg)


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
    if mode == "svg":
        state.cfg.svg_path = chosen_path
        state.log(f"Selected SVG: {chosen_path}")
    elif mode == "gcode":
        p = Path(chosen_path)
        layer = parse_gcode_file(p, len(state.layers))
        with state.lock:
            state.layers.append(layer)
        state.vp.needs_fit = True
        state.vp.scrub_pct = 1.0
        state.log(
            f"Loaded {p.name}: {len(layer.segments)} segs, "
            f"{layer.draw_mm/1000:.2f}m draw, ETA {format_duration(layer.est_seconds)}"
        )
    elif mode == "dir":
        state.cfg.output_dir = chosen_path
        state.log(f"Selected Output Folder: {chosen_path}")
    elif mode == "save_gcode":
        dest = Path(chosen_path)
        if not dest.suffix:
            dest = dest.with_suffix(".gcode")
        if state.pending_save_layer_idx is not None:
            export_single_layer_gcode(state.pending_save_layer_idx, dest)
        else:
            export_ordered_combined_gcode(dest)
        state.pending_save_layer_idx = None
    elif mode == "export_dir":
        export_visible_layers_to_folder(Path(chosen_path))


def _wsl_powershell_dialog_worker(mode: str, default_name: str = "extruh_output.gcode"):
    state.dialog_busy = True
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

        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True,
            text=True,
        )
        win_path = res.stdout.strip()
        if win_path:
            _apply_picked_path(mode, _win_to_wsl_path(win_path))
        elif res.returncode != 0:
            state.log(f"[WARN] Windows dialog unavailable ({res.stderr.strip()}). Opening built-in browser.")
            _open_fallback_picker(mode)
    except Exception as e:
        state.log(f"[WARN] WSL dialog failed ({e}). Opening built-in browser.")
        _open_fallback_picker(mode)
    finally:
        state.dialog_busy = False


def _default_gcode_filename(layer_idx: int | None = None) -> str:
    if layer_idx is not None and 0 <= layer_idx < len(state.layers):
        return Path(state.layers[layer_idx].name).name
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


def trigger_browse(mode: str, layer_idx: int | None = None):
    if state.dialog_busy:
        return
    if mode == "save_gcode":
        state.pending_save_layer_idx = layer_idx
    default_name = _default_gcode_filename(layer_idx) if mode == "save_gcode" else "extruh_output.gcode"

    if is_wsl() and shutil.which("powershell.exe"):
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


def render_fallback_picker_modal():
    p = state.picker
    if p.active:
        imgui.open_popup("Browse Files##fallback_picker")
        p.active = False

    opened, _ = imgui.begin_popup_modal(
        "Browse Files##fallback_picker",
        None,
        imgui.WindowFlags_.always_auto_resize,
    )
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
    imgui.text_disabled(str(p.current_dir))

    if imgui.button(".. (Parent)"):
        p.current_dir = p.current_dir.parent
        p.selected_name = ""
    imgui.same_line()
    if imgui.button("Home"):
        p.current_dir = Path.home()
        p.selected_name = ""
    if is_wsl() and Path("/mnt/c").exists():
        imgui.same_line()
        if imgui.button("/mnt/c"):
            p.current_dir = Path("/mnt/c")
            p.selected_name = ""

    imgui.begin_child("picker_list", imgui.ImVec2(520, 300), imgui.ChildFlags_.borders)
    try:
        entries = sorted(
            p.current_dir.iterdir(),
            key=lambda e: (not e.is_dir(), e.name.lower()),
        )
        for entry in entries:
            if entry.name.startswith("."):
                continue
            is_dir = entry.is_dir()
            if not is_dir and p.mode in ("dir", "export_dir"):
                continue
            if not is_dir and p.extensions and entry.suffix.lower() not in p.extensions:
                continue

            label = f"[DIR] {entry.name}" if is_dir else entry.name
            selected = p.selected_name == entry.name
            clicked, _ = imgui.selectable(label, selected)
            if clicked:
                p.selected_name = entry.name
                if is_dir and imgui.is_mouse_double_clicked(0):
                    p.current_dir = entry
                    p.selected_name = ""
                elif not is_dir and p.mode == "save_gcode":
                    p.save_filename = entry.name
                elif not is_dir and imgui.is_mouse_double_clicked(0):
                    _apply_picked_path(p.mode, str(entry))
                    imgui.close_current_popup()
    except PermissionError:
        imgui.text_colored(imgui.ImVec4(0.95, 0.35, 0.35, 1.0), "Permission denied.")
    imgui.end_child()

    if p.mode in ("dir", "export_dir"):
        btn_lbl = "Select This Folder" if p.mode == "dir" else "Export Here"
        if imgui.button(btn_lbl):
            target = p.current_dir / p.selected_name if p.selected_name else p.current_dir
            _apply_picked_path(p.mode, str(target if target.is_dir() else p.current_dir))
            imgui.close_current_popup()
    elif p.mode == "save_gcode":
        _, p.save_filename = imgui.input_text("Filename", p.save_filename)
        can_save = bool(p.save_filename.strip())
        imgui.begin_disabled(not can_save)
        if imgui.button("Save"):
            _apply_picked_path("save_gcode", str(p.current_dir / p.save_filename.strip()))
            imgui.close_current_popup()
        imgui.end_disabled()
    else:
        chosen = p.current_dir / p.selected_name if p.selected_name else None
        can_open = chosen is not None and chosen.is_file()
        imgui.begin_disabled(not can_open)
        if imgui.button("Open"):
            _apply_picked_path(p.mode, str(chosen))
            imgui.close_current_popup()
        imgui.end_disabled()

    imgui.same_line()
    if imgui.button("Cancel"):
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

    s.window_rounding = 3.0
    s.child_rounding = 3.0
    s.frame_rounding = 3.0
    s.grab_rounding = 2.0
    s.tab_rounding = 3.0
    s.scrollbar_rounding = 3.0
    s.window_padding = imgui.ImVec2(8, 8)
    s.frame_padding = imgui.ImVec2(6, 4)
    s.item_spacing = imgui.ImVec2(6, 5)
    s.window_border_size = 1.0
    s.frame_border_size = 0.0

    def c(rgba):
        return imgui.ImVec4(*rgba)

    Col = imgui.Col_
    s.set_color_(Col.window_bg, c(t["window_bg"]))
    s.set_color_(Col.child_bg, c(t["child_bg"]))
    s.set_color_(Col.popup_bg, c(t["window_bg"]))
    s.set_color_(Col.border, c(t["border"]))
    s.set_color_(Col.frame_bg, c(t["frame_bg"]))
    s.set_color_(Col.frame_bg_hovered, c(t["frame_hover"]))
    s.set_color_(Col.frame_bg_active, c(t["accent"]))
    s.set_color_(Col.title_bg, c(t["child_bg"]))
    s.set_color_(Col.title_bg_active, c(t["header"]))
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
HEX_COLOR_RE = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")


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
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return (r, g, b, 1.0)


def extract_svg_layer_colors(svg_path: Path) -> list[tuple[float, float, float, float]]:
    """Extract distinct stroke/fill colors per top-level SVG group/layer in document order."""
    colors: list[tuple[float, float, float, float]] = []
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()

        def find_color_in_elem(elem) -> tuple[float, float, float, float] | None:
            style = elem.attrib.get("style", "")
            for prop in ("stroke", "fill"):
                m = re.search(rf"{prop}\s*:\s*([^;]+)", style, re.IGNORECASE)
                if m and m.group(1).strip().lower() not in ("none", "transparent"):
                    c = hex_to_rgba(m.group(1))
                    if c:
                        return c
                val = elem.attrib.get(prop, "")
                if val and val.strip().lower() not in ("none", "transparent"):
                    c = hex_to_rgba(val)
                    if c:
                        return c
            return None

        # Check top-level <g> groups first (standard Inkscape/Illustrator layers)
        groups = [el for el in root if el.tag.endswith("}g") or el.tag == "g"]
        targets = groups if groups else [root]
        for grp in targets:
            found = find_color_in_elem(grp)
            if not found:
                for child in grp.iter():
                    found = find_color_in_elem(child)
                    if found:
                        break
            if found:
                colors.append(found)
    except Exception:
        pass
    return colors


# ---------------------------------------------------------------------------
# G-Code Parser & Plot Time / Ink Distance Estimator
# ---------------------------------------------------------------------------
COORD_RE = re.compile(r"([XYSM])([-+]?\d*\.?\d+)")


def parse_gcode_file(
    filepath: Path,
    color_idx: int,
    override_color: tuple[float, float, float, float] | None = None,
) -> GCodeLayerPreview:
    segments = []
    cx, cy = 0.0, 0.0
    pen_down = False
    draw_mm = 0.0
    travel_mm = 0.0
    pen_lifts = 0

    pen_mid = (state.cfg.pen_up_s + state.cfg.pen_down_s) / 2.0
    down_is_lower = state.cfg.pen_down_s < state.cfg.pen_up_s

    embedded_color = None
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            for raw in f:
                if embedded_color is None and ";" in raw and "color" in raw.lower():
                    embedded_color = hex_to_rgba(raw.split(";", 1)[1])
                line = raw.split(";")[0].strip().upper()
                if not line:
                    continue
                if line.startswith("M5"):
                    if pen_down:
                        pen_lifts += 1
                    pen_down = False
                    continue
                if line.startswith("M3"):
                    m = re.search(r"S(\d+\.?\d*)", line)
                    if m:
                        s_val = float(m.group(1))
                        new_down = (s_val < pen_mid) if down_is_lower else (s_val > pen_mid)
                        if pen_down and not new_down:
                            pen_lifts += 1
                        pen_down = new_down
                    continue
                if line.startswith(("G0", "G1")):
                    nx, ny = cx, cy
                    for axis, val in COORD_RE.findall(line):
                        if axis == "X":
                            nx = float(val)
                        elif axis == "Y":
                            ny = float(val)
                    if nx != cx or ny != cy:
                        dist = math.hypot(nx - cx, ny - cy)
                        is_draw = pen_down and line.startswith("G1")
                        if is_draw:
                            draw_mm += dist
                        else:
                            travel_mm += dist
                        segments.append(((cx, cy), (nx, ny), is_draw))
                        cx, cy = nx, ny
    except Exception as e:
        state.log(f"[ERROR] Failed parsing {filepath.name}: {e}")

    draw_feed = max(100, state.cfg.draw_feed)
    travel_feed = max(100, state.cfg.travel_feed)
    est_sec = (
        (draw_mm / draw_feed) * 60.0
        + (travel_mm / travel_feed) * 60.0
        + pen_lifts * (state.cfg.dwell_sec * 2.0)
    )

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
        est_seconds=est_sec,
    )


# ---------------------------------------------------------------------------
# vpype Worker & Pi Server Communication
# ---------------------------------------------------------------------------
def _clean_scribble_gcode(cfg: PlotterConfig) -> str:
    cx, cy = cfg.clean_x, cfg.clean_y
    return (
        f"; --- Pen Clean / Prime ---\n"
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
"""


def run_vpype_worker(cfg: PlotterConfig):
    state.is_running = True
    state.log("--- Starting vpype pipeline ---")

    svg = Path(cfg.svg_path)
    out_dir = Path(cfg.output_dir)
    if not svg.is_file():
        state.log(f"[ERROR] SVG file not found: {svg}")
        state.is_running = False
        return
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as tf:
        tf.write(build_vpype_toml(cfg))
        toml_path = tf.name

    try:
        cmd = [sys.executable, "-m", "vpype_cli", "--config", toml_path, "read", str(svg)]
        if cfg.auto_fit:
            cmd += [
                "layout",
                "--fit-to-margins",
                f"{cfg.margin_mm}mm",
                f"{cfg.bed_width}mmx{cfg.bed_height}mm",
            ]
        if cfg.occult:
            cmd += ["occult"]
        if cfg.splitall:
            cmd += ["splitall"]
        if cfg.linemerge:
            cmd += ["linemerge"]
        if cfg.linesort:
            cmd += ["linesort"]
        if cfg.reloop:
            cmd += ["reloop"]

        stem = svg.stem
        if cfg.split_layers:
            out_pattern = str(out_dir / f"{stem}_layer_%_lid%.gcode")
            cmd += ["forlayer", "gwrite", "--profile", "extruh", out_pattern, "end"]
        else:
            out_file = str(out_dir / f"{stem}_combined.gcode")
            cmd += ["gwrite", "--profile", "extruh", out_file]

        state.log(f"$ {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip():
                state.log(line.rstrip())
        proc.wait()

        if proc.returncode == 0:
            files = (
                sorted(out_dir.glob(f"{stem}_layer_*.gcode"))
                if cfg.split_layers
                else [out_dir / f"{stem}_combined.gcode"]
            )
            svg_colors = extract_svg_layer_colors(svg)
            parsed = [
                parse_gcode_file(
                    f, i, svg_colors[i] if i < len(svg_colors) else None
                )
                for i, f in enumerate(files)
                if f.exists()
            ]
            with state.lock:
                state.layers = parsed
            state.vp.needs_fit = True
            state.vp.scrub_pct = 1.0
            total_eta = sum(l.est_seconds for l in parsed)
            state.log(
                f"[OK] Loaded {len(parsed)} layer(s) into 2D Viewport "
                f"(Total ETA: {format_duration(total_eta)})."
            )
        else:
            state.log(f"[ERROR] vpype exited with code {proc.returncode}")
    except Exception as e:
        state.log(f"[EXCEPTION] {e}")
    finally:
        if os.path.exists(toml_path):
            os.remove(toml_path)
        state.is_running = False


def _rgba_to_hex(rgba: tuple[float, float, float, float]) -> str:
    r, g, b, _ = rgba
    return f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"


def export_single_layer_gcode(layer_idx: int, dest_path: Path) -> Path | None:
    """Save a single layer's G-code to dest_path, embedding its assigned color comment."""
    with state.lock:
        if not (0 <= layer_idx < len(state.layers)):
            state.log("[ERROR] Invalid layer index for export.")
            return None
        layer = state.layers[layer_idx]
    try:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        hex_col = _rgba_to_hex(layer.color)
        body = Path(layer.filepath).read_text(encoding="utf-8", errors="ignore")
        header = f"; ExtruH Layer: {layer.name} | Color: {hex_col}\n"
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

    dest_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for idx, layer in enumerate(visible, start=1):
        clean_name = re.sub(r"^\d+_", "", Path(layer.name).name)
        out_path = dest_dir / f"{idx:02d}_{clean_name}"
        if not out_path.suffix:
            out_path = out_path.with_suffix(".gcode")
        try:
            hex_col = _rgba_to_hex(layer.color)
            body = Path(layer.filepath).read_text(encoding="utf-8", errors="ignore")
            header = f"; ExtruH Layer {idx}: {layer.name} | Color: {hex_col}\n"
            out_path.write_text(header + body, encoding="utf-8", newline="\n")
            saved.append(out_path)
        except Exception as e:
            state.log(f"[ERROR] Failed exporting {layer.name}: {e}")
    state.log(f"[OK] Exported {len(saved)} ordered layer file(s) to {dest_dir}")
    return saved


def export_ordered_combined_gcode(dest_path: Path | None = None) -> Path | None:
    """Combine visible layers in their current Outliner order into one multi-color .gcode file."""
    cfg = state.cfg
    with state.lock:
        visible = [l for l in state.layers if l.visible]
    if not visible:
        state.log("[WARN] No visible layers to export.")
        return None

    if dest_path is None:
        out_dir = Path(cfg.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(cfg.svg_path).stem if cfg.svg_path else "extruh_ordered"
        out_path = out_dir / f"{stem}_ordered_combined.gcode"
    else:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        out_path = dest_path

    clean_block = _clean_scribble_gcode(cfg) if cfg.auto_clean_pen else ""
    chunks: list[str] = [
        f"; ExtruH Ordered Combined G-Code ({len(visible)} layers)\n",
        f"G21 ; mm\nG90 ; absolute\n$1=255 ; lock steppers\nM3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n",
    ]

    for idx, layer in enumerate(visible):
        r, g, b, _ = layer.color
        hex_col = f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"
        chunks.append(f"\n; === Layer {idx + 1}: {layer.name} | Color: {hex_col} ===\n")
        if idx > 0:
            chunks.append(
                f"; --- Pen Change ---\n"
                f"M3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
                f"G0 F{cfg.travel_feed} X{cfg.park_x:.2f} Y{cfg.park_y:.2f}\n"
                f"M0 ; Swap to {layer.name} ({hex_col}) and resume\n"
            )
        if clean_block:
            chunks.append(clean_block)
        try:
            body = Path(layer.filepath).read_text(encoding="utf-8", errors="ignore")
            chunks.append(body.rstrip() + "\n")
        except Exception as e:
            state.log(f"[ERROR] Failed reading {layer.name}: {e}")

    chunks.append(f"\nM3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n")
    if cfg.return_zero:
        chunks.append("G0 X0 Y0\n")

    out_path.write_text("".join(chunks), encoding="utf-8", newline="\n")
    state.log(f"[OK] Exported ordered combined G-code: {out_path}")
    return out_path


def upload_to_pi_worker(filepath: str, base_url: str):
    path = Path(filepath)
    url = base_url.rstrip("/") + "/upload"
    boundary = "----ExtruHStudioBoundary"
    try:
        file_bytes = path.read_bytes()
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8") + file_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            state.log(f"[Pi Server] {data.get('message', 'Upload OK')}")
    except Exception as e:
        state.log(f"[Pi Server ERROR] {e}")


def pi_post_worker(endpoint: str, payload: dict | None = None):
    url = state.cfg.pi_server_url.rstrip("/") + endpoint
    try:
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers = {"Content-Type": "application/json"}
        else:
            data = b""
            headers = {}
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=3) as resp:
            state.log(f"[Pi Server] POST {endpoint} -> {resp.status}")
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
def poll_dialogs():
    if state.open_svg_dialog and state.open_svg_dialog.ready():
        res = state.open_svg_dialog.result()
        if res:
            _apply_picked_path("svg", res[0])
        state.open_svg_dialog = None

    if state.open_gcode_dialog and state.open_gcode_dialog.ready():
        res = state.open_gcode_dialog.result()
        if res:
            _apply_picked_path("gcode", res[0])
        state.open_gcode_dialog = None

    if state.select_dir_dialog and state.select_dir_dialog.ready():
        res = state.select_dir_dialog.result()
        if res:
            _apply_picked_path("dir", res)
        state.select_dir_dialog = None

    if state.save_gcode_dialog and state.save_gcode_dialog.ready():
        res = state.save_gcode_dialog.result()
        if res:
            _apply_picked_path("save_gcode", res)
        state.save_gcode_dialog = None

    if state.export_dir_dialog and state.export_dir_dialog.ready():
        res = state.export_dir_dialog.result()
        if res:
            _apply_picked_path("export_dir", res)
        state.export_dir_dialog = None


def show_menus():
    poll_dialogs()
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
        if imgui.menu_item_simple("Fit A3 Bed to View"):
            state.vp.needs_fit = True
        imgui.end_menu()


def gui_viewport():
    render_fallback_picker_modal()

    t = THEMES[state.theme_name]
    vp = state.vp
    cfg = state.cfg

    # Top viewport toolbar
    if imgui.button("Fit View"):
        vp.needs_fit = True
    imgui.same_line()
    _, vp.show_grid = imgui.checkbox("Grid", vp.show_grid)
    imgui.same_line()
    _, vp.show_travels = imgui.checkbox("Travels", vp.show_travels)
    imgui.same_line()
    _, vp.show_margins = imgui.checkbox("Margins", vp.show_margins)
    imgui.same_line()
    imgui.text_disabled(f"  |  Zoom: {vp.zoom:.2f} px/mm  |  Drag: Pan  |  Scroll: Zoom")

    # Reserve 30px at bottom for Blender-style Timeline Scrubber
    avail_total = imgui.get_content_region_avail()
    canvas_size = imgui.ImVec2(avail_total.x, max(60.0, avail_total.y - 32.0))
    if canvas_size.x < 50:
        return

    origin = imgui.get_cursor_screen_pos()
    imgui.invisible_button(
        "vp_canvas",
        canvas_size,
        imgui.ButtonFlags_.mouse_button_middle | imgui.ButtonFlags_.mouse_button_right,
    )
    hovered = imgui.is_item_hovered()

    if vp.needs_fit:
        pad = 36.0
        zx = (canvas_size.x - pad * 2) / max(1.0, cfg.bed_width)
        zy = (canvas_size.y - pad * 2) / max(1.0, cfg.bed_height)
        vp.zoom = max(0.2, min(zx, zy))
        vp.pan_x = (canvas_size.x - cfg.bed_width * vp.zoom) * 0.5
        vp.pan_y = (canvas_size.y - cfg.bed_height * vp.zoom) * 0.5
        vp.needs_fit = False

    io = imgui.get_io()
    if hovered:
        if io.mouse_wheel != 0.0:
            mx = io.mouse_pos.x - origin.x
            my = io.mouse_pos.y - origin.y
            old_zoom = vp.zoom
            vp.zoom = max(0.25, min(15.0, vp.zoom * (1.12 ** io.mouse_wheel)))
            scale = vp.zoom / old_zoom
            vp.pan_x = mx - (mx - vp.pan_x) * scale
            vp.pan_y = my - (my - vp.pan_y) * scale

        if imgui.is_mouse_dragging(imgui.MouseButton_.middle) or imgui.is_mouse_dragging(imgui.MouseButton_.right):
            vp.pan_x += io.mouse_delta.x
            vp.pan_y += io.mouse_delta.y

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

    dl = imgui.get_window_draw_list()
    dl.push_clip_rect(origin, imgui.ImVec2(origin.x + canvas_size.x, origin.y + canvas_size.y), True)

    # Background & A3 Paper
    dl.add_rect_filled(
        origin,
        imgui.ImVec2(origin.x + canvas_size.x, origin.y + canvas_size.y),
        imgui.get_color_u32(imgui.ImVec4(*t["vp_bg"])),
    )
    dl.add_rect_filled(
        to_screen(0, cfg.bed_height),
        to_screen(cfg.bed_width, 0),
        imgui.get_color_u32(imgui.ImVec4(*t["vp_paper"])),
    )

    # Grid
    if vp.show_grid:
        grid_col = imgui.get_color_u32(imgui.ImVec4(*t["vp_grid"]))
        step = 10 if vp.zoom >= 1.0 else 50
        x = step
        while x < cfg.bed_width:
            dl.add_line(to_screen(x, 0), to_screen(x, cfg.bed_height), grid_col, 1.0)
            x += step
        y = step
        while y < cfg.bed_height:
            dl.add_line(to_screen(0, y), to_screen(cfg.bed_width, y), grid_col, 1.0)
            y += step

    # X (Red) and Y (Green) axes
    dl.add_line(to_screen(0, 0), to_screen(cfg.bed_width, 0), imgui.get_color_u32(imgui.ImVec4(0.85, 0.25, 0.25, 0.9)), 2.0)
    dl.add_line(to_screen(0, 0), to_screen(0, cfg.bed_height), imgui.get_color_u32(imgui.ImVec4(0.30, 0.80, 0.30, 0.9)), 2.0)

    # Margins
    if vp.show_margins and cfg.margin_mm > 0:
        m = cfg.margin_mm
        dl.add_rect(
            to_screen(m, cfg.bed_height - m),
            to_screen(cfg.bed_width - m, m),
            imgui.get_color_u32(imgui.ImVec4(*t["orange"][:3], 0.45)),
            rounding=0.0,
            thickness=1.0,
        )

    # Render G-Code toolpaths up to timeline scrub_pct
    travel_col = imgui.get_color_u32(imgui.ImVec4(*t["vp_travel"]))
    sim_head = None
    with state.lock:
        visible_layers = [l for l in state.layers if l.visible]
        total_segs = sum(len(l.segments) for l in visible_layers)
        max_segs = int(total_segs * vp.scrub_pct)
        drawn = 0
        for layer in visible_layers:
            draw_col = imgui.get_color_u32(imgui.ImVec4(*layer.color))
            for (x1, y1), (x2, y2), is_draw in layer.segments:
                if drawn >= max_segs:
                    break
                if is_draw:
                    dl.add_line(to_screen(x1, y1), to_screen(x2, y2), draw_col, 1.5)
                elif vp.show_travels:
                    dl.add_line(to_screen(x1, y1), to_screen(x2, y2), travel_col, 1.0)
                sim_head = (x2, y2)
                drawn += 1

    # Simulated pen head dot when scrubbing < 100%
    if sim_head and vp.scrub_pct < 0.999:
        dl.add_circle_filled(
            to_screen(*sim_head), 5.0, imgui.get_color_u32(imgui.ImVec4(*t["orange"]))
        )

    # Live Pi Zero W machine crosshair overlay
    if state.pi.poll_enabled and state.pi.connected:
        px, py = state.pi.wpos
        sp = to_screen(px, py)
        live_col = imgui.get_color_u32(imgui.ImVec4(0.30, 0.90, 0.45, 1.0))
        dl.add_line(imgui.ImVec2(sp.x - 9, sp.y), imgui.ImVec2(sp.x + 9, sp.y), live_col, 2.0)
        dl.add_line(imgui.ImVec2(sp.x, sp.y - 9), imgui.ImVec2(sp.x, sp.y + 9), live_col, 2.0)
        dl.add_circle(sp, 6.0, live_col, 16, 1.5)

    dl.pop_clip_rect()

    # Bottom Timeline Scrubber Bar
    if imgui.small_button("Pause" if vp.playing else "Play"):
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
    imgui.separator_text("Scene / Layers")
    if imgui.button("Load SVG"):
        trigger_browse("svg")
    imgui.same_line()
    if imgui.button("Load G-Code"):
        trigger_browse("gcode")
    imgui.same_line()
    if imgui.button("Clear"):
        with state.lock:
            state.layers.clear()

    if state.cfg.svg_path:
        imgui.text_disabled(f"SVG: {Path(state.cfg.svg_path).name}")

    imgui.separator()
    swap_pair: tuple[int, int] | None = None
    with state.lock:
        count = len(state.layers)
        if count == 0:
            imgui.text_disabled("No toolpaths loaded.")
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
            imgui.begin_disabled(i == 0)
            if imgui.small_button("^"):
                swap_pair = (i, i - 1)
            imgui.end_disabled()
            imgui.same_line()
            imgui.begin_disabled(i == count - 1)
            if imgui.small_button("v"):
                swap_pair = (i, i + 1)
            imgui.end_disabled()
            imgui.same_line()
            imgui.text(f"{i + 1}. {layer.name}")
            imgui.same_line()
            if imgui.small_button("Save"):
                trigger_browse("save_gcode", i)
            imgui.same_line()
            if imgui.small_button("Send Pi"):
                threading.Thread(
                    target=upload_to_pi_worker,
                    args=(layer.filepath, state.cfg.pi_server_url),
                    daemon=True,
                ).start()
            imgui.text_disabled(
                f"   Draw: {layer.draw_mm/1000:.2f}m | Travel: {layer.travel_mm/1000:.2f}m | "
                f"Lifts: {layer.pen_lifts} | ETA: {format_duration(layer.est_seconds)}"
            )
            imgui.pop_id()

        if swap_pair is not None:
            a, b = swap_pair
            state.layers[a], state.layers[b] = state.layers[b], state.layers[a]

    if state.layers:
        imgui.separator()
        if imgui.button("Save G-Code As..."):
            trigger_browse("save_gcode", None)
        imgui.same_line()
        if imgui.button("Export Layers..."):
            trigger_browse("export_dir")


def gui_properties():
    cfg = state.cfg

    if imgui.begin_tab_bar("prop_tabs"):
        if imgui.begin_tab_item("Bed")[0]:
            _, cfg.bed_width = imgui.input_float("Width (mm)", cfg.bed_width, 10.0)
            _, cfg.bed_height = imgui.input_float("Height (mm)", cfg.bed_height, 10.0)
            _, cfg.auto_fit = imgui.checkbox("Auto-fit SVG to Bed", cfg.auto_fit)
            if cfg.auto_fit:
                _, cfg.margin_mm = imgui.input_float("Margin (mm)", cfg.margin_mm, 1.0)
            _, cfg.output_dir = imgui.input_text("Out Dir", cfg.output_dir)
            imgui.same_line()
            if imgui.small_button("Browse"):
                trigger_browse("dir")
            imgui.end_tab_item()

        if imgui.begin_tab_item("Servo")[0]:
            # Pen Presets dropdown + Save
            if imgui.begin_combo("Pen Preset", "Select preset..."):
                for pname, pvals in state.presets.items():
                    if imgui.selectable(pname, False)[0]:
                        cfg.pen_up_s = int(pvals["pen_up_s"])
                        cfg.pen_down_s = int(pvals["pen_down_s"])
                        cfg.dwell_sec = float(pvals["dwell_sec"])
                        cfg.draw_feed = int(pvals["draw_feed"])
                        cfg.travel_feed = int(pvals["travel_feed"])
                        state.log(f"Applied preset: {pname}")
                imgui.end_combo()

            _, cfg.pen_up_s = imgui.slider_int("Pen Up (M3 S)", cfg.pen_up_s, 0, 255)
            _, cfg.pen_down_s = imgui.slider_int("Pen Down (M3 S)", cfg.pen_down_s, 0, 255)
            _, cfg.dwell_sec = imgui.input_float("Dwell (s)", cfg.dwell_sec, 0.05, format="%.2f")
            _, cfg.draw_feed = imgui.input_int("Draw Feed", cfg.draw_feed, 100)
            _, cfg.travel_feed = imgui.input_int("Travel Feed", cfg.travel_feed, 100)

            imgui.separator()
            _, state.preset_name_input = imgui.input_text("##pname", state.preset_name_input)
            imgui.same_line()
            if imgui.small_button("Save Preset") and state.preset_name_input.strip():
                name = state.preset_name_input.strip()
                state.presets[name] = {
                    "pen_up_s": cfg.pen_up_s,
                    "pen_down_s": cfg.pen_down_s,
                    "dwell_sec": cfg.dwell_sec,
                    "draw_feed": cfg.draw_feed,
                    "travel_feed": cfg.travel_feed,
                }
                save_presets()
                state.log(f"Saved pen preset: {name}")
            imgui.end_tab_item()

        if imgui.begin_tab_item("Pipeline")[0]:
            _, cfg.linemerge = imgui.checkbox("linemerge (join paths)", cfg.linemerge)
            _, cfg.linesort = imgui.checkbox("linesort (optimize travel)", cfg.linesort)
            _, cfg.reloop = imgui.checkbox("reloop (randomize seams)", cfg.reloop)
            _, cfg.occult = imgui.checkbox("occult (hidden-line removal)", cfg.occult)
            _, cfg.splitall = imgui.checkbox("splitall (split all segments)", cfg.splitall)
            _, cfg.return_zero = imgui.checkbox("Return X0 Y0", cfg.return_zero)
            _, cfg.split_layers = imgui.checkbox("Split layers to files", cfg.split_layers)
            _, cfg.auto_clean_pen = imgui.checkbox("Auto-clean pen at layer start", cfg.auto_clean_pen)
            _, cfg.park_x = imgui.input_float("Park X (mm)", cfg.park_x, 5.0)
            _, cfg.park_y = imgui.input_float("Park Y (mm)", cfg.park_y, 5.0)
            _, cfg.clean_x = imgui.input_float("Clean X (mm)", cfg.clean_x, 5.0)
            _, cfg.clean_y = imgui.input_float("Clean Y (mm)", cfg.clean_y, 5.0)
            imgui.end_tab_item()

        if imgui.begin_tab_item("Pi Server")[0]:
            _, cfg.pi_server_url = imgui.input_text("URL", cfg.pi_server_url)
            _, state.pi.poll_enabled = imgui.checkbox("Live Poll & Viewport Crosshair", state.pi.poll_enabled)
            if state.pi.poll_enabled:
                imgui.text_disabled(
                    f"State: {state.pi.machine_state} | "
                    f"WPos: X{state.pi.wpos[0]:.1f} Y{state.pi.wpos[1]:.1f} | "
                    f"Lines: {state.pi.sent}/{state.pi.total}"
                )
            if imgui.small_button("Start"):
                threading.Thread(target=pi_post_worker, args=("/start",), daemon=True).start()
            imgui.same_line()
            if imgui.small_button("Trace"):
                threading.Thread(target=pi_post_worker, args=("/trace",), daemon=True).start()
            imgui.same_line()
            if imgui.small_button("Pause"):
                threading.Thread(target=pi_post_worker, args=("/pause",), daemon=True).start()
            imgui.same_line()
            if imgui.small_button("Resume"):
                threading.Thread(target=pi_post_worker, args=("/resume",), daemon=True).start()
            imgui.same_line()
            if imgui.small_button("ABORT"):
                threading.Thread(target=pi_post_worker, args=("/abort",), daemon=True).start()
            imgui.spacing()
            if imgui.small_button("Pen Change (Park)"):
                threading.Thread(
                    target=pi_post_worker,
                    args=("/pen/change", {"x": cfg.park_x, "y": cfg.park_y}),
                    daemon=True,
                ).start()
            imgui.same_line()
            if imgui.small_button("Clean / Prime Pen"):
                threading.Thread(
                    target=pi_post_worker,
                    args=("/pen/clean", {"x": cfg.clean_x, "y": cfg.clean_y}),
                    daemon=True,
                ).start()
            imgui.end_tab_item()

        imgui.end_tab_bar()

    imgui.spacing()
    imgui.separator()
    imgui.begin_disabled(state.is_running or not cfg.svg_path)
    if imgui.button("Generate G-Code (vpype)", imgui.ImVec2(-1, 34)):
        threading.Thread(target=run_vpype_worker, args=(cfg,), daemon=True).start()
    imgui.end_disabled()

    if state.is_running:
        imgui.text_colored(imgui.ImVec4(0.95, 0.65, 0.18, 1.0), "Running vpype...")


def gui_console():
    if imgui.small_button("Copy Log"):
        with state.lock:
            log_text = "\n".join(state.logs)
        imgui.set_clipboard_text(log_text)
        state.copy_feedback_until = time.monotonic() + 1.5

    imgui.same_line()
    if imgui.small_button("Clear Log"):
        with state.lock:
            state.logs.clear()

    if time.monotonic() < state.copy_feedback_until:
        imgui.same_line()
        imgui.text_colored(imgui.ImVec4(0.35, 0.85, 0.48, 1.0), "Copied to clipboard!")

    imgui.separator()
    imgui.begin_child("console_scroll", imgui.ImVec2(0, 0), imgui.ChildFlags_.none)
    with state.lock:
        for line in state.logs:
            imgui.text_wrapped(line)
    if imgui.get_scroll_y() >= imgui.get_scroll_max_y():
        imgui.set_scroll_here_y(1.0)
    imgui.end_child()


def show_status():
    cx, cy = state.vp.cursor_mm
    total_segs = sum(len(l.segments) for l in state.layers)
    total_eta = sum(l.est_seconds for l in state.layers)
    imgui.text(
        f"ExtruH A3 ({state.cfg.bed_width:.0f}x{state.cfg.bed_height:.0f}mm)  |  "
        f"Cursor: X {cx:6.1f}  Y {cy:6.1f} mm  |  "
        f"Layers: {len(state.layers)}  |  Segs: {total_segs}  |  "
        f"ETA: {format_duration(total_eta)}  |  Theme: {state.theme_name}"
    )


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

    runner_params.callbacks.post_init = lambda: apply_theme("Midnight Slate")
    runner_params.callbacks.show_menus = show_menus
    runner_params.callbacks.show_status = show_status

    split_right = hello_imgui.DockingSplit()
    split_right.initial_dock = "MainDockSpace"
    split_right.new_dock = "RightTop"
    split_right.direction = imgui.Dir_.right
    split_right.ratio = 0.27

    split_props = hello_imgui.DockingSplit()
    split_props.initial_dock = "RightTop"
    split_props.new_dock = "RightBottom"
    split_props.direction = imgui.Dir_.down
    split_props.ratio = 0.58

    split_bottom = hello_imgui.DockingSplit()
    split_bottom.initial_dock = "MainDockSpace"
    split_bottom.new_dock = "BottomConsole"
    split_bottom.direction = imgui.Dir_.down
    split_bottom.ratio = 0.22

    w_vp = hello_imgui.DockableWindow()
    w_vp.label = "2D Viewport"
    w_vp.dock_space_name = "MainDockSpace"
    w_vp.gui_function = gui_viewport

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
    runner_params.docking_params.dockable_windows = [w_vp, w_outliner, w_props, w_console]

    immapp.run(runner_params)


if __name__ == "__main__":
    main()
