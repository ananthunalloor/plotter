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
from imgui_bundle import imgui, immapp, portable_file_dialogs as pfd

BAUD_RATE = 115200
PEN_UP_CMD = "M3 S120"
PEN_DOWN_CMD = "M3 S40"
BED_WIDTH = 420.0
BED_HEIGHT = 297.0
BOOT_WAIT_S = 2.5          # Max wait for the Nano to restart after the port opens
ACK_IDLE_TIMEOUT_S = 30.0  # Machine is idle but sends no "ok": the reply is lost
REALTIME_CMDS = ("?", "!", "~")

COORD_RE = re.compile(r"([XY])([-+]?\d*\.?\d+)")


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

    def _wait_for_boot(self, ser: serial.Serial):
        deadline = time.monotonic() + BOOT_WAIT_S
        seen = b""
        while time.monotonic() < deadline and b"Grbl" not in seen:
            seen = (seen + ser.read(ser.in_waiting or 1))[-128:]
        time.sleep(0.1)

    def disconnect(self):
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

    def send_line(self, cmd: str, quiet: bool = False):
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
            self.tx_queue.append((clean, quiet))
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
                cmd, quiet = self.tx_queue.popleft()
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
            self._wait_for_ok(cmd, gen)
            if self.streaming and gen == self.generation:
                self.stream_sent += 1
                if self.stream_sent >= self.stream_total:
                    self.streaming = False
                    self.log("[OK] G-Code plot finished!")

    def _wait_for_ok(self, cmd: str, gen: int):
        idle_since = None
        while not self.ack.wait(0.1):
            if gen != self.generation:
                return
            if self.state != "Idle":
                idle_since = None
            elif idle_since is None:
                idle_since = time.monotonic()
            elif time.monotonic() - idle_since > ACK_IDLE_TIMEOUT_S:
                self.log(f"[ERROR] No reply to '{cmd}'. Queue cleared.")
                self.flush_queue()
                return
        if self.ack_error and gen == self.generation:
            self.log(f"[ERROR] '{cmd}' gave {self.ack_error}. Queue cleared.")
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
    return (
        "microsoft" in platform.release().lower()
        or os.path.exists("/proc/sys/fs/binfmt_misc/WSLInterop")
    )


def has_linux_pfd_backend() -> bool:
    if sys.platform != "linux":
        return True
    return any(shutil.which(cmd) for cmd in ("zenity", "kdialog", "matedialog", "qarma"))


def parse_gcode_file(filepath: str):
    p = Path(filepath)
    if not p.is_file():
        ctrl.log(f"[ERROR] File not found: {filepath}")
        return

    commands: list[str] = []
    segments: list[tuple[tuple[float, float], tuple[float, float], bool]] = []
    cx, cy = 0.0, 0.0
    pen_down = False
    abs_mode = True
    draw_mm = 0.0
    travel_mm = 0.0

    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            for raw in f:
                clean = re.sub(r"\(.*?\)", "", raw).split(";")[0].strip()
                if not clean:
                    continue
                commands.append(clean)
                up = clean.upper()
                if "G90" in up:
                    abs_mode = True
                if "G91" in up:
                    abs_mode = False
                if up.startswith("M5"):
                    pen_down = False
                    continue
                if up.startswith("M3"):
                    m = re.search(r"S(\d+\.?\d*)", up)
                    if m:
                        pen_down = float(m.group(1)) < 80.0
                    continue
                if up.startswith(("G0", "G1")):
                    nx, ny = cx, cy
                    for axis, val in COORD_RE.findall(up):
                        v = float(val)
                        if axis == "X":
                            nx = v if abs_mode else (cx + v)
                        elif axis == "Y":
                            ny = v if abs_mode else (cy + v)
                    if nx != cx or ny != cy:
                        d = math.hypot(nx - cx, ny - cy)
                        is_draw = pen_down and up.startswith("G1")
                        if is_draw:
                            draw_mm += d
                        else:
                            travel_mm += d
                        segments.append(((cx, cy), (nx, ny), is_draw))
                        cx, cy = nx, ny

        ui.gcode = LoadedGCode(
            filepath=str(p),
            name=p.name,
            commands=commands,
            segments=segments,
            draw_mm=draw_mm,
            travel_mm=travel_mm,
        )
        ctrl.log(
            f"[OK] Loaded {p.name}: {len(commands)} commands, "
            f"Draw {draw_mm/1000:.2f}m, Travel {travel_mm/1000:.2f}m"
        )
    except Exception as e:
        ctrl.log(f"[ERROR] Failed parsing {p.name}: {e}")


