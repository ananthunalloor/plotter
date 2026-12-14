#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "imgui-bundle>=1.5.0",
#     "pyserial>=3.5",
# ]
# ///
"""
ExtruH Direct USB Motion Tester (No Raspberry Pi Required)
Connects directly from your laptop to Arduino Nano (test sketch) or Pico 2 (grblHAL) over USB.
Run with: uv run scripts/test_motion.py
"""

import collections
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import serial
import serial.tools.list_ports
from imgui_bundle import hello_imgui, imgui, immapp, portable_file_dialogs as pfd

BAUD_RATE = 115200
PEN_UP_CMD = "M3 S120"
PEN_DOWN_CMD = "M3 S40"
BED_WIDTH = 420.0
BED_HEIGHT = 297.0
BOOT_WAIT_S = 2.5  # Max wait for the Nano to restart after the port opens
ACK_IDLE_TIMEOUT_S = 30.0  # Machine is idle but sends no "ok": the reply is lost
REALTIME_CMDS = ("?", "!", "~")
GCODE_SUFFIXES = (".gcode", ".nc", ".gc")
PREVIEW_MIN_MM = 0.7  # Shorter preview segments are merged (keeps big files fast)
NANO_LINE_MAX = 95  # Longest line the Nano firmware accepts (spaces removed)
NANO_G_CODES = {0, 1, 4, 10, 17, 20, 21, 40, 49, 54, 61, 80, 90, 91, 92, 92.1, 94}

WORD_RE = re.compile(r"([A-Z])\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+))")
DWELL_RE = re.compile(r"G0?4(?![\d.]).*?P\s*(\d+(?:\.\d*)?|\.\d+)")


