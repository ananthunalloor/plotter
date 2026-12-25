"""The settings of the Pi server."""

import os
from pathlib import Path

# Serial link to the Pico 2 (grblHAL)
BAUD_RATE = 115200
RX_BUFFER_SIZE = 128  # grblHAL receive buffer, in bytes
PICO_VID = 0x2E8A
# USB vendor IDs of the driver boards, best first. The server uses the first board that
# it finds in this list. A USB serial port with another ID is the last choice.
BOARD_VIDS = (
    (PICO_VID, "Raspberry Pi Pico"),
    (0x1A86, "CH340 (Arduino Nano clone)"),
    (0x0403, "FTDI (Arduino Nano)"),
    (0x2341, "Arduino"),
    (0x2A03, "Arduino"),
    (0x10C4, "CP210x"),
)
UART_FALLBACK = "/dev/serial0"  # Only on a Raspberry Pi. Other devices do not have it.
# Seconds to wait after the port opens. An Arduino Nano resets then and needs about 2.5 s.
CONNECT_DELAY = 2.5
# After that, the board has this many seconds to answer the status request "?".
# No answer: the server does not say "Connected" (wrong port, wrong baud rate).
CONNECT_TIMEOUT = 6.0
# A line from the board can come in two parts. The server waits this many seconds for the
# second part. After that it uses the first part alone.
PARTIAL_LINE_TIMEOUT = 2.0
# Serial port. Empty: the server finds the port. To use one port, set the environment
# variable EXTRUH_PORT or start the server with --serial-port. Examples:
# /dev/ttyUSB0 (Linux), /dev/cu.usbserial-1410 (Mac), COM3 (Windows).
PORT_OVERRIDE = os.environ.get("EXTRUH_PORT", "").strip()

# Files
UPLOAD_DIR = Path(__file__).resolve().parent.parent / "uploads"
UPLOAD_EXTENSIONS = (".gcode", ".nc", ".gc")
MAX_UPLOAD_MB = 20

# Draw speed of a job. The page sends it with the start request.
#   speed : percent of the speed in the G-code file (100 = the file as it is)
#   limit : highest feed of a drawing move in mm/min (0 = no limit)
DRAW_SPEED_MIN = 10
DRAW_SPEED_MAX = 200
FEED_LIMIT_MIN = 100  # A limit below this is a typing mistake. Use 0 for "no limit".
FEED_LIMIT_MAX = 20000

# Release the motors: the drivers stop the current in the motors, so a person can move
# the carriage by hand. The machine then does not know where the carriage is.
#   IDLE_RELEASE_S : release the motors after this many seconds without a command or a
#                    move. 0 = never (the default). The page can change it. Set it at the
#                    start with --idle-release or the environment variable EXTRUH_IDLE_RELEASE.
# The Pico and the Nano use $SLP for this. Only a soft reset (Ctrl-X) wakes them again.
IDLE_RELEASE_MIN = 30  # A time below this is a typing mistake. Use 0 for "never".
IDLE_RELEASE_MAX = 86400  # One day
RELEASE_TIMEOUT = 3.0  # Seconds that the board has to go to sleep
WAKE_TIMEOUT = 3.0  # Seconds that the board has to wake up
try:
    IDLE_RELEASE_S = int(os.environ.get("EXTRUH_IDLE_RELEASE", "").strip() or "0")
except ValueError:
    IDLE_RELEASE_S = -1
if IDLE_RELEASE_S != 0 and not IDLE_RELEASE_MIN <= IDLE_RELEASE_S <= IDLE_RELEASE_MAX:
    raise SystemExit(
        "EXTRUH_IDLE_RELEASE must be 0 (never) or a number of seconds from "
        f"{IDLE_RELEASE_MIN} to {IDLE_RELEASE_MAX}."
    )

# Pen commands. The G-code files and the buttons use these two lines.
PEN_UP_CMD = "M3 S120"
PEN_DOWN_CMD = "M3 S40"
PEN_SERVO_MID_S = (
    80.0  # M3 S below this value = pen down (like the preview and the Nano)
)

# Pen lift: "servo" or "stepper". Set it with the environment variable EXTRUH_PEN_LIFT.
#   servo   : the pen servo gets M3 S... as it is (grblHAL spindle PWM, or the Nano servo).
#   stepper : a stepper motor on the Z axis lifts the pen. The server turns M3 S... into
#             G0 Z0 (up) and G0 Z-3 (down). Z = 0 is the pen-up position.
PEN_LIFT = os.environ.get("EXTRUH_PEN_LIFT", "servo").strip().lower()
PEN_Z_UP = 0.0  # mm. Z of the pen-up position
PEN_Z_DOWN = float(os.environ.get("EXTRUH_PEN_Z_DOWN", "-3.0"))  # mm, below 0
if PEN_LIFT not in ("servo", "stepper"):
    raise SystemExit(f"EXTRUH_PEN_LIFT must be servo or stepper, not '{PEN_LIFT}'.")
if not -50.0 <= PEN_Z_DOWN < PEN_Z_UP:
    raise SystemExit("EXTRUH_PEN_Z_DOWN must be a negative number of mm (-50 to 0).")

# Machine bed and park positions, in mm
BED_WIDTH = 420.0
BED_HEIGHT = 297.0
BED_TOLERANCE = 0.5  # mm outside the bed that a job may go (rounding of the G-code)
PEN_CHANGE_POS = (210.0, 10.0)  # Front-center position, easy to reach
PEN_CLEAN_POS = (10.0, 10.0)  # Corner zone for the scribble and prime

# Web server. Set them with --host and --web-port, or with the environment variables
# EXTRUH_HOST and EXTRUH_WEB_PORT. Host 127.0.0.1 = only this device can open the page.
HOST = os.environ.get("EXTRUH_HOST", "").strip() or "0.0.0.0"
try:
    PORT = int(os.environ.get("EXTRUH_WEB_PORT", "").strip() or "5000")
except ValueError:
    raise SystemExit("EXTRUH_WEB_PORT must be a number from 1 to 65535.") from None
if not 1 <= PORT <= 65535:
    raise SystemExit("EXTRUH_WEB_PORT must be a number from 1 to 65535.")
THREADS = 6  # waitress worker threads. The server must run as ONE process (the state is in memory).