def _wsl_browse_worker():
    ui.dialog_busy = True
    try:
        ps = (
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
            text=True,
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
    if ui.dialog_busy:
        return
    if is_wsl() and shutil.which("powershell.exe"):
        threading.Thread(target=_wsl_browse_worker, daemon=True).start()
    elif has_linux_pfd_backend():
        ui.open_dialog = pfd.open_file(
            "Select G-Code", filters=["G-Code Files", "*.gcode *.nc *.gc"]
        )
    else:
        ui.picker.active = True


def render_fallback_picker():
    p = ui.picker
    if p.active:
        imgui.open_popup("Select G-Code File##picker")
        p.active = False

    opened, _ = imgui.begin_popup_modal(
        "Select G-Code File##picker", None, imgui.WindowFlags_.always_auto_resize
    )
    if not opened:
        return

    imgui.text_disabled(str(p.current_dir))
    if imgui.button(".. (Parent)"):
        p.current_dir = p.current_dir.parent
        p.selected_name = ""
    imgui.same_line()
    if imgui.button("Home"):
        p.current_dir = Path.home()
        p.selected_name = ""

    imgui.begin_child("fp_list", imgui.ImVec2(480, 260), imgui.ChildFlags_.borders)
    try:
        entries = sorted(
            p.current_dir.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())
        )
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if not entry.is_dir() and entry.suffix.lower() not in (".gcode", ".nc", ".gc"):
                continue
            lbl = f"[DIR] {entry.name}" if entry.is_dir() else entry.name
            clicked, _ = imgui.selectable(lbl, p.selected_name == entry.name)
            if clicked:
                p.selected_name = entry.name
                if entry.is_dir() and imgui.is_mouse_double_clicked(0):
                    p.current_dir = entry
                    p.selected_name = ""
                elif not entry.is_dir() and imgui.is_mouse_double_clicked(0):
                    parse_gcode_file(str(entry))
                    imgui.close_current_popup()
    except PermissionError:
        imgui.text_colored(imgui.ImVec4(0.95, 0.35, 0.35, 1.0), "Permission denied.")
    imgui.end_child()

    chosen = p.current_dir / p.selected_name if p.selected_name else None
    imgui.begin_disabled(not (chosen and chosen.is_file()))
    if imgui.button("Open", imgui.ImVec2(100, 28)):
        parse_gcode_file(str(chosen))
        imgui.close_current_popup()
    imgui.end_disabled()
    imgui.same_line()
    if imgui.button("Cancel", imgui.ImVec2(100, 28)):
        imgui.close_current_popup()
    imgui.end_popup()


# ---------------------------------------------------------------------------
# Actions & Theme
# ---------------------------------------------------------------------------
def apply_clean_style():
    s = imgui.get_style()
    s.window_padding = imgui.ImVec2(12, 10)
    s.frame_padding = imgui.ImVec2(8, 5)
    s.item_spacing = imgui.ImVec2(8, 7)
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
    ctrl.send_line(f"$J=G91 X{dx * ui.step_mm:.2f} Y{dy * ui.step_mm:.2f} F{ui.jog_feed}")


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
    ctrl.log(f"Running {s:.0f}mm square test (pen {'DOWN' if ui.pen_down_test else 'UP'})")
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
    ctrl.stream_total = len(ui.gcode.commands)
    ctrl.stream_sent = 0
    ctrl.streaming = True
    ctrl.log(f"Starting G-Code plot: {ui.gcode.name} ({ctrl.stream_total} lines)")
    ctrl.send_sequence(ui.gcode.commands, quiet=True)