class DirectSerialController:
    def __init__(self):
        self.ser: serial.Serial | None = None
        self.connected = False
        self.port_name = ""
        self.write_lock = threading.Lock()
        self.log_lock = threading.Lock()

        self.state = "Disconnected"
        self.mpos = [0.0, 0.0, 0.0]
        self.wpos = [0.0, 0.0, 0.0]
        self.wco = [0.0, 0.0, 0.0]
        self.logs = collections.deque(maxlen=300)

        # G-code lines wait here. The app sends one line, then waits for "ok".
        self.tx_queue: collections.deque[str] = collections.deque()
        self.tx_ready = threading.Condition()
        self.generation = 0
        self.ack = threading.Event()
        self.ack_error = ""
        self.last_reset = 0.0

        self.connecting = False

        # Streaming progress for G-code drawing
        self.streaming = False
        self.stream_total = 0
        self.stream_sent = 0

        threading.Thread(target=self._poll_loop, daemon=True).start()
        threading.Thread(target=self._tx_loop, daemon=True).start()

    def log(self, msg: str):
        with self.log_lock:
            self.logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def clear_logs(self):
        with self.log_lock:
            self.logs.clear()

    def list_ports(self) -> list[str]:
        return [p.device for p in serial.tools.list_ports.comports()]

    def connect(self, port: str, baud: int = BAUD_RATE):
        self.disconnect()
        ser = None
        try:
            ser = serial.Serial(port, baud, timeout=0.1, write_timeout=1.0)
            self._wait_for_boot(ser)
            ser.reset_input_buffer()
        except Exception as e:
            self.log(f"[ERROR] Failed to open {port}: {e}")
            if ser:
                ser.close()
            return
        self.mpos = [0.0, 0.0, 0.0]
        self.wpos = [0.0, 0.0, 0.0]
        self.wco = [0.0, 0.0, 0.0]
        self.state = "Idle"
        self.port_name = port
        self.ser = ser
        self.connected = True
        self.log(f"[OK] Connected to {port} @ {baud} baud")
        threading.Thread(target=self._read_loop, args=(ser,), daemon=True).start()

    def connect_async(self, port: str):
        """Connect in the background, so the window does not freeze."""
        if self.connecting:
            return
        self.connecting = True
        self.stream_total = 0

        def worker():
            try:
                self.connect(port)
            finally:
                self.connecting = False

        threading.Thread(target=worker, daemon=True).start()

    def _wait_for_boot(self, ser: serial.Serial):
        deadline = time.monotonic() + BOOT_WAIT_S
        seen = b""
        while time.monotonic() < deadline and b"Grbl" not in seen:
            seen = (seen + ser.read(ser.in_waiting or 1))[-128:]
        time.sleep(0.1)

    def disconnect(self):
        busy = (
            self.streaming
            or self.tx_queue
            or self.state.startswith(("Run", "Hold", "Jog"))
        )
        if self.ser and busy:
            self._stop_and_lift(self.ser)
        self.connected = False
        self.flush_queue()
        ser, self.ser = self.ser, None
        if ser:
            try:
                ser.close()
            except Exception:
                pass
        self.state = "Disconnected"
        if self.port_name:
            self.log(f"Disconnected from {self.port_name}")
            self.port_name = ""

    def _stop_and_lift(self, ser: serial.Serial):
        """Stop the machine before the port closes, so the pen does not stay on the paper."""
        try:
            with self.write_lock:
                self.flush_queue()
                self.last_reset = time.monotonic()
                ser.write(b"\x18")
                time.sleep(0.35)
                ser.write(f"$X\n{PEN_UP_CMD}\n".encode("ascii"))
                ser.flush()
        except Exception:
            pass  # The port is already lost

    def _read_loop(self, ser: serial.Serial):
        buf = b""
        while self.ser is ser:
            try:
                buf += ser.read(ser.in_waiting or 1)
            except Exception as e:
                if self.ser is ser:
                    self.log(f"[ERROR] Serial lost: {e}")
                    self.disconnect()
                return
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                self._handle_line(raw.decode("utf-8", errors="ignore").strip())

    def _handle_line(self, line: str):
        if not line:
            return
        if line.startswith("<") and line.endswith(">"):
            try:
                self._parse_status(line)
            except ValueError:
                self.log(f"[WARN] Bad status report: {line}")
        elif line == "ok":
            self.ack.set()
        else:
            self.log(f"RX: {line}")
            if line.startswith("error:"):
                self.ack_error = line
                self.ack.set()
            elif line.startswith("ALARM"):
                self.flush_queue()
            elif line.startswith("Grbl") and time.monotonic() - self.last_reset > 2.0:
                self.log("[WARN] The board restarted. Position and origin are lost.")
                self.flush_queue()

    def _parse_status(self, line: str):
        parts = line[1:-1].split("|")
        fields = dict(p.split(":", 1) for p in parts[1:] if ":" in p)

        def xyz(text: str) -> list[float]:
            vals = [float(x) for x in text.split(",")[:3]]
            return vals + [0.0] * (3 - len(vals))

        if "WCO" in fields:
            self.wco = xyz(fields["WCO"])
        if "MPos" in fields:
            self.mpos = xyz(fields["MPos"])
            self.wpos = [round(m - o, 3) for m, o in zip(self.mpos, self.wco)]
        elif "WPos" in fields:
            self.wpos = xyz(fields["WPos"])
            self.mpos = [round(w + o, 3) for w, o in zip(self.wpos, self.wco)]
        self.state = parts[0]

    def _poll_loop(self):
        while True:
            if self.connected and self.ser:
                try:
                    with self.write_lock:
                        self.ser.write(b"?")
                except Exception:
                    pass
            time.sleep(0.25)

    def send_realtime(self, b: bytes, label: str = ""):
        if not self.connected or not self.ser:
            return
        try:
            with self.write_lock:
                self.ser.write(b)
            if label:
                self.log(f"RT: {label}")
        except Exception as e:
            self.log(f"[ERROR] RT send: {e}")

    def send_line(self, cmd: str, quiet: bool = False, tag: tuple | None = None):
        """Queue a command. tag marks plot lines: ("plot", index, file_line) or ("end",)."""
        if not self.connected:
            self.log("[WARN] Not connected.")
            return
        clean = cmd.strip()
        if not clean:
            return
        if clean in REALTIME_CMDS:
            self.send_realtime(clean.encode("ascii"), clean)
            return
        with self.tx_ready:
            self.tx_queue.append((clean, quiet, tag))
            self.tx_ready.notify()

    def send_sequence(self, cmds: list[str], quiet: bool = False):
        if not self.connected:
            self.log("[WARN] Not connected.")
            return
        for c in cmds:
            self.send_line(c, quiet=quiet)

    def flush_queue(self):
        with self.tx_ready:
            self.generation += 1
            self.tx_queue.clear()
        self.streaming = False
        self.ack.set()

    def _tx_loop(self):
        while True:
            with self.tx_ready:
                while not self.tx_queue:
                    self.tx_ready.wait()
                cmd, quiet, tag = self.tx_queue.popleft()
                gen = self.generation
            try:
                with self.write_lock:
                    if gen != self.generation or not self.ser:
                        continue
                    self.ack.clear()
                    self.ack_error = ""
                    self.ser.write((cmd + "\n").encode("ascii"))
                if not quiet:
                    self.log(f"TX: {cmd}")
            except Exception as e:
                self.log(f"[ERROR] TX failed: {e}")
                self.flush_queue()
                continue
            where = f"G-code line {tag[2]}: " if tag and tag[0] == "plot" else ""
            self._wait_for_ok(cmd, gen, where)
            if not tag or gen != self.generation:
                continue  # Manual command, or the queue was cleared
            if tag[0] == "plot":
                self.stream_sent = tag[1]
            else:
                self.streaming = False
                self.log("[OK] G-Code plot finished!")

    def _wait_for_ok(self, cmd: str, gen: int, where: str = ""):
        dwell = DWELL_RE.search(cmd.upper())  # A long dwell is not a lost reply
        limit = ACK_IDLE_TIMEOUT_S + (float(dwell.group(1)) if dwell else 0.0)
        idle_since = None
        while not self.ack.wait(0.1):
            if gen != self.generation:
                return
            if self.state != "Idle":
                idle_since = None
            elif idle_since is None:
                idle_since = time.monotonic()
            elif time.monotonic() - idle_since > limit:
                self.log(f"[ERROR] {where}No reply to '{cmd}'. Queue cleared.")
                self.flush_queue()
                return
        if self.ack_error and gen == self.generation:
            self.log(f"[ERROR] {where}'{cmd}' gave {self.ack_error}. Queue cleared.")
            self.flush_queue()

    def emergency_abort(self):
        if not self.connected or not self.ser:
            self.log("[WARN] Not connected.")
            return
        try:
            with self.write_lock:
                self.flush_queue()
                self.last_reset = time.monotonic()
                self.ser.write(b"\x18")
        except Exception as e:
            self.log(f"[ERROR] ABORT failed: {e}")
            return
        self.log("RT: Ctrl-X Soft Reset")
        time.sleep(0.35)
        self.send_line("$X")
        self.send_line(PEN_UP_CMD)
        self.log("[WARN] EMERGENCY ABORT executed (Ctrl-X + Pen Up)")


