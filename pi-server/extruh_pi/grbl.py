"""The serial link to grblHAL: connect, read the status, stream a file."""

import collections
import os
import threading
import time
from pathlib import Path

import serial
import serial.tools.list_ports

from .config import BAUD_RATE, PICO_VID, PEN_UP_CMD, RX_BUFFER_SIZE, UART_FALLBACK
from .gcode import analyze_gcode, clean_line
from .macros import pen_change_commands, pen_clean_commands, trace_commands


class GrblController:
    def __init__(self):
        self.ser = None
        self.port_name = None
        self.connected = False
        self.write_lock = threading.Lock()
        self.buf_cond = threading.Condition()

        self.state = "Disconnected"
        self.mpos = [0.0, 0.0, 0.0]
        self.wpos = [0.0, 0.0, 0.0]
        self.wco = [0.0, 0.0, 0.0]

        self.streaming = False
        self.paused = False
        self.abort_flag = False
        self.current_file = None
        self.total_lines = 0
        self.sent_lines = 0

        self.in_flight_lengths = collections.deque()
        self.in_flight_bytes = 0
        self.logs = collections.deque(maxlen=150)

    def start(self):
        """Start the threads that connect to the Pico and ask for the status."""
        threading.Thread(target=self._connection_loop, daemon=True).start()
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def log(self, msg: str):
        self.logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    # --- Connection ---------------------------------------------------------

    def _find_port(self):
        for p in serial.tools.list_ports.comports():
            if p.vid == PICO_VID:
                return p.device
        for p in serial.tools.list_ports.comports():
            if "ttyACM" in p.device or "ttyUSB" in p.device:
                return p.device
        if os.path.exists(UART_FALLBACK):
            return UART_FALLBACK
        return None

    def _connection_loop(self):
        while True:
            if not self.connected:
                port = self._find_port()
                if port:
                    try:
                        ser = serial.Serial(port, BAUD_RATE, timeout=0.1)
                        time.sleep(1.0)
                        ser.reset_input_buffer()
                        with self.buf_cond:
                            self.ser = ser
                            self.port_name = port
                            self.connected = True
                            self.state = "Idle"
                            self.in_flight_lengths.clear()
                            self.in_flight_bytes = 0
                            self.buf_cond.notify_all()
                        self.log(f"Connected to {port}")
                        self._read_loop()
                    except Exception as e:
                        self.log(f"Connect failed ({port}): {e}")
                        self._disconnect()
            time.sleep(2.0)

    def _disconnect(self):
        with self.buf_cond:
            if self.ser:
                try:
                    self.ser.close()
                except Exception:
                    pass
            self.ser = None
            self.connected = False
            self.state = "Disconnected"
            self.streaming = False
            self.in_flight_lengths.clear()
            self.in_flight_bytes = 0
            self.buf_cond.notify_all()

    # --- Read ---------------------------------------------------------------

    def _read_loop(self):
        while self.connected:
            try:
                raw = self.ser.readline()
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="ignore").strip()
                if not line:
                    continue
                if line.startswith("<") and line.endswith(">"):
                    self._parse_status(line)
                elif line == "ok" or line.startswith("error:"):
                    with self.buf_cond:
                        if self.in_flight_lengths:
                            self.in_flight_bytes -= self.in_flight_lengths.popleft()
                        self.buf_cond.notify_all()
                    if line.startswith("error:"):
                        self.log(f"GRBL {line}")
                else:
                    self.log(f"RX: {line}")
            except Exception as e:
                self.log(f"Serial lost: {e}")
                self._disconnect()
                break

    def _parse_status(self, line: str):
        parts = line[1:-1].split("|")
        self.state = parts[0]
        for p in parts[1:]:
            if p.startswith("MPos:"):
                vals = [float(x) for x in p[5:].split(",")[:3]]
                self.mpos = vals
                self.wpos = [round(vals[i] - self.wco[i], 3) for i in range(3)]
            elif p.startswith("WPos:"):
                self.wpos = [float(x) for x in p[5:].split(",")[:3]]
            elif p.startswith("WCO:"):
                self.wco = [float(x) for x in p[4:].split(",")[:3]]

    def _poll_loop(self):
        while True:
            if self.connected and self.ser:
                try:
                    with self.write_lock:
                        self.ser.write(b"?")
                except Exception:
                    pass
            time.sleep(0.25)

    # --- Write --------------------------------------------------------------

    def send_realtime(self, byte_cmd: bytes):
        if self.connected and self.ser:
            try:
                with self.write_lock:
                    self.ser.write(byte_cmd)
            except Exception as e:
                self.log(f"RT send error: {e}")

    def send_immediate(self, gcode: str) -> bool:
        if not self.connected or not self.ser:
            return False
        try:
            with self.write_lock:
                self.ser.write((gcode.strip() + "\n").encode("ascii"))
            self.log(f"TX: {gcode.strip()}")
            return True
        except Exception as e:
            self.log(f"TX error: {e}")
            return False

    def _send_all(self, cmds: list[str]):
        for c in cmds:
            self.send_immediate(c)

    def emergency_abort(self):
        self.abort_flag = True
        self.paused = False
        self.send_realtime(b"\x18")  # Ctrl-X Soft Reset
        time.sleep(0.35)
        with self.buf_cond:
            self.in_flight_lengths.clear()
            self.in_flight_bytes = 0
            self.buf_cond.notify_all()
        self.send_immediate("$X")
        self.send_immediate(PEN_UP_CMD)  # Active PWM pen lift
        self.log("EMERGENCY ABORT executed (Ctrl-X + Pen Up)")

    # --- Pen and bounds actions ---------------------------------------------

    def trace_bounds(self, filepath: Path) -> bool:
        if self.streaming or not self.connected:
            return False
        bounds, _ = analyze_gcode(filepath)
        if not bounds:
            self.log(f"[WARN] No drawing bounds found in {filepath.name}")
            return False
        self.log(
            f"Tracing bounds for {filepath.name}: "
            f"X[{bounds['min_x']}..{bounds['max_x']}] Y[{bounds['min_y']}..{bounds['max_y']}]"
        )
        self._send_all(trace_commands(bounds))
        return True

    def pen_change(self, x: float | None = None, y: float | None = None) -> bool:
        """Lock steppers, lift pen, and park at accessible pen-swap position."""
        if not self.connected:
            return False
        px, py, cmds = pen_change_commands(x, y)
        self.log(f"Pen Change: parking at X{px:.1f} Y{py:.1f} (steppers locked)")
        self._send_all(cmds)
        return True

    def pen_clean(self, x: float | None = None, y: float | None = None, size: float = 12.0) -> bool:
        """Move to clean/prime zone and draw a small zigzag to get ink flowing."""
        if self.streaming or not self.connected:
            return False
        cx, cy, w, cmds = pen_clean_commands(x, y, size)
        self.log(f"Pen Clean: priming at X{cx:.1f} Y{cy:.1f} ({w:.0f}mm zigzag)")
        self._send_all(cmds)
        return True

    # --- Stream a file ------------------------------------------------------

    def start_stream(self, filepath: Path) -> bool:
        if self.streaming or not self.connected:
            return False
        self.current_file = filepath.name
        self.abort_flag = False
        self.paused = False
        self.streaming = True
        threading.Thread(target=self._stream_worker, args=(filepath,), daemon=True).start()
        return True

    def _stream_worker(self, filepath: Path):
        self.log(f"Streaming started: {filepath.name}")
        try:
            with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                lines = [clean for raw in f if (clean := clean_line(raw))]

            self.total_lines = len(lines)
            self.sent_lines = 0
            with self.buf_cond:
                self.in_flight_lengths.clear()
                self.in_flight_bytes = 0

            for line in lines:
                if self.abort_flag or not self.connected:
                    break
                if line.upper().startswith("M0") and (len(line) == 2 or not line[2].isdigit()):
                    self.paused = True
                    self.log("PEN CHANGE PAUSE (M0): Swap pen and click Resume (~)")
                    self.pen_change()
                while self.paused and not self.abort_flag:
                    time.sleep(0.1)

                payload = (line + "\n").encode("ascii")
                plen = len(payload)

                with self.buf_cond:
                    while (
                        self.in_flight_bytes + plen > RX_BUFFER_SIZE
                        and not self.abort_flag
                        and self.connected
                    ):
                        self.buf_cond.wait(timeout=0.1)
                    if self.abort_flag or not self.connected:
                        break
                    with self.write_lock:
                        self.ser.write(payload)
                    self.in_flight_lengths.append(plen)
                    self.in_flight_bytes += plen

                self.sent_lines += 1

            self.log("Streaming finished." if not self.abort_flag else "Streaming aborted.")
        except Exception as e:
            self.log(f"Stream error: {e}")
        finally:
            self.streaming = False
