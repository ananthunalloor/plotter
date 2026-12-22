"""The serial link to the machine. One line is sent, then the app waits for "ok"."""

import collections
import re
import threading
import time

import serial
import serial.tools.list_ports

from .constants import (
    ACK_IDLE_TIMEOUT_S,
    BAUD_RATE,
    BOOT_WAIT_S,
    DWELL_RE,
    ETA_MIN_LINES,
    PEN_CHANGE_FEED,
    PEN_CHANGE_POS,
    PEN_UP_CMD,
    PEN_Z_DOWN,
    REALTIME_CMDS,
    SETTING_RE,
)
from .alarms import describe_alarm
from .gcode import is_pen_change
from .pen import to_machine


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
        self.job_started = 0.0
        self.paused_seconds = 0.0  # Time that the job waited (Pause, pen change)
        self.pen_change_wait = False  # True: swap the pen, then click Resume

        # Settings of the board ($100=...). Filled by read_settings().
        self.settings: dict[int, float] = {}
        self.collecting_settings = False

        # Pen lift. A stepper (Z axis) gets Z moves in place of M3 S... and M5.
        self.pen_stepper = False
        self.pen_z_down = PEN_Z_DOWN  # Z of "pen down" (mm, below 0)

        # Plain text of the last alarm. Empty if there is none.
        self.alarm = ""
        self.alarm_time = 0.0
        # The code of the last alarm and a count of the alarms. The StallGuard helper
        # uses these: the text above goes away when the alarm is cleared.
        self.alarm_code: int | None = None
        self.alarm_count = 0
        # Lines of the queue that the board has acknowledged (ok). A helper waits for it.
        self.lines_done = 0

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
                pen_up = to_machine(PEN_UP_CMD, self.pen_stepper, self.pen_z_down)
                ser.write(f"$X\n{pen_up}\n".encode("ascii"))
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
            self._end_settings()
            self.ack.set()
        elif self.collecting_settings and (found := SETTING_RE.match(line)):
            self.settings[int(found.group(1))] = float(found.group(2))
        else:
            self.log(f"RX: {line}")
            if line.startswith("error:"):
                self.collecting_settings = False
                self.ack_error = line
                self.ack.set()
            elif line.startswith("ALARM"):
                self.flush_queue()
                self._on_alarm(line)
            elif line.startswith("Grbl") and time.monotonic() - self.last_reset > 2.0:
                self.log("[WARN] The board restarted. Position and origin are lost.")
                self.flush_queue()

    def read_settings(self):
        """Ask the board for its settings ($$). The console does not show the lines."""
        if not self.connected:
            return
        # The queue may hold other lines first. Collecting starts when "$$" is sent.
        self.send_line("$$", quiet=True)

    def _end_settings(self):
        if not self.collecting_settings:
            return
        self.collecting_settings = False
        if self.settings:
            self.log(f"[OK] Read {len(self.settings)} settings from the board.")
        else:
            self.log("[INFO] The board sent no settings. An Arduino Nano has none.")

    def _on_alarm(self, line: str):
        found = re.match(r"ALARM:\s*(\d+)", line)
        self.alarm = describe_alarm(int(found.group(1))) if found else line
        self.alarm_code = int(found.group(1)) if found else None
        self.alarm_count += 1
        self.alarm_time = time.monotonic()
        self.log(f"[WARN] {self.alarm}")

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
        # A status that was sent just before the alarm can arrive after it. Wait 1 s.
        if (
            not self.state.startswith("Alarm")
            and time.monotonic() - self.alarm_time > 1.0
        ):
            self.alarm = ""

    def _poll_loop(self):
        while True:
            if self.connected and self.ser:
                try:
                    with self.write_lock:
                        self.ser.write(b"?")
                except Exception:
                    pass
            if self.streaming and self.state.startswith("Hold"):
                self.paused_seconds += 0.25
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

    def begin_job(self, total: int):
        """Call it before the lines of a plot are queued."""
        self.stream_total = total
        self.stream_sent = 0
        self.job_started = time.monotonic()
        self.paused_seconds = 0.0
        self.streaming = True

    def eta_seconds(self) -> int | None:
        """The time left for the plot, from the speed so far. None if it is too early."""
        if (
            not self.streaming
            or self.stream_sent < ETA_MIN_LINES
            or not self.stream_total
        ):
            return None
        active = time.monotonic() - self.job_started - self.paused_seconds
        if active <= 0:
            return None
        return int(active / self.stream_sent * (self.stream_total - self.stream_sent))

    def resume(self):
        """The Resume button. It ends a pen change wait. Else it is Cycle Start (~)."""
        if self.pen_change_wait:
            self.pen_change_wait = False
            self.log("RT: Resume after the pen change")
        else:
            self.send_realtime(b"~", "Cycle Start (~)")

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
        self.pen_change_wait = False
        self.ack.set()

    def _tx_loop(self):
        while True:
            with self.tx_ready:
                while not self.tx_queue:
                    self.tx_ready.wait()
                cmd, quiet, tag = self.tx_queue.popleft()
                gen = self.generation
            where = f"G-code line {tag[2]}: " if tag and tag[0] == "plot" else ""
            if tag and tag[0] == "plot" and is_pen_change(cmd):
                # M0 does not go to the machine: it would hold the machine a second
                # time, and the user would have to click Resume twice.
                self._pen_change_pause(gen)
            elif not self._send_and_wait(cmd, gen, quiet, where):
                continue
            self.lines_done += 1
            if not tag or gen != self.generation:
                continue  # Manual command, or the queue was cleared
            if tag[0] == "plot":
                self.stream_sent = tag[1]
            else:
                self.streaming = False
                self.log("[OK] G-Code plot finished!")

    def _send_and_wait(self, cmd: str, gen: int, quiet: bool, where: str = "") -> bool:
        """Send one line and wait for "ok". False if the line was not sent."""
        cmd = to_machine(cmd, self.pen_stepper, self.pen_z_down)
        try:
            with self.write_lock:
                if gen != self.generation or not self.ser:
                    return False
                self.ack.clear()
                self.ack_error = ""
                if cmd == "$$" and quiet:  # From read_settings()
                    self.settings = {}
                    self.collecting_settings = True
                self.ser.write((cmd + "\n").encode("ascii"))
            if not quiet:
                self.log(f"TX: {cmd}")
        except Exception as e:
            self.log(f"[ERROR] TX failed: {e}")
            self.flush_queue()
            return False
        self._wait_for_ok(cmd, gen, where)
        return True

    def _wait_until_idle(self, gen: int, timeout: float = 300.0):
        """Wait until the machine has done every line and reports Idle (or Alarm)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end and self.connected and gen == self.generation:
            time.sleep(0.4)  # The status comes 4 times each second. Wait for a new one.
            if self.state.startswith(("Idle", "Alarm")):
                return

    def _pen_change_pause(self, gen: int):
        """Park the pen. Wait until the machine stops. Then wait for Resume."""
        px, py = PEN_CHANGE_POS
        self.log(f"[WARN] PEN CHANGE (M0): the pen goes to X{px:.0f} Y{py:.0f}.")
        for cmd in (
            "G21",
            "G90",
            PEN_UP_CMD,
            "G4 P0.20",
            f"G0 X{px:.2f} Y{py:.2f} F{PEN_CHANGE_FEED}",
        ):
            if gen != self.generation or not self._send_and_wait(cmd, gen, True):
                return
        self._wait_until_idle(gen)
        if gen != self.generation or not self.connected:
            return
        self.pen_change_wait = True
        self.log("[WARN] PEN CHANGE PAUSE (M0): swap the pen, then click Resume.")
        while self.pen_change_wait and gen == self.generation and self.connected:
            time.sleep(0.1)
            self.paused_seconds += 0.1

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
