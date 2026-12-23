"""The settings of the Pi server."""

import os
from pathlib import Path

# Serial link to the Pico 2 (grblHAL)
BAUD_RATE = 115200
RX_BUFFER_SIZE = 128  # grblHAL receive buffer, in bytes
PICO_VID = 0x2E8A
UART_FALLBACK = "/dev/serial0"
# Seconds to wait after the port opens. An Arduino Nano resets then and needs about 2.5 s.
CONNECT_DELAY = 2.5
# After that, the board has this many seconds to answer the status request "?".
# No answer: the server does not say "Connected" (wrong port, wrong baud rate).
CONNECT_TIMEOUT = 6.0
# Serial port. Empty: the server finds the port. To use one port, set the environment
# variable EXTRUH_PORT (for example /dev/ttyUSB0 for an Arduino Nano with a CH340 chip).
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

# Web server
HOST = "0.0.0.0"
PORT = 5000
THREADS = 6  # waitress worker threads. The server must run as ONE process (the state is in memory).
