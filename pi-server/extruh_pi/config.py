"""The settings of the Pi server."""

from pathlib import Path

# Serial link to the Pico 2 (grblHAL)
BAUD_RATE = 115200
RX_BUFFER_SIZE = 128  # grblHAL receive buffer, in bytes
PICO_VID = 0x2E8A
UART_FALLBACK = "/dev/serial0"

# Files
UPLOAD_DIR = Path(__file__).resolve().parent.parent / "uploads"
UPLOAD_EXTENSIONS = (".gcode", ".nc", ".gc")

# Pen (servo on the spindle PWM output)
PEN_UP_CMD = "M3 S120"
PEN_DOWN_CMD = "M3 S40"

# Machine bed and park positions, in mm
BED_WIDTH = 420.0
BED_HEIGHT = 297.0
PEN_CHANGE_POS = (210.0, 10.0)  # Front-center position, easy to reach
PEN_CLEAN_POS = (10.0, 10.0)  # Corner zone for the scribble and prime

# Web server
HOST = "0.0.0.0"
PORT = 5000