# ---------------------------------------------------------------------------
# G-Code Parsing & WSL-Safe File Picker
# ---------------------------------------------------------------------------
@dataclass
class LoadedGCode:
    filepath: str = ""
    name: str = ""
    commands: list[str] = field(default_factory=list)
    segments: list[tuple[tuple[float, float], tuple[float, float], bool]] = field(
        default_factory=list
    )
    draw_mm: float = 0.0
    travel_mm: float = 0.0
    line_numbers: list[int] = field(default_factory=list)  # File line of each command
    bounds: tuple[float, float, float, float] | None = (
        None  # min x, max x, min y, max y
    )
    warnings: list[str] = field(default_factory=list)


@dataclass
class FallbackPickerState:
    active: bool = False
    current_dir: Path = field(default_factory=Path.home)
    selected_name: str = ""


@dataclass
class UIState:
    ports: list[str] = field(default_factory=list)
    selected_port_idx: int = 0
    step_mm: float = 10.0
    jog_feed: int = 2500
    square_size: float = 50.0
    pen_down_test: bool = False
    show_travels: bool = True
    raw_cmd: str = ""
    copy_feedback_until: float = 0.0
    last_port_scan: float = 0.0
    gcode: LoadedGCode = field(default_factory=LoadedGCode)
    open_dialog: pfd.open_file | None = None
    picker: FallbackPickerState = field(default_factory=FallbackPickerState)
    dialog_busy: bool = False


ctrl = DirectSerialController()
ui = UIState()


def is_wsl() -> bool:
    return "microsoft" in platform.release().lower() or os.path.exists(
        "/proc/sys/fs/binfmt_misc/WSLInterop"
    )


def has_linux_pfd_backend() -> bool:
    if sys.platform != "linux":
        return True
    return any(
        shutil.which(cmd) for cmd in ("zenity", "kdialog", "matedialog", "qarma")
    )


def simplify_segments(segments, min_mm: float):
    """Merge very short neighbour segments of the same type, for the preview only."""
    out = []
    pending = None  # [start, end, is_draw]
    for start, end, is_draw in segments:
        if pending and (pending[2] != is_draw or pending[1] != start):
            out.append(tuple(pending))
            pending = None
        if pending:
            pending[1] = end
        else:
            pending = [start, end, is_draw]
        if math.dist(pending[0], pending[1]) >= min_mm:
            out.append(tuple(pending))
            pending = None
    if pending:
        out.append(tuple(pending))
    return out


