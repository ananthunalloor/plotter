"""Load G-code files. The file dialog works also in WSL and without a dialog program."""

import shutil
import subprocess
import threading
from pathlib import Path

from imgui_bundle import portable_file_dialogs as pfd

from .constants import GCODE_SUFFIXES, MAX_FILE_MB
from .gcode import read_gcode
from .state import ctrl, ui
from .util import has_linux_pfd_backend, is_wsl


def parse_gcode_file(filepath: str):
    if ctrl.streaming:
        ctrl.log("[WARN] Stop the plot before you load another file.")
        return
    p = Path(filepath)
    if not p.is_file():
        ctrl.log(f"[ERROR] File not found: {filepath}")
        return
    if p.stat().st_size > MAX_FILE_MB * 1024 * 1024:
        ctrl.log(
            f"[ERROR] {p.name} is larger than {MAX_FILE_MB} MB. It was not loaded."
        )
        return
    if p.suffix.lower() not in GCODE_SUFFIXES:
        ctrl.log(
            f"[WARN] {p.name} is not a .gcode, .nc or .gc file. It is read as G-code."
        )

    try:
        with open(p, "r", encoding="utf-8-sig", errors="ignore") as f:
            g = read_gcode(f)
        g.filepath, g.name = str(p), p.name
        ui.gcode = g
        ui.force_plot = False
        ctrl.stream_total = 0
        ctrl.log(
            f"[OK] Loaded {p.name}: {len(g.commands)} commands, "
            f"Draw {g.draw_mm / 1000:.2f}m, Travel {g.travel_mm / 1000:.2f}m"
        )
        for warning in g.warnings:
            ctrl.log(f"[WARN] {warning}")
    except Exception as e:
        ctrl.log(f"[ERROR] Failed parsing {p.name}: {e}")


def _wsl_browse_worker():
    try:
        ps = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$f = New-Object System.Windows.Forms.Form; $f.TopMost = $true; "
            "$d = New-Object System.Windows.Forms.OpenFileDialog; "
            "$d.Title = 'Select G-Code File'; "
            "$d.Filter = 'G-Code Files (*.gcode;*.nc;*.gc)|*.gcode;*.nc;*.gc|All Files (*.*)|*.*'; "
            "if ($d.ShowDialog($f) -eq 'OK') { [Console]::Out.Write($d.FileName) }"
        )
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", ps],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
        win_path = res.stdout.strip()
        if win_path:
            try:
                wsl_path = subprocess.check_output(
                    ["wslpath", "-u", win_path], text=True
                ).strip()
            except Exception:
                wsl_path = win_path
            parse_gcode_file(wsl_path)
        elif res.returncode != 0:
            ui.picker.active = True
    except Exception:
        ui.picker.active = True
    finally:
        ui.dialog_busy = False


def trigger_load_gcode():
    if ui.dialog_busy or ui.open_dialog is not None:
        return
    if is_wsl() and shutil.which("powershell.exe"):
        ui.dialog_busy = True
        threading.Thread(target=_wsl_browse_worker, daemon=True).start()
    elif has_linux_pfd_backend():
        ui.open_dialog = pfd.open_file(
            "Select G-Code", filters=["G-Code Files", "*.gcode *.nc *.gc"]
        )
    else:
        ui.picker.active = True


def list_picker_entries(folder: Path) -> list[tuple[Path, bool]]:
    entries = []
    for entry in folder.iterdir():
        if entry.name.startswith("."):
            continue
        try:
            is_dir = entry.is_dir()
        except OSError:
            continue
        if is_dir or entry.suffix.lower() in GCODE_SUFFIXES:
            entries.append((entry, is_dir))
    return sorted(entries, key=lambda item: (not item[1], item[0].name.lower()))
