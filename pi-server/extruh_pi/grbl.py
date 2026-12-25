"""The serial link to grblHAL: connect, read the status, stream a file."""

import collections
import threading
import time
from pathlib import Path

import serial
import serial.tools.list_ports

from .alarms import describe_alarm
from .config import (
    BAUD_RATE,
    CONNECT_DELAY,
    CONNECT_TIMEOUT,
    IDLE_RELEASE_S,
    PARTIAL_LINE_TIMEOUT,
    PEN_LIFT,
    PEN_UP_CMD,
    PORT_OVERRIDE,
    RELEASE_TIMEOUT,
    RX_BUFFER_SIZE,
    UART_FALLBACK,
    WAKE_TIMEOUT,
)
from .gcode import analyze_gcode, clean_line, scale_feeds
from .macros import pen_change_commands, pen_clean_commands, trace_commands
from .pen import to_machine
from .ports import choose_port, explain_serial_error, no_board_hint


class GrblController:
    def __init__(self, echo: bool = False):
        """echo: also print each log line to the console (the terminal or the journal)."""
        self.echo = echo
        self.ser = None
        self.port_name = None
        self.board = (
            ""  # The name that the board prints when it starts, e.g. "Grbl 1.1h"
        )
        self.connected = False
        self._connect_error = (
            ""  # The last connect message, so the log does not repeat it
        )
        self._port_note = (
            ""  # The last note about the port, so the log does not repeat it
        )
        self._partial = b""  # The first part of a line that came in two parts
        self._partial_since = 0.0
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
        self.draw_speed = 100  # Percent of the speed in the file, for the job that runs
        self.max_feed = 0  # Highest feed of a drawing move in mm/min. 0 = no limit
        self.job_started = 0.0  # time.monotonic() at the start of the job
        self.paused_seconds = 0.0  # time that the job waited (pause, pen change)
        self.last_alarm = ""  # plain text of the last ALARM:n
        self.last_alarm_time = 0.0

        # Motor release. After a release the carriage can move, so the position is lost.
        self.idle_release_s = IDLE_RELEASE_S  # Release after this idle time. 0 = never
        self.position_lost = (
            False  # True: Home ($H) or Set Origin must come before a job
        )
        self.keep_locked = False  # True after a pen change: the motors stay locked
        self.last_activity = time.monotonic()  # Last command or move
        self._reset_at = 0.0  # time.monotonic() of the last soft reset
        self._release_lock = threading.Lock()
        self._wake_lock = threading.Lock()
        self._home_since = 0.0  # time.monotonic() of $H. 0 = no homing to watch
        self._home_seen = False  # The board has shown the Home state

        self.in_flight_lengths = collections.deque()
        self.in_flight_bytes = 0
        self.logs = collections.deque(maxlen=150)

    def start(self):
        """Start the threads that connect to the Pico and ask for the status."""
        if PEN_LIFT == "stepper":
            self.log("Pen lift: stepper motor on Z (M3 S... becomes G0 Z...)")
        threading.Thread(target=self._connection_loop, daemon=True).start()
        threading.Thread(target=self._poll_loop, daemon=True).start()

    @property
    def sleeping(self) -> bool:
        """True while the motors are released (the board is in the Sleep state)."""
        return self.state.startswith("Sleep")

    def log(self, msg: str):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        self.logs.append(line)
        if self.echo:
            try:
                try:
                    print(line, flush=True)
                except UnicodeEncodeError:  # An old Windows console
                    print(line.encode("ascii", "replace").decode("ascii"), flush=True)
            except (OSError, ValueError):
                self.echo = False  # The console is closed. Keep the log in memory only.

    # --- Connection ---------------------------------------------------------

    def _find_port(self):
        """The port to open, or None. It logs one note for each problem."""
        if PORT_OVERRIDE:
            return PORT_OVERRIDE
        choice = choose_port(serial.tools.list_ports.comports(), UART_FALLBACK)
        if choice.device is None:
            self._note(
                "No driver board found. Connect the board with a USB cable. "
                "To see the serial ports, start the server with --list-ports. "
                + no_board_hint()
            )
            return None
        if choice.others:
            self._note(
                f"More than one board found ({', '.join(choice.others)}). "
                f"The server uses {choice.device}. "
                "To use another one, start the server with --serial-port."
            )
        else:
            self._port_note = ""
        return choice.device

    def _note(self, message: str):
        if message != self._port_note:  # One message for each problem
            self._port_note = message
            self.log(message.strip())

    def _wait_for_board(self, ser) -> str:
        """Wait until the board answers. Return the name that it printed at its start.

        An Arduino resets when the port opens. For CONNECT_DELAY seconds the server only
        listens (the board starts and prints its name, e.g. "Grbl 1.1h"). Then it asks for
        the status with "?" until the board answers. A Pico does not reset and answers at
        once. Raise ConnectionError if there is no answer.
        """
        banner = ""
        start = time.monotonic()
        next_probe = start + CONNECT_DELAY
        while time.monotonic() < start + CONNECT_DELAY + CONNECT_TIMEOUT:
            line = ser.readline().decode("utf-8", errors="ignore").strip()
            if line.startswith("<") and line.endswith(">"):
                self._parse_status(line)
                return banner
            if line.lower().startswith("grbl"):
                banner = line.split("[")[0].strip()  # "Grbl 1.1h ['$' for help]"
            if time.monotonic() >= next_probe:
                ser.write(b"?")
                next_probe = time.monotonic() + 0.5
        raise ConnectionError(
            f"No answer at {BAUD_RATE} baud. Check the cable, the port and the firmware."
        )

    def _connection_loop(self):
        while True:
            if not self.connected:
                port = self._find_port()
                if port:
                    try:
                        ser = serial.Serial(port, BAUD_RATE, timeout=0.1)
                        try:
                            banner = self._wait_for_board(ser)
                        except Exception:
                            ser.close()
                            raise
                        ser.reset_input_buffer()
                        with self.buf_cond:
                            self.ser = ser
                            self.port_name = port
                            self.board = banner
                            self.connected = True
                            self.in_flight_lengths.clear()
                            self.in_flight_bytes = 0
                            self.buf_cond.notify_all()
                        self._connect_error = ""
                        self.last_activity = time.monotonic()
                        self.position_lost = self.sleeping
                        self.log(
                            f"Connected to {port}" + (f" ({banner})" if banner else "")
                        )
                        if self.sleeping:
                            self.log(
                                "[INFO] The motors are released (the board sleeps). "
                                "Home ($H) wakes the board."
                            )
                        if banner.lower().startswith("grbl "):  # Not "GrblHAL"
                            self.log(
                                "[INFO] The board restarted when the port opened "
                                "(an Arduino does this). It takes the head as X0 Y0 now. "
                                "Put the head in the corner before the first job."
                            )
                        self._read_loop()
                    except Exception as e:
                        message = f"Connect failed ({port}): {e}"
                        hint = explain_serial_error(e, port)
                        if hint:
                            message += f" {hint}"
                        if (
                            message != self._connect_error
                        ):  # One message for each problem
                            self.log(message)
                            self._connect_error = message
                        self._disconnect()
            time.sleep(2.0)

    def _next_line(self, ser) -> bytes:
        """The next full line from the board. Empty: no complete line yet.

        readline() gives back half a line when its time runs out in the middle of the line
        (a slow USB serial driver, a busy computer). The half line waits here for the rest.
        Without this, a split "ok" is lost and the stream waits for it for ever.
        """
        raw = ser.readline()
        if self._partial:
            if raw:
                raw = self._partial + raw
                self._partial = b""
            elif time.monotonic() - self._partial_since > PARTIAL_LINE_TIMEOUT:
                raw, self._partial = self._partial, b""
                return raw  # The rest never came. Use the first part alone.
            else:
                return b""
        if raw and not raw.endswith(b"\n"):
            self._partial = raw
            self._partial_since = time.monotonic()
            return b""
        return raw

    def _disconnect(self):
        self._partial = b""
        with self.buf_cond:
            if self.ser:
                try:
                    self.ser.close()
                except Exception:
                    pass
            self.ser = None
            self.connected = False
            self.board = ""
            self.state = "Disconnected"
            self.streaming = False
            self.in_flight_lengths.clear()
            self.in_flight_bytes = 0
            self.buf_cond.notify_all()

    # --- Read ---------------------------------------------------------------

    def _read_loop(self):
        while self.connected:
            try:
                raw = self._next_line(self.ser)
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="ignore").strip()
                if not line:
                    continue
                if line.startswith("<") and line.endswith(">"):
                    self._parse_status(line)
                elif line.startswith("ALARM:"):
                    self._on_alarm(line)
                elif line == "ok" or line.startswith("error:"):
                    with self.buf_cond:
                        if self.in_flight_lengths:
                            self.in_flight_bytes -= self.in_flight_lengths.popleft()
                        self.buf_cond.notify_all()
                    if line.startswith("error:"):
                        self._home_since = 0.0  # A refused $H does not set the position
                        self.log(f"GRBL {line}")
                else:
                    self.log(f"RX: {line}")
            except Exception as e:
                self.log(f"Serial lost: {e}")
                self._disconnect()
                break

    def _on_alarm(self, line: str):
        try:
            self.last_alarm = describe_alarm(int(line[6:].strip()))
        except ValueError:
            self.last_alarm = line
        self.last_alarm_time = time.monotonic()
        self.log(f"{line}  {self.last_alarm}")

    def eta_seconds(self) -> int | None:
        """The time left for the job, from the speed so far. None if it is too early to know."""
        if not self.streaming or self.sent_lines < 20 or self.total_lines <= 0:
            return None
        active = time.monotonic() - self.job_started - self.paused_seconds
        if active <= 0:
            return None
        return int(active / self.sent_lines * (self.total_lines - self.sent_lines))

    def _watch_home(self):
        """After $H: when the board is Idle again, the position is known."""
        if not self._home_since:
            return
        waited = time.monotonic() - self._home_since
        if self.state.startswith("Home"):
            self._home_seen = True
        elif self.state.startswith("Idle") and (self._home_seen or waited > 0.5):
            self._home_since, self._home_seen = 0.0, False
            if self.position_lost:
                self.position_lost = False
                self.log("Homing done. The position is known again.")
        elif self.state.startswith("Alarm") and self._home_seen:
            self._home_since, self._home_seen = 0.0, False  # Homing failed
        if self._home_since and waited > 120.0:
            self._home_since, self._home_seen = 0.0, False

    def _parse_status(self, line: str):
        parts = line[1:-1].split("|")
        self.state = parts[0]
        if self.sleeping:
            self.position_lost = True  # Also when a person sends $SLP by hand
        elif not self.state.startswith(("Idle", "Alarm")):
            self.last_activity = time.monotonic()  # The machine moves
        self._watch_home()
        # A status that was sent just before the alarm can arrive after it. Wait 1 s.
        if (
            not self.state.startswith("Alarm")
            and time.monotonic() - self.last_alarm_time > 1.0
        ):
            self.last_alarm = ""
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
                if self._idle_release_due():
                    self.last_activity = (
                        time.monotonic()
                    )  # Try again after the same time
                    threading.Thread(target=self._auto_release, daemon=True).start()
            time.sleep(0.25)

    # --- Write --------------------------------------------------------------

    def send_realtime(self, byte_cmd: bytes):
        if byte_cmd == b"\x18":
            self._reset_at = time.monotonic()
        if self.connected and self.ser:
            try:
                with self.write_lock:
                    self.ser.write(byte_cmd)
            except Exception as e:
                self.log(f"RT send error: {e}")

    def _write_line(
        self, line: str, wait: float | None = 10.0, stoppable: bool = False
    ) -> bool:
        """Write one line to grblHAL and count it in the receive buffer.

        Every line goes out here: the job, the console and the pen buttons.
        The count goes down when grblHAL sends ok or error for the line.
        Wait up to `wait` seconds (None = no limit) until the line fits in the buffer.
        If stoppable is True, an abort ends the wait.
        With a stepper pen lift, "M3 S..." and "M5" go out as Z moves (see pen.py).
        """
        if self.sleeping and not self.wake():
            return False
        self.keep_locked = False
        self.last_activity = time.monotonic()
        payload = (to_machine(line).strip() + "\n").encode("ascii", errors="ignore")
        size = len(payload)
        deadline = None if wait is None else time.monotonic() + wait
        with self.buf_cond:
            # A line that is longer than the buffer goes out alone. Else it would wait for ever.
            while self.in_flight_bytes and self.in_flight_bytes + size > RX_BUFFER_SIZE:
                if not self.connected or (stoppable and self.abort_flag):
                    return False
                step = (
                    0.1 if deadline is None else min(0.1, deadline - time.monotonic())
                )
                if step <= 0:
                    return False
                self.buf_cond.wait(timeout=step)
            if not self.connected or not self.ser or (stoppable and self.abort_flag):
                return False
            try:
                with self.write_lock:
                    self.ser.write(payload)
            except Exception as e:
                self.log(f"TX error: {e}")
                return False
            self.in_flight_lengths.append(size)
            self.in_flight_bytes += size
        return True

    def send_immediate(self, gcode: str) -> bool:
        """Send one line now (it waits if the buffer is full). Return False if it was not sent."""
        if not self.connected or not self.ser:
            return False
        if not self._write_line(gcode):
            self.log(f"TX failed (buffer full or link lost): {gcode.strip()}")
            return False
        self.log(f"TX: {to_machine(gcode).strip()}")
        self._note_command(gcode)
        return True

    def _note_command(self, gcode: str):
        """Watch two commands that make the position known again after a release."""
        word = gcode.replace(" ", "").upper()
        if word == "$H":
            self._home_since, self._home_seen = time.monotonic(), False
        elif (
            word.startswith(("G92", "G10L20"))
            and not word.startswith("G92.")
            and ("X" in word or "Y" in word)
            and self.state.startswith("Idle")
            and self.position_lost
        ):
            self.position_lost = False
            self.log("Origin set. The position is known again.")

    def _send_all(self, cmds: list[str]) -> bool:
        for c in cmds:
            if not self.send_immediate(c):
                return False
        return True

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

    # --- Release the motors -------------------------------------------------

    def wake(self) -> bool:
        """Wake the board from sleep. Only a soft reset (Ctrl-X) does it.

        After the reset the machine is in Alarm or Idle, and the position is lost.
        Return False if the board does not wake up.
        """
        with self._wake_lock:
            if not self.sleeping:
                return True
            if time.monotonic() - self._reset_at > 1.0:  # No reset went out just now
                self.log("Waking the board from sleep (soft reset).")
                self.send_realtime(b"\x18")
            end = time.monotonic() + WAKE_TIMEOUT
            while self.sleeping and self.connected and time.monotonic() < end:
                time.sleep(0.05)
            with self.buf_cond:
                self.in_flight_lengths.clear()
                self.in_flight_bytes = 0
                self.buf_cond.notify_all()
            if self.sleeping:
                self.log("[WARN] The board did not wake up. Press its reset button.")
                return False
            self.position_lost = True
            return True

    def release_motors(self, auto: bool = False) -> tuple[bool, str]:
        """Lift the pen and release the motors ($SLP). Return (done, message).

        The board does not hold the carriage then. The machine loses the position.
        """
        if not self.connected:
            return False, "The board is not connected."
        if self.streaming:
            return False, "A job runs. Abort it, or wait until it ends."
        if not self._release_lock.acquire(blocking=False):
            return False, "The motors are being released now."
        try:
            if self.sleeping:
                return True, "The motors are already released."
            if not self.state.startswith(("Idle", "Alarm")):
                state = self.state.split(":")[0]
                return (
                    False,
                    f"The machine is in the {state} state. Wait until it stops.",
                )
            self.log(
                "Releasing the motors"
                + (" (idle timer)" if auto else "")
                + ": pen up, $SLP"
            )
            if not self.state.startswith("Alarm"):  # An alarm locks out G-code
                if not self.send_immediate(PEN_UP_CMD):
                    return False, "Could not lift the pen. The motors are not released."
                self._wait_until_idle(10.0)
            if not self.send_immediate("$SLP"):
                return False, "Could not send $SLP. The motors are not released."
            end = time.monotonic() + RELEASE_TIMEOUT
            while not self.sleeping and self.connected and time.monotonic() < end:
                time.sleep(0.05)
            if not self.sleeping:
                self.log(
                    "[WARN] The board did not go to sleep. Does the firmware know $SLP?"
                )
                return (
                    False,
                    "The board did not go to sleep. The motors are still locked.",
                )
            self.position_lost = True
            self.last_activity = time.monotonic()
            self.log(
                "Motors released. Move the carriage by hand if you want. "
                "Then click Home ($H), or Unlock ($X) and Set Origin."
            )
            return True, (
                "Motors released. Move the carriage by hand if you want. "
                "Before the next job, click Home ($H), or Unlock ($X) and Set Origin."
            )
        finally:
            self._release_lock.release()

    def set_idle_release(self, seconds: int):
        """Release the motors after this many idle seconds. 0 = never."""
        self.idle_release_s = seconds
        self.last_activity = time.monotonic()
        self.log(
            f"Auto release: after {seconds} s idle."
            if seconds
            else "Auto release: off."
        )

    def _idle_release_due(self) -> bool:
        return (
            self.idle_release_s > 0
            and self.connected
            and not self.streaming
            and not self.keep_locked
            and self.state.startswith("Idle")
            and not self._release_lock.locked()
            and time.monotonic() - self.last_activity >= self.idle_release_s
        )

    def _auto_release(self):
        done, message = self.release_motors(auto=True)
        if not done:
            self.log(f"[WARN] Auto release: {message}")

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
        return self._send_all(trace_commands(bounds))

    def pen_change(self, x: float | None = None, y: float | None = None) -> bool:
        """Lock steppers, lift pen, and park at accessible pen-swap position."""
        if not self.connected:
            return False
        px, py, cmds = pen_change_commands(x, y)
        self.log(f"Pen Change: parking at X{px:.1f} Y{py:.1f} (steppers locked)")
        done = self._send_all(cmds)
        self.keep_locked = True  # The idle timer waits for the next command
        return done

    def pen_clean(
        self, x: float | None = None, y: float | None = None, size: float = 12.0
    ) -> bool:
        """Move to clean/prime zone and draw a small zigzag to get ink flowing."""
        if self.streaming or not self.connected:
            return False
        cx, cy, w, cmds = pen_clean_commands(x, y, size)
        self.log(f"Pen Clean: priming at X{cx:.1f} Y{cy:.1f} ({w:.0f}mm zigzag)")
        return self._send_all(cmds)

    # --- Stream a file ------------------------------------------------------

    def start_stream(self, filepath: Path, speed: int = 100, limit: int = 0) -> bool:
        """Start a job. speed: percent of the feed in the file. limit: mm/min, 0 = off."""
        if self.streaming or not self.connected:
            return False
        self.draw_speed = speed
        self.max_feed = limit
        self.current_file = filepath.name
        self.abort_flag = False
        self.paused = False
        self.job_started = time.monotonic()
        self.paused_seconds = 0.0
        self.streaming = True
        threading.Thread(
            target=self._stream_worker, args=(filepath,), daemon=True
        ).start()
        return True

    def _wait_until_idle(self, timeout: float = 300.0):
        """Wait until grblHAL has done every line sent and reports Idle (or Alarm)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end and self.connected and not self.abort_flag:
            with self.buf_cond:
                all_done = self.in_flight_bytes == 0
            if all_done:
                time.sleep(
                    0.4
                )  # The status comes 4 times each second. Wait for a new one.
                if self.state.startswith(("Idle", "Alarm")):
                    return
            else:
                time.sleep(0.1)

    def _pen_change_pause(self):
        """Park the pen. Wait until the machine stops. Then wait for the user to click Resume."""
        self.log("PEN CHANGE (M0): parking the pen")
        self.pen_change()
        self._wait_until_idle()
        if self.abort_flag or not self.connected:
            return
        self.paused = True
        self.log("PEN CHANGE PAUSE (M0): swap the pen, then click Resume")
        while self.paused and not self.abort_flag and self.connected:
            time.sleep(0.1)
            self.paused_seconds += 0.1

    def _stream_worker(self, filepath: Path):
        self.log(f"Streaming started: {filepath.name}")
        try:
            with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                lines = [clean for raw in f if (clean := clean_line(raw))]

            if self.draw_speed != 100 or self.max_feed > 0:
                lines = scale_feeds(lines, self.draw_speed, self.max_feed)
                limit = f", limit {self.max_feed} mm/min" if self.max_feed > 0 else ""
                self.log(
                    f"Draw speed: {self.draw_speed} % of the speed in the file{limit}."
                )

            self.total_lines = len(lines)
            self.sent_lines = 0
            with self.buf_cond:
                self.in_flight_lengths.clear()
                self.in_flight_bytes = 0

            for line in lines:
                if self.abort_flag or not self.connected:
                    break
                if line.upper().startswith("M0") and (
                    len(line) == 2 or not line[2].isdigit()
                ):
                    # The server does the pause. M0 does not go to grblHAL: it would hold
                    # the machine a second time, and the user would have to press Resume twice.
                    self._pen_change_pause()
                    self.sent_lines += 1
                    continue
                while self.paused and not self.abort_flag:
                    time.sleep(0.1)
                    self.paused_seconds += 0.1
                if not self._write_line(line, wait=None, stoppable=True):
                    break
                self.sent_lines += 1

            self.log(
                "Streaming finished." if not self.abort_flag else "Streaming aborted."
            )
        except Exception as e:
            self.log(f"Stream error: {e}")
        finally:
            self.streaming = False