def read_gcode(lines):
    """Follow the G-code the same way the firmware does, to build the preview."""
    g = LoadedGCode()
    segments = []
    x, y = 0.0, 0.0  # Position in preview (work) coordinates
    ox, oy = 0.0, 0.0  # G92 offset made inside the file
    pen_down, absolute, unit, motion = False, True, 1.0, 0
    unsupported, too_long = [], []

    for number, raw in enumerate(lines, 1):
        clean = re.sub(r"\(.*?\)", "", raw).split(";")[0]
        clean = clean.encode("ascii", "ignore").decode().strip()
        if not clean or clean == "%" or clean in REALTIME_CMDS:
            continue
        g.commands.append(clean)
        g.line_numbers.append(number)
        if len("".join(clean.split())) > NANO_LINE_MAX:
            too_long.append(number)

        words = [
            (letter, float(value)) for letter, value in WORD_RE.findall(clean.upper())
        ]
        values = dict(words)
        g_codes = [v for letter, v in words if letter == "G"]
        for code in g_codes:
            if code not in NANO_G_CODES:
                unsupported.append((number, f"G{code:g}"))
            if code in (20, 21):
                unit = 25.4 if code == 20 else 1.0
            elif code in (90, 91):
                absolute = code == 90
            elif code in (0, 1, 2, 3):
                motion = int(code)
        for letter, value in words:
            if letter == "M" and value == 3:
                pen_down = values.get("S", 120.0) < 80.0
            elif letter == "M" and value in (2, 5, 30):
                pen_down = False

        has_x, has_y = "X" in values, "Y" in values
        if 92.1 in g_codes:
            ox, oy = 0.0, 0.0
        if 92 in g_codes or (10 in g_codes and values.get("L") == 20):
            if has_x:
                ox = x - values["X"] * unit
            if has_y:
                oy = y - values["Y"] * unit
            continue
        if any(c in (4, 10, 28, 30, 53, 92.1) for c in g_codes) or not (has_x or has_y):
            continue

        nx, ny = x, y
        if has_x:
            nx = values["X"] * unit + ox if absolute else x + values["X"] * unit
        if has_y:
            ny = values["Y"] * unit + oy if absolute else y + values["Y"] * unit
        if (nx, ny) == (x, y):
            continue
        is_draw = pen_down and motion != 0
        if is_draw:
            g.draw_mm += math.hypot(nx - x, ny - y)
        else:
            g.travel_mm += math.hypot(nx - x, ny - y)
        segments.append(((x, y), (nx, ny), is_draw))
        x, y = nx, ny

    if segments:
        xs = [end[0] for _, end, _ in segments]
        ys = [end[1] for _, end, _ in segments]
        g.bounds = (min(xs), max(xs), min(ys), max(ys))

    min_mm = PREVIEW_MIN_MM
    g.segments = simplify_segments(segments, min_mm)
    while len(g.segments) > 30000 and min_mm < 20:
        min_mm *= 2
        g.segments = simplify_segments(segments, min_mm)

    if unsupported:
        number, code = unsupported[0]
        g.warnings.append(
            f"Line {number}: the Nano test firmware does not accept {code} "
            f"({len(unsupported)} in total). The plot stops there. Arcs show as straight lines."
        )
    if too_long:
        g.warnings.append(f"Line {too_long[0]} is too long for the Nano firmware.")
    if g.commands and g.draw_mm == 0:
        g.warnings.append(
            "No pen-down moves. This app uses M3 S40 (down) and M3 S120 (up)."
        )
    return g


def parse_gcode_file(filepath: str):
    if ctrl.streaming:
        ctrl.log("[WARN] Stop the plot before you load another file.")
        return
    p = Path(filepath)
    if not p.is_file():
        ctrl.log(f"[ERROR] File not found: {filepath}")
        return

    try:
        with open(p, "r", encoding="utf-8-sig", errors="ignore") as f:
            g = read_gcode(f)
        g.filepath, g.name = str(p), p.name
        ui.gcode = g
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


# ---------------------------------------------------------------------------
# Actions & Theme
# ---------------------------------------------------------------------------
def apply_clean_style():
    s = imgui.get_style()
    s.window_padding = imgui.ImVec2(12, 12)
    s.frame_padding = imgui.ImVec2(8, 5)
    s.item_spacing = imgui.ImVec2(8, 8)
    s.cell_padding = imgui.ImVec2(10, 6)
    s.window_rounding = 4.0
    s.child_rounding = 4.0
    s.frame_rounding = 4.0
    s.grab_rounding = 3.0
    s.frame_border_size = 1.0
    s.child_border_size = 1.0

    Col = imgui.Col_
    s.set_color_(Col.window_bg, imgui.ImVec4(0.09, 0.10, 0.12, 1.0))
    s.set_color_(Col.child_bg, imgui.ImVec4(0.06, 0.07, 0.09, 1.0))
    s.set_color_(Col.popup_bg, imgui.ImVec4(0.11, 0.13, 0.16, 1.0))
    s.set_color_(Col.border, imgui.ImVec4(0.18, 0.21, 0.26, 1.0))
    s.set_color_(Col.frame_bg, imgui.ImVec4(0.13, 0.15, 0.19, 1.0))
    s.set_color_(Col.frame_bg_hovered, imgui.ImVec4(0.18, 0.21, 0.27, 1.0))
    s.set_color_(Col.button, imgui.ImVec4(0.15, 0.18, 0.23, 1.0))
    s.set_color_(Col.button_hovered, imgui.ImVec4(0.20, 0.38, 0.52, 1.0))
    s.set_color_(Col.button_active, imgui.ImVec4(0.16, 0.50, 0.68, 1.0))


