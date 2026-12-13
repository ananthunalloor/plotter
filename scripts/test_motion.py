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
Run with: uv run test_motion.py
"""

import collections
import threading
import time
from dataclasses import dataclass, field

import serial
import serial.tools.list_ports
from imgui_bundle import imgui, immapp

BAUD_RATE = 115200
PEN_UP_CMD = "M3 S120"
PEN_DOWN_CMD = "M3 S40"
BOOT_WAIT_S = 2.5          # Max wait for the Nano to restart after the port opens
ACK_IDLE_TIMEOUT_S = 30.0  # Machine is idle but sends no "ok": the reply is lost
REALTIME_CMDS = ("?", "!", "~")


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
        self.logs = collections.deque(maxlen=200)

        # G-code lines wait here. The app sends one line, then waits for "ok".
        self.tx_queue: collections.deque[str] = collections.deque()
        self.tx_ready = threading.Condition()  # guards tx_queue and generation
        self.generation = 0                    # changes when the queue is cleared
        self.ack = threading.Event()
        self.ack_error = ""
        self.last_reset = 0.0

        threading.Thread(target=self._poll_loop, daemon=True).start()
        threading.Thread(target=self._tx_loop, daemon=True).start()

    def log(self, msg: str):
        with self.log_lock:
            self.logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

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
        self.log(f"Connected to {port} @ {baud} baud")
        threading.Thread(target=self._read_loop, args=(ser,), daemon=True).start()

    def _wait_for_boot(self, ser: serial.Serial):
        """Return when the start banner arrives. A Pico sends none: then time out."""
        deadline = time.monotonic() + BOOT_WAIT_S
        seen = b""
        while time.monotonic() < deadline and b"Grbl" not in seen:
            seen = (seen + ser.read(ser.in_waiting or 1))[-128:]
        time.sleep(0.1)  # Let the rest of the banner arrive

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
                if self.ser is ser:  # Not an intentional disconnect
                    self.log(f"[ERROR] Serial lost: {e}")
                    self.disconnect()
                return
            while b"\n" in buf:  # Handle complete lines only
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

        # Read WCO first: it follows MPos in the report but applies to it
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

    def send_line(self, cmd: str):
        """Put a command in the queue. Realtime commands go out at once."""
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
            self.tx_queue.append(clean)
            self.tx_ready.notify()

    def send_sequence(self, cmds: list[str]):
        if not self.connected:
            self.log("[WARN] Not connected.")
            return
        for c in cmds:
            self.send_line(c)

    def flush_queue(self):
        with self.tx_ready:
            self.generation += 1
            self.tx_queue.clear()
        self.ack.set()  # Stop waiting for the current line

    def _tx_loop(self):
        while True:
            with self.tx_ready:
                while not self.tx_queue:
                    self.tx_ready.wait()
                cmd = self.tx_queue.popleft()
                gen = self.generation
            try:
                with self.write_lock:
                    if gen != self.generation or not self.ser:
                        continue  # Cleared by ABORT or disconnect
                    self.ack.clear()
                    self.ack_error = ""
                    self.ser.write((cmd + "\n").encode("ascii"))
                self.log(f"TX: {cmd}")
            except Exception as e:
                self.log(f"[ERROR] TX failed: {e}")
                self.flush_queue()
                continue
            self._wait_for_ok(cmd, gen)

    def _wait_for_ok(self, cmd: str, gen: int):
        idle_since = None
        while not self.ack.wait(0.1):
            if gen != self.generation:
                return
            if self.state != "Idle":  # A long move or a pause is normal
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
            with self.write_lock:  # No queued line can slip in before Ctrl-X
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
        self.log("EMERGENCY ABORT executed (Ctrl-X + Pen Up)")


@dataclass
class UIState:
    ports: list[str] = field(default_factory=list)
    selected_port_idx: int = 0
    step_mm: float = 10.0
    jog_feed: int = 2500
    square_size: float = 50.0
    pen_down_test: bool = False
    raw_cmd: str = ""
    copy_feedback_until: float = 0.0
    last_port_scan: float = 0.0


ctrl = DirectSerialController()
ui = UIState()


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
    """Tests single-motor isolation on CoreXY/H-Bot (X+Y moves Motor A, X-Y moves Motor B)."""
    s = ui.square_size
    f = ui.jog_feed
    cmds = [
        "G21",
        "G90",
        PEN_UP_CMD,
        "G4 P0.20",
        f"G0 X0 Y0 F{f}",
        f"G1 X{s:.2f} Y{s:.2f} F{f}",   # Motor A only
        f"G1 X0 Y0 F{f}",
        f"G1 X{s:.2f} Y0 F{f}",
        f"G1 X0 Y{s:.2f} F{f}",         # Motor B only
        f"G1 X0 Y0 F{f}",
    ]
    ctrl.log(f"Running {s:.0f}mm CoreXY diagonal test (Motor A / Motor B check)")
    ctrl.send_sequence(cmds)


def gui():
    # --- 1. Connection Bar ---
    imgui.separator_text("USB Serial Connection (Direct to Laptop)")
    if not ui.ports and time.monotonic() - ui.last_port_scan > 1.0:
        refresh_ports()

    preview = ui.ports[ui.selected_port_idx] if ui.ports else "No serial ports found"
    imgui.set_next_item_width(220)
    if imgui.begin_combo("##port", preview):
        for i, p in enumerate(ui.ports):
            if imgui.selectable(p, i == ui.selected_port_idx)[0]:
                ui.selected_port_idx = i
        imgui.end_combo()

    imgui.same_line()
    if imgui.button("Refresh"):
        refresh_ports()

    imgui.same_line()
    if not ctrl.connected:
        imgui.begin_disabled(not ui.ports)
        if imgui.button("Connect"):
            ctrl.connect(ui.ports[ui.selected_port_idx], BAUD_RATE)
        imgui.end_disabled()
    else:
        if imgui.button("Disconnect"):
            ctrl.disconnect()

    imgui.same_line()
    status_col = (
        imgui.ImVec4(0.30, 0.85, 0.45, 1.0)
        if ctrl.connected
        else imgui.ImVec4(0.90, 0.35, 0.35, 1.0)
    )
    imgui.text_colored(
        status_col,
        f"  [{ctrl.state}]  X: {ctrl.wpos[0]:6.2f} mm   Y: {ctrl.wpos[1]:6.2f} mm",
    )

    imgui.spacing()

    # --- 2. Two-Column Control Layout ---
    if imgui.begin_table("main_grid", 2, imgui.TableFlags_.borders_inner_v):
        # Left Column: Jog Pad & Pen
        imgui.table_next_column()
        imgui.separator_text("Manual Jog")

        for step in (1.0, 10.0, 50.0, 100.0):
            active = ui.step_mm == step
            if active:
                imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.18, 0.55, 0.72, 1.0))
            if imgui.button(f"{step:.0f}mm"):
                ui.step_mm = step
            if active:
                imgui.pop_style_color()
            imgui.same_line()
        imgui.new_line()

        _, ui.jog_feed = imgui.slider_int("Feed (mm/min)", ui.jog_feed, 500, 4500)

        imgui.spacing()
        btn_sz = imgui.ImVec2(72, 36)
        imgui.dummy(btn_sz)
        imgui.same_line()
        if imgui.button("Y+", btn_sz):
            jog(0, 1)

        if imgui.button("X-", btn_sz):
            jog(-1, 0)
        imgui.same_line()
        if imgui.button("0, 0", btn_sz):
            ctrl.send_sequence(["G90", f"G0 X0 Y0 F{ui.jog_feed}"])
        imgui.same_line()
        if imgui.button("X+", btn_sz):
            jog(1, 0)

        imgui.dummy(btn_sz)
        imgui.same_line()
        if imgui.button("Y-", btn_sz):
            jog(0, -1)

        imgui.spacing()
        imgui.separator_text("Pen Servo")
        if imgui.button("Pen Up (M3 S120)", imgui.ImVec2(140, 30)):
            ctrl.send_line(PEN_UP_CMD)
        imgui.same_line()
        if imgui.button("Pen Down (M3 S40)", imgui.ImVec2(140, 30)):
            ctrl.send_line(PEN_DOWN_CMD)

        # Right Column: Machine State & Automated Motion Tests
        imgui.table_next_column()
        imgui.separator_text("Machine & Safety")
        if imgui.button("Home ($H)"):
            ctrl.send_line("$H")
        imgui.same_line()
        if imgui.button("Unlock ($X)"):
            ctrl.send_line("$X")
        imgui.same_line()
        if imgui.button("Set Origin (0,0)"):
            ctrl.send_line("G92 X0 Y0")

        if imgui.button("Pause (!)"):
            ctrl.send_realtime(b"!", "Feed Hold (!)")
        imgui.same_line()
        if imgui.button("Resume (~)"):
            ctrl.send_realtime(b"~", "Cycle Start (~)")
        imgui.same_line()
        imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.75, 0.15, 0.15, 1.0))
        if imgui.button("ABORT (Ctrl-X)"):
            ctrl.emergency_abort()
        imgui.pop_style_color()

        imgui.spacing()
        imgui.separator_text("Automated Motion Tests")
        _, ui.square_size = imgui.slider_float("Test Size (mm)", ui.square_size, 10.0, 200.0, "%.0f mm")
        _, ui.pen_down_test = imgui.checkbox("Lower pen during square test", ui.pen_down_test)

        if imgui.button("Run Square Test", imgui.ImVec2(-1, 30)):
            run_square_test()
        if imgui.button("Run CoreXY Diagonal Test (Motor A/B)", imgui.ImVec2(-1, 30)):
            run_diagonal_test()

        imgui.end_table()

    imgui.spacing()

    # --- 3. Raw G-Code Console ---
    imgui.separator_text("Serial Console")
    imgui.set_next_item_width(-160)
    enter_pressed, ui.raw_cmd = imgui.input_text(
        "##raw", ui.raw_cmd, imgui.InputTextFlags_.enter_returns_true
    )
    imgui.same_line()
    if imgui.button("Send") or enter_pressed:
        ctrl.send_line(ui.raw_cmd)
        ui.raw_cmd = ""
    imgui.same_line()
    if imgui.button("Copy"):
        with ctrl.log_lock:
            imgui.set_clipboard_text("\n".join(ctrl.logs))
        ui.copy_feedback_until = time.monotonic() + 1.5
    imgui.same_line()
    if imgui.button("Clear"):
        with ctrl.log_lock:
            ctrl.logs.clear()

    if time.monotonic() < ui.copy_feedback_until:
        imgui.same_line()
        imgui.text_colored(imgui.ImVec4(0.35, 0.85, 0.48, 1.0), "Copied!")

    imgui.begin_child("log_scroll", imgui.ImVec2(0, 0), imgui.ChildFlags_.borders)
    with ctrl.log_lock:
        for line in ctrl.logs:
            imgui.text_wrapped(line)
    if imgui.get_scroll_y() >= imgui.get_scroll_max_y():
        imgui.set_scroll_here_y(1.0)
    imgui.end_child()


def main():
    refresh_ports()
    immapp.run(
        gui_function=gui,
        window_title="ExtruH Direct USB Motion Tester",
        window_size=(760, 620),
        fps_idle=15.0,
    )
    ctrl.disconnect()


if __name__ == "__main__":
    main()