# ---------------------------------------------------------------------------
# Main GUI
# ---------------------------------------------------------------------------
def gui():
    if ui.open_dialog and ui.open_dialog.ready():
        res = ui.open_dialog.result()
        if res:
            parse_gcode_file(res[0])
        ui.open_dialog = None
    render_fallback_picker()

    # --- 1. Connection Bar ---
    imgui.separator_text("USB Serial Connection (Direct to Laptop)")
    if not ui.ports and time.monotonic() - ui.last_port_scan > 1.0:
        refresh_ports()

    preview = ui.ports[ui.selected_port_idx] if ui.ports else "No serial ports found"
    imgui.set_next_item_width(210)
    if imgui.begin_combo("##port", preview):
        for i, p in enumerate(ui.ports):
            if imgui.selectable(p, i == ui.selected_port_idx)[0]:
                ui.selected_port_idx = i
        imgui.end_combo()

    imgui.same_line()
    if imgui.button("Refresh", imgui.ImVec2(80, 0)):
        refresh_ports()

    imgui.same_line()
    if not ctrl.connected:
        imgui.begin_disabled(not ui.ports)
        if imgui.button("Connect", imgui.ImVec2(90, 0)):
            ctrl.connect(ui.ports[ui.selected_port_idx], BAUD_RATE)
        imgui.end_disabled()
    else:
        if imgui.button("Disconnect", imgui.ImVec2(95, 0)):
            ctrl.disconnect()

    imgui.same_line()
    status_col = (
        imgui.ImVec4(0.25, 0.85, 0.48, 1.0)
        if ctrl.connected
        else imgui.ImVec4(0.92, 0.35, 0.35, 1.0)
    )
    imgui.text_colored(
        status_col,
        f"   [{ctrl.state}]   X: {ctrl.wpos[0]:6.2f} mm    Y: {ctrl.wpos[1]:6.2f} mm",
    )

    imgui.spacing()

    # --- 2. Two-Column Layout (Controls Left | 2D G-Code Bed & Plotter Right) ---
    if imgui.begin_table(
        "main_split",
        2,
        imgui.TableFlags_.borders_inner_v | imgui.TableFlags_.sizing_stretch_same,
    ):
        # LEFT COLUMN: Jog, Servo, Safety, Automated Tests
        imgui.table_next_column()
        imgui.separator_text("Manual Jog")

        col_w = imgui.get_content_region_avail().x
        step_w = (col_w - 24.0) / 4.0
        for idx, step in enumerate((1.0, 10.0, 50.0, 100.0)):
            if idx > 0:
                imgui.same_line()
            active = ui.step_mm == step
            if active:
                imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.16, 0.52, 0.70, 1.0))
            if imgui.button(f"{step:.0f} mm", imgui.ImVec2(step_w, 28)):
                ui.step_mm = step
            if active:
                imgui.pop_style_color()

        imgui.set_next_item_width(-110)
        _, ui.jog_feed = imgui.slider_int("Feed (mm/min)", ui.jog_feed, 500, 4500)

        imgui.spacing()
        pad_btn = imgui.ImVec2(76, 34)
        pad_total_w = pad_btn.x * 3 + 16.0
        pad_start_x = imgui.get_cursor_pos_x() + max(0.0, (col_w - pad_total_w) * 0.5)

        imgui.set_cursor_pos_x(pad_start_x + pad_btn.x + 8.0)
        if imgui.button("Y+", pad_btn):
            jog(0, 1)

        imgui.set_cursor_pos_x(pad_start_x)
        if imgui.button("X-", pad_btn):
            jog(-1, 0)
        imgui.same_line()
        if imgui.button("0, 0", pad_btn):
            ctrl.send_sequence(["G90", f"G0 X0 Y0 F{ui.jog_feed}"])
        imgui.same_line()
        if imgui.button("X+", pad_btn):
            jog(1, 0)

        imgui.set_cursor_pos_x(pad_start_x + pad_btn.x + 8.0)
        if imgui.button("Y-", pad_btn):
            jog(0, -1)

        imgui.spacing()
        imgui.separator_text("Pen Servo & Safety")
        half_w = (col_w - 8.0) * 0.5
        if imgui.button("Pen Up (M3 S120)", imgui.ImVec2(half_w, 30)):
            ctrl.send_line(PEN_UP_CMD)
        imgui.same_line()
        if imgui.button("Pen Down (M3 S40)", imgui.ImVec2(half_w, 30)):
            ctrl.send_line(PEN_DOWN_CMD)

        third_w = (col_w - 16.0) / 3.0
        if imgui.button("Home ($H)", imgui.ImVec2(third_w, 28)):
            ctrl.send_line("$H")
        imgui.same_line()
        if imgui.button("Unlock ($X)", imgui.ImVec2(third_w, 28)):
            ctrl.send_line("$X")
        imgui.same_line()
        if imgui.button("Set Origin", imgui.ImVec2(third_w, 28)):
            ctrl.send_line("G92 X0 Y0")

        if imgui.button("Pause (!)", imgui.ImVec2(third_w, 30)):
            ctrl.send_realtime(b"!", "Feed Hold (!)")
        imgui.same_line()
        if imgui.button("Resume (~)", imgui.ImVec2(third_w, 30)):
            ctrl.send_realtime(b"~", "Cycle Start (~)")
        imgui.same_line()
        imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.72, 0.14, 0.14, 1.0))
        imgui.push_style_color(imgui.Col_.button_hovered, imgui.ImVec4(0.88, 0.20, 0.20, 1.0))
        if imgui.button("ABORT", imgui.ImVec2(third_w, 30)):
            ctrl.emergency_abort()
        imgui.pop_style_color(2)

        imgui.spacing()
        imgui.separator_text("Quick Calibration Tests")
        imgui.set_next_item_width(-125)
        _, ui.square_size = imgui.slider_float("Test Size (mm)", ui.square_size, 10.0, 200.0, "%.0f mm")
        _, ui.pen_down_test = imgui.checkbox("Lower pen during square test", ui.pen_down_test)

        if imgui.button("Run Square Test", imgui.ImVec2(half_w, 30)):
            run_square_test()
        imgui.same_line()
        if imgui.button("CoreXY Diagonal Test", imgui.ImVec2(half_w, 30)):
            run_diagonal_test()

        # RIGHT COLUMN: Draw Image from G-Code + 2D Bed Preview
        imgui.table_next_column()
        imgui.separator_text("Draw Image from G-Code")

        r_avail_w = imgui.get_content_region_avail().x
        if imgui.button("Load .gcode", imgui.ImVec2(110, 28)):
            trigger_load_gcode()
        imgui.same_line()
        imgui.begin_disabled(not ui.gcode.commands or ctrl.streaming or not ctrl.connected)
        imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.14, 0.48, 0.28, 1.0))
        if imgui.button("Plot G-Code", imgui.ImVec2(110, 28)):
            start_gcode_plot()
        imgui.pop_style_color()
        imgui.end_disabled()
        imgui.same_line()
        imgui.begin_disabled(not ctrl.streaming)
        if imgui.button("Stop Plot", imgui.ImVec2(90, 28)):
            ctrl.emergency_abort()
        imgui.end_disabled()

        if ui.gcode.name:
            imgui.text_colored(
                imgui.ImVec4(0.30, 0.84, 0.96, 1.0),
                f"File: {ui.gcode.name}  ({ui.gcode.draw_mm/1000:.2f}m draw | {len(ui.gcode.commands)} lines)",
            )
        else:
            imgui.text_disabled("No .gcode loaded. Load a file to preview and plot.")

        if ctrl.stream_total > 0:
            frac = min(1.0, ctrl.stream_sent / max(1, ctrl.stream_total))
            imgui.progress_bar(frac, imgui.ImVec2(-1, 16), f"{ctrl.stream_sent} / {ctrl.stream_total} lines")

        _, ui.show_travels = imgui.checkbox("Show pen-up travel lines", ui.show_travels)

        # 2D Bed Canvas (fits aspect 420:297 cleanly inside right column)
        bed_w = max(200.0, r_avail_w)
        bed_h = min(230.0, bed_w * (BED_HEIGHT / BED_WIDTH))
        bed_w = bed_h * (BED_WIDTH / BED_HEIGHT)
        scale = bed_w / BED_WIDTH

        origin = imgui.get_cursor_screen_pos()
        imgui.invisible_button("bed_preview", imgui.ImVec2(bed_w, bed_h))
        dl = imgui.get_window_draw_list()

        dl.add_rect_filled(
            origin,
            imgui.ImVec2(origin.x + bed_w, origin.y + bed_h),
            imgui.get_color_u32(imgui.ImVec4(0.05, 0.06, 0.07, 1.0)),
        )
        dl.add_rect(
            origin,
            imgui.ImVec2(origin.x + bed_w, origin.y + bed_h),
            imgui.get_color_u32(imgui.ImVec4(0.24, 0.28, 0.35, 1.0)),
        )

        # 50mm grid
        grid_col = imgui.get_color_u32(imgui.ImVec4(0.13, 0.15, 0.19, 1.0))
        for gx in range(50, int(BED_WIDTH), 50):
            sx = origin.x + gx * scale
            dl.add_line(imgui.ImVec2(sx, origin.y), imgui.ImVec2(sx, origin.y + bed_h), grid_col, 1.0)
        for gy in range(50, int(BED_HEIGHT), 50):
            sy = origin.y + bed_h - gy * scale
            dl.add_line(imgui.ImVec2(origin.x, sy), imgui.ImVec2(origin.x + bed_w, sy), grid_col, 1.0)

        # X (Red) and Y (Green) axes
        dl.add_line(
            imgui.ImVec2(origin.x, origin.y + bed_h),
            imgui.ImVec2(origin.x + bed_w, origin.y + bed_h),
            imgui.get_color_u32(imgui.ImVec4(0.85, 0.25, 0.25, 0.9)),
            2.0,
        )
        dl.add_line(
            imgui.ImVec2(origin.x, origin.y),
            imgui.ImVec2(origin.x, origin.y + bed_h),
            imgui.get_color_u32(imgui.ImVec4(0.25, 0.85, 0.45, 0.9)),
            2.0,
        )

        # Toolpaths
        draw_col = imgui.get_color_u32(imgui.ImVec4(0.30, 0.84, 0.96, 1.0))
        trav_col = imgui.get_color_u32(imgui.ImVec4(0.96, 0.62, 0.04, 0.25))
        for (x1, y1), (x2, y2), is_draw in ui.gcode.segments:
            if not is_draw and not ui.show_travels:
                continue
            p1 = imgui.ImVec2(origin.x + x1 * scale, origin.y + bed_h - y1 * scale)
            p2 = imgui.ImVec2(origin.x + x2 * scale, origin.y + bed_h - y2 * scale)
            dl.add_line(p1, p2, draw_col if is_draw else trav_col, 1.3 if is_draw else 0.8)

        # Live pen crosshair
        px = origin.x + max(0.0, min(BED_WIDTH, ctrl.wpos[0])) * scale
        py = origin.y + bed_h - max(0.0, min(BED_HEIGHT, ctrl.wpos[1])) * scale
        ret_col = imgui.get_color_u32(imgui.ImVec4(0.25, 0.90, 0.48, 1.0))
        dl.add_line(imgui.ImVec2(px - 7, py), imgui.ImVec2(px + 7, py), ret_col, 1.5)
        dl.add_line(imgui.ImVec2(px, py - 7), imgui.ImVec2(px, py + 7), ret_col, 1.5)
        dl.add_circle(imgui.ImVec2(px, py), 5.0, ret_col, 16, 1.5)

        imgui.end_table()

    imgui.spacing()

    # --- 3. Raw G-Code Console ---
    imgui.separator_text("Serial Console")
    avail_w = imgui.get_content_region_avail().x
    btns_w = 70.0 + 70.0 + 115.0 + 24.0
    imgui.set_next_item_width(max(140.0, avail_w - btns_w))
    enter_pressed, ui.raw_cmd = imgui.input_text(
        "##raw", ui.raw_cmd, imgui.InputTextFlags_.enter_returns_true
    )
    imgui.same_line()
    if imgui.button("Send", imgui.ImVec2(70, 0)) or enter_pressed:
        ctrl.send_line(ui.raw_cmd)
        ui.raw_cmd = ""
    imgui.same_line()
    if imgui.button("Copy", imgui.ImVec2(70, 0)):
        with ctrl.log_lock:
            imgui.set_clipboard_text("\n".join(ctrl.logs))
        ui.copy_feedback_until = time.monotonic() + 1.5
    imgui.same_line()
    if imgui.button("Clear Console", imgui.ImVec2(115, 0)):
        ctrl.clear_logs()

    if time.monotonic() < ui.copy_feedback_until:
        imgui.same_line()
        imgui.text_colored(imgui.ImVec4(0.35, 0.85, 0.48, 1.0), "Copied!")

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
            imgui.text_colored(col, line)
    if imgui.get_scroll_y() >= imgui.get_scroll_max_y():
        imgui.set_scroll_here_y(1.0)
    imgui.end_child()


def main():
    refresh_ports()
    runner_params = immapp.RunnerParams()
    runner_params.app_window_params.window_title = "ExtruH Direct USB Motion Tester"
    runner_params.app_window_params.window_geometry.size = (960, 700)
    runner_params.fps_idling.fps_idle = 15.0
    runner_params.callbacks.post_init = apply_clean_style
    runner_params.callbacks.show_gui = gui
    immapp.run(runner_params)
    ctrl.disconnect()


if __name__ == "__main__":
    main()