def refresh_ports():
    ui.last_port_scan = time.monotonic()
    ui.ports = ctrl.list_ports()
    if ui.selected_port_idx >= len(ui.ports):
        ui.selected_port_idx = 0


def jog(dx: float, dy: float):
    ctrl.send_line(
        f"$J=G91 X{dx * ui.step_mm:.2f} Y{dy * ui.step_mm:.2f} F{ui.jog_feed}"
    )


def run_square_test():
    s = ui.square_size
    f = ui.jog_feed
    cmds = ["G21", "G90", PEN_UP_CMD, "G4 P0.20", f"G0 X0 Y0 F{f}"]
    if ui.pen_down_test:
        cmds += [PEN_DOWN_CMD, "G4 P0.20"]
    cmds += [
        f"G1 X{s:.2f} Y0 F{f}",
        f"G1 X{s:.2f} Y{s:.2f} F{f}",
        f"G1 X0 Y{s:.2f} F{f}",
        f"G1 X0 Y0 F{f}",
        PEN_UP_CMD,
    ]
    ctrl.log(
        f"Running {s:.0f}mm square test (pen {'DOWN' if ui.pen_down_test else 'UP'})"
    )
    ctrl.send_sequence(cmds)


def run_diagonal_test():
    s = ui.square_size
    f = ui.jog_feed
    cmds = [
        "G21",
        "G90",
        PEN_UP_CMD,
        "G4 P0.20",
        f"G0 X0 Y0 F{f}",
        f"G1 X{s:.2f} Y{s:.2f} F{f}",
        f"G1 X0 Y0 F{f}",
        f"G1 X{s:.2f} Y0 F{f}",
        f"G1 X0 Y{s:.2f} F{f}",
        f"G1 X0 Y0 F{f}",
    ]
    ctrl.log(f"Running {s:.0f}mm CoreXY diagonal test (Motor A / Motor B check)")
    ctrl.send_sequence(cmds)


def start_gcode_plot():
    if not ctrl.connected:
        ctrl.log("[WARN] Connect to USB serial first.")
        return
    if not ui.gcode.commands:
        ctrl.log("[WARN] Load a .gcode file first.")
        return
    if ctrl.streaming:
        ctrl.log("[WARN] Already plotting.")
        return
    g = ui.gcode
    ctrl.stream_total = len(g.commands)
    ctrl.stream_sent = 0
    ctrl.streaming = True
    ctrl.log(f"Starting G-Code plot: {g.name} ({ctrl.stream_total} lines)")
    # Known start state: mm, absolute, pen up. An earlier G91 or G20 cannot spoil the plot.
    for cmd in ("G21", "G90", PEN_UP_CMD):
        ctrl.send_line(cmd, quiet=True)
    for index, (cmd, number) in enumerate(zip(g.commands, g.line_numbers), 1):
        ctrl.send_line(cmd, quiet=True, tag=("plot", index, number))
    ctrl.send_line(PEN_UP_CMD, quiet=True, tag=("end",))


# ---------------------------------------------------------------------------
# Main GUI
# ---------------------------------------------------------------------------
def em(n: float) -> float:
    """Size in font units, so the layout follows the screen scaling."""
    return imgui.get_font_size() * n


def column_width(columns: int) -> float:
    """Width of one of N equal items on the current line."""
    gap = imgui.get_style().item_spacing.x
    return (imgui.get_content_region_avail().x - gap * (columns - 1)) / columns


def button_width(label: str) -> float:
    return max(
        em(5),
        imgui.calc_text_size(label).x + 2 * imgui.get_style().frame_padding.x + em(1),
    )


def text_colored_wrapped(color: imgui.ImVec4, text: str):
    imgui.push_style_color(imgui.Col_.text, color)
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def draw_connection_panel():
    flags = imgui.ChildFlags_.borders | imgui.ChildFlags_.auto_resize_y
    imgui.begin_child("connection", imgui.ImVec2(0, 0), flags)
    if not ui.ports and time.monotonic() - ui.last_port_scan > 1.0:
        refresh_ports()

    preview = ui.ports[ui.selected_port_idx] if ui.ports else "No serial ports found"
    imgui.set_next_item_width(em(15))
    if imgui.begin_combo("##port", preview):
        for i, p in enumerate(ui.ports):
            if imgui.selectable(p, i == ui.selected_port_idx)[0]:
                ui.selected_port_idx = i
        imgui.end_combo()

    imgui.same_line()
    if imgui.button("Refresh", imgui.ImVec2(button_width("Refresh"), 0)):
        refresh_ports()

    imgui.same_line()
    size = imgui.ImVec2(button_width("Connecting..."), 0)
    if ctrl.connecting:
        imgui.begin_disabled()
        imgui.button("Connecting...", size)
        imgui.end_disabled()
    elif not ctrl.connected:
        imgui.begin_disabled(not ui.ports)
        if imgui.button("Connect", size):
            ctrl.connect_async(ui.ports[ui.selected_port_idx])
        imgui.end_disabled()
    elif imgui.button("Disconnect", size):
        ctrl.disconnect()

    status = f"[{ctrl.state}]   X: {ctrl.wpos[0]:.2f} mm   Y: {ctrl.wpos[1]:.2f} mm"
    imgui.same_line(0, em(1.5))
    if imgui.get_content_region_avail().x < imgui.calc_text_size(status).x:
        imgui.new_line()  # Not enough room: use the next line
    imgui.align_text_to_frame_padding()
    color = (
        imgui.ImVec4(0.25, 0.85, 0.48, 1.0)
        if ctrl.connected
        else imgui.ImVec4(0.92, 0.35, 0.35, 1.0)
    )
    imgui.text_colored(color, status)
    imgui.end_child()


def draw_control_panel():
    busy = ctrl.streaming  # No manual motion during a plot

    imgui.separator_text("Manual Jog")
    imgui.begin_disabled(busy)
    step_w = column_width(4)
    for idx, step in enumerate((1.0, 10.0, 50.0, 100.0)):
        if idx > 0:
            imgui.same_line()
        active = ui.step_mm == step
        if active:
            imgui.push_style_color(
                imgui.Col_.button, imgui.ImVec4(0.16, 0.52, 0.70, 1.0)
            )
        if imgui.button(f"{step:.0f} mm", imgui.ImVec2(step_w, 0)):
            ui.step_mm = step
        if active:
            imgui.pop_style_color()

    imgui.text("Feed (mm/min)")
    imgui.set_next_item_width(-1)
    _, ui.jog_feed = imgui.slider_int("##feed", ui.jog_feed, 500, 4500)

    gap = imgui.get_style().item_spacing.x
    pad = imgui.ImVec2(min(column_width(3), em(6.5)), em(1.9))
    left = imgui.get_cursor_pos_x() + max(
        0.0, (column_width(1) - (pad.x * 3 + gap * 2)) * 0.5
    )
    imgui.set_cursor_pos_x(left + pad.x + gap)
    if imgui.button("Y+", pad):
        jog(0, 1)
    imgui.set_cursor_pos_x(left)
    if imgui.button("X-", pad):
        jog(-1, 0)
    imgui.same_line()
    if imgui.button("0, 0", pad):
        ctrl.send_sequence(["G90", f"G0 X0 Y0 F{ui.jog_feed}"])
    imgui.same_line()
    if imgui.button("X+", pad):
        jog(1, 0)
    imgui.set_cursor_pos_x(left + pad.x + gap)
    if imgui.button("Y-", pad):
        jog(0, -1)
    imgui.end_disabled()

    imgui.separator_text("Pen Servo & Machine")
    imgui.begin_disabled(busy)
    half = column_width(2)
    if imgui.button("Pen Up (M3 S120)", imgui.ImVec2(half, 0)):
        ctrl.send_line(PEN_UP_CMD)
    imgui.same_line()
    if imgui.button("Pen Down (M3 S40)", imgui.ImVec2(half, 0)):
        ctrl.send_line(PEN_DOWN_CMD)
    third = column_width(3)
    if imgui.button("Home ($H)", imgui.ImVec2(third, 0)):
        ctrl.send_line("$H")
    imgui.same_line()
    if imgui.button("Unlock ($X)", imgui.ImVec2(third, 0)):
        ctrl.send_line("$X")
    imgui.same_line()
    if imgui.button("Set Origin", imgui.ImVec2(third, 0)):
        ctrl.send_line("G92 X0 Y0")
    imgui.end_disabled()

    draw_test_controls()


def draw_safety_row():
    """Pause, resume and abort. Always visible, also during a plot."""
    third = column_width(3)
    if imgui.button("Pause (!)", imgui.ImVec2(third, em(2.1))):
        ctrl.send_realtime(b"!", "Feed Hold (!)")
    imgui.same_line()
    if imgui.button("Resume (~)", imgui.ImVec2(third, em(2.1))):
        ctrl.send_realtime(b"~", "Cycle Start (~)")
    imgui.same_line()
    imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.72, 0.14, 0.14, 1.0))
    imgui.push_style_color(
        imgui.Col_.button_hovered, imgui.ImVec4(0.88, 0.20, 0.20, 1.0)
    )
    if imgui.button("ABORT", imgui.ImVec2(third, em(2.1))):
        ctrl.emergency_abort()
    imgui.pop_style_color(2)


def draw_test_controls():
    busy = ctrl.streaming
    imgui.separator_text("Quick Calibration Tests")
    imgui.begin_disabled(busy)
    imgui.text("Test size (mm)")
    imgui.set_next_item_width(-1)
    _, ui.square_size = imgui.slider_float(
        "##size", ui.square_size, 10.0, 200.0, "%.0f mm"
    )
    _, ui.pen_down_test = imgui.checkbox(
        "Lower pen during square test", ui.pen_down_test
    )
    half = column_width(2)
    if imgui.button("Run Square Test", imgui.ImVec2(half, 0)):
        run_square_test()
    imgui.same_line()
    if imgui.button("CoreXY Diagonal Test", imgui.ImVec2(half, 0)):
        run_diagonal_test()
    imgui.end_disabled()


def draw_gcode_panel():
    imgui.separator_text("Draw Image from G-Code")
    third = column_width(3)
    imgui.begin_disabled(ctrl.streaming or ui.dialog_busy or ui.open_dialog is not None)
    if imgui.button("Load .gcode", imgui.ImVec2(third, em(2.1))):
        trigger_load_gcode()
    imgui.end_disabled()
    imgui.same_line()
    imgui.begin_disabled(not ui.gcode.commands or ctrl.streaming or not ctrl.connected)
    imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.14, 0.48, 0.28, 1.0))
    if imgui.button("Plot G-Code", imgui.ImVec2(third, em(2.1))):
        start_gcode_plot()
    imgui.pop_style_color()
    imgui.end_disabled()
    imgui.same_line()
    imgui.begin_disabled(not ctrl.streaming)
    if imgui.button("Stop Plot", imgui.ImVec2(third, em(2.1))):
        ctrl.emergency_abort()
    imgui.end_disabled()

    g = ui.gcode
    if g.name:
        text_colored_wrapped(
            imgui.ImVec4(0.30, 0.84, 0.96, 1.0),
            f"File: {g.name}  ({g.draw_mm / 1000:.2f}m draw | {len(g.commands)} lines)",
        )
    else:
        imgui.text_wrapped("No .gcode loaded. Load a file to preview and plot.")

    if ctrl.stream_total > 0:
        frac = min(1.0, ctrl.stream_sent / ctrl.stream_total)
        imgui.progress_bar(
            frac, imgui.ImVec2(-1, 0), f"{ctrl.stream_sent} / {ctrl.stream_total} lines"
        )

    orange = imgui.ImVec4(0.96, 0.68, 0.20, 1.0)
    for warning in g.warnings:
        text_colored_wrapped(orange, warning)
    if g.bounds:
        wx, wy = ctrl.wco[0], ctrl.wco[1]
        x1, x2, y1, y2 = (
            g.bounds[0] + wx,
            g.bounds[1] + wx,
            g.bounds[2] + wy,
            g.bounds[3] + wy,
        )
        if x1 < -0.01 or y1 < -0.01 or x2 > BED_WIDTH + 0.01 or y2 > BED_HEIGHT + 0.01:
            text_colored_wrapped(
                orange,
                f"Outside the bed: X {x1:.0f} to {x2:.0f}, Y {y1:.0f} to {y2:.0f} mm. "
                "The firmware limits the motion, so the drawing will be distorted.",
            )

    _, ui.show_travels = imgui.checkbox("Show pen-up travel lines", ui.show_travels)
    draw_bed_preview()


def draw_bed_preview():
    """Bed preview in machine coordinates. It fits the free space and never draws outside it."""
    avail = imgui.get_content_region_avail()
    margin = 10.0  # Room for the pen marker at the bed edges
    area_w = max(avail.x, em(14))
    area_h = max(avail.y, em(9))
    scale = min((area_w - 2 * margin) / BED_WIDTH, (area_h - 2 * margin) / BED_HEIGHT)
    bed_w, bed_h = BED_WIDTH * scale, BED_HEIGHT * scale

    start = imgui.get_cursor_screen_pos()
    imgui.dummy(imgui.ImVec2(area_w, bed_h + 2 * margin))
    left = start.x + (area_w - bed_w) * 0.5
    top = start.y + margin
    bottom = top + bed_h
    low = imgui.ImVec2(left, top)
    high = imgui.ImVec2(left + bed_w, bottom)
    dl = imgui.get_window_draw_list()

    def color(r, g, b, a=1.0):
        return imgui.get_color_u32(imgui.ImVec4(r, g, b, a))

    def point(x, y):
        return imgui.ImVec2(left + x * scale, bottom - y * scale)

    dl.add_rect_filled(low, high, color(0.05, 0.06, 0.07))
    dl.push_clip_rect(low, imgui.ImVec2(high.x + 1, high.y + 1), True)

    # 50mm grid
    grid = color(0.13, 0.15, 0.19)
    for gx in range(50, int(BED_WIDTH), 50):
        dl.add_line(point(gx, 0), point(gx, BED_HEIGHT), grid, 1.0)
    for gy in range(50, int(BED_HEIGHT), 50):
        dl.add_line(point(0, gy), point(BED_WIDTH, gy), grid, 1.0)

    # Toolpaths, moved by the origin set with "Set Origin"
    wx, wy = ctrl.wco[0], ctrl.wco[1]
    draw_col = color(0.30, 0.84, 0.96)
    travel_col = color(0.96, 0.62, 0.04, 0.25)
    for (x1, y1), (x2, y2), is_draw in ui.gcode.segments:
        if not is_draw and not ui.show_travels:
            continue
        dl.add_line(
            point(x1 + wx, y1 + wy),
            point(x2 + wx, y2 + wy),
            draw_col if is_draw else travel_col,
            1.3 if is_draw else 0.8,
        )
    dl.pop_clip_rect()

    # Border, X (red) and Y (green) axes
    dl.add_rect(low, high, color(0.24, 0.28, 0.35))
    dl.add_line(point(0, 0), point(BED_WIDTH, 0), color(0.85, 0.25, 0.25, 0.9), 2.0)
    dl.add_line(point(0, 0), point(0, BED_HEIGHT), color(0.25, 0.85, 0.45, 0.9), 2.0)

    # Live pen crosshair
    pen = point(
        max(0.0, min(BED_WIDTH, ctrl.mpos[0])), max(0.0, min(BED_HEIGHT, ctrl.mpos[1]))
    )
    green = color(0.25, 0.90, 0.48)
    dl.add_line(
        imgui.ImVec2(pen.x - 7, pen.y), imgui.ImVec2(pen.x + 7, pen.y), green, 1.5
    )
    dl.add_line(
        imgui.ImVec2(pen.x, pen.y - 7), imgui.ImVec2(pen.x, pen.y + 7), green, 1.5
    )
    dl.add_circle(pen, 5.0, green, 16, 1.5)


def draw_console_panel():
    copied = time.monotonic() < ui.copy_feedback_until
    copy_label = ("Copied!" if copied else "Copy") + "###copy"
    send_w, copy_w, clear_w = (
        button_width("Send"),
        button_width("Copied!"),
        button_width("Clear Console"),
    )
    gap = imgui.get_style().item_spacing.x

    imgui.set_next_item_width(
        max(
            em(8),
            imgui.get_content_region_avail().x - send_w - copy_w - clear_w - 3 * gap,
        )
    )
    enter_pressed, ui.raw_cmd = imgui.input_text_with_hint(
        "##raw",
        "G-code command, then Enter",
        ui.raw_cmd,
        imgui.InputTextFlags_.enter_returns_true,
    )
    imgui.same_line()
    if imgui.button("Send", imgui.ImVec2(send_w, 0)) or enter_pressed:
        if ctrl.streaming and ui.raw_cmd.strip() not in REALTIME_CMDS:
            ctrl.log("[WARN] A plot is running. The command was not sent.")
        else:
            ctrl.send_line(ui.raw_cmd)
            ui.raw_cmd = ""
    imgui.same_line()
    if imgui.button(copy_label, imgui.ImVec2(copy_w, 0)):
        with ctrl.log_lock:
            imgui.set_clipboard_text("\n".join(ctrl.logs))
        ui.copy_feedback_until = time.monotonic() + 1.5
    imgui.same_line()
    if imgui.button("Clear Console", imgui.ImVec2(clear_w, 0)):
        ctrl.clear_logs()

    imgui.begin_child("log_scroll", imgui.ImVec2(0, 0), imgui.ChildFlags_.borders)
    with ctrl.log_lock:
        for line in ctrl.logs:
            if "[ERROR]" in line or "ABORT" in line:
                col = imgui.ImVec4(0.95, 0.40, 0.40, 1.0)
            elif "[WARN]" in line:
                col = imgui.ImVec4(0.96, 0.68, 0.20, 1.0)
            elif "[OK]" in line:
                col = imgui.ImVec4(0.30, 0.88, 0.50, 1.0)
            elif "TX:" in line:
                col = imgui.ImVec4(0.45, 0.82, 0.98, 1.0)
            else:
                col = imgui.ImVec4(0.78, 0.81, 0.86, 1.0)
            text_colored_wrapped(col, line)
    if imgui.get_scroll_y() >= imgui.get_scroll_max_y() - 1.0:
        imgui.set_scroll_here_y(1.0)
    imgui.end_child()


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


def main():
    refresh_ports()
    params = hello_imgui.RunnerParams()
    params.app_window_params.window_title = "ExtruH Direct USB Motion Tester"
    params.app_window_params.window_geometry.size = (1100, 840)
    params.callbacks.show_gui = gui
    params.callbacks.setup_imgui_style = apply_clean_style
    params.fps_idling.fps_idle = 15.0
    immapp.run(params)
    ctrl.disconnect()


if __name__ == "__main__":
    main()
