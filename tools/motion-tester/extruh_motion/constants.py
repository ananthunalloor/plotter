"""Settings and limits of the motion tester."""

import re

BAUD_RATE = 115200
PEN_UP_CMD = "M3 S120"
PEN_DOWN_CMD = "M3 S40"
PEN_SERVO_MID_S = (
    80.0  # M3 S below this value = pen down (like the preview and the Nano)
)
PEN_Z_UP = 0.0  # Stepper pen lift: Z of the pen-up position (mm)
PEN_Z_DOWN = -3.0  # Stepper pen lift: first value of Z for pen down (mm, below 0)
PEN_Z_STEP = 0.5  # Stepper pen lift: one click of the Z buttons (mm)
PEN_Z_FEED = 300  # Stepper pen lift: feed of the Z buttons (mm/min)
BED_WIDTH = 420.0
BED_HEIGHT = 297.0
BED_TOLERANCE = 0.5  # mm outside the bed that a plot may go (rounding in the G-code)
PEN_CHANGE_POS = (210.0, 10.0)  # Front-center position, easy to reach
PEN_CHANGE_FEED = 4000  # mm/min to the pen change position
MAX_FILE_MB = 20  # Larger G-code files are not loaded
ETA_MIN_LINES = 20  # Lines to send before the time left is shown
CAL_DISTANCES = (100, 150, 200, 250)  # Test distances of the calibration wizard (mm)
CAL_FEED = 1500  # Feed of the test moves of X and Y (mm/min)
CAL_DIR_MM = 10.0  # Test move of the direction check (mm)
CAL_Z_MM = 5.0  # Test move of the pen lift (mm)
SPEED_MIN = 10  # Draw speed of a plot, in percent of the speed in the file
SPEED_MAX = 200
CAL_SPEED_X = 200.0  # Speed test of the wizard: a rectangle, X side (mm)
CAL_SPEED_Y = 150.0  # Y side (mm)
CAL_SPEED_LOOPS = 4  # Number of times round the rectangle
CAL_SPEED_FEEDS = (1500, 2500, 3500, 4500)  # Test speeds to choose from (mm/min)
CAL_DRIFT_OK_MM = 0.5  # The pen must end this close to the start mark
CAL_SQUARE_SIZES = ((150, 100), (200, 150), (250, 200))  # Squareness test: X by Y (mm)
CAL_SQUARE_OK_DEG = 0.1  # Axes this close to 90 degrees: square
CAL_SQUARE_FINE_DEG = 0.3  # Up to this angle the drawings are still fine
CAL_CIRCLE_SIZES = (60, 100, 150)  # Circle test: diameter (mm)
CAL_CIRCLE_SEGMENTS = 120  # Straight lines of the circle (0.03 mm from a true circle)
CAL_CIRCLE_FEED = 1500  # Feed of the circle test (mm/min)
CAL_CIRCLE_SCALE_OK = 0.5  # X and Y diameters may differ by this many percent
CAL_CIRCLE_GAP_OK_MM = 0.5  # The circle must close this well
STALL_MAX = 255  # StallGuard4 threshold: 0 to 255. Higher = stops sooner
STALL_EDGE_GAP = 8  # The helper stops searching when an edge is known this well
BOOT_WAIT_S = 2.5  # Max wait for the Nano to restart after the port opens
ACK_IDLE_TIMEOUT_S = 30.0  # Machine is idle but sends no "ok": the reply is lost
REALTIME_CMDS = ("?", "!", "~")
GCODE_SUFFIXES = (".gcode", ".nc", ".gc")
PREVIEW_MIN_MM = 0.7  # Shorter preview segments are merged (keeps big files fast)
NANO_LINE_MAX = 95  # Longest line the Nano firmware accepts (spaces removed)
NANO_G_CODES = {0, 1, 4, 10, 17, 20, 21, 40, 49, 54, 61, 80, 90, 91, 92, 92.1, 94}

SETTING_RE = re.compile(r"^\$(\d+)=\s*(-?\d+(?:\.\d+)?)")  # $100=1280.000
FEED_RE = re.compile(r"(?<![A-Za-z])[Ff]\s*[-+]?(?:\d+(?:\.\d*)?|\.\d+)")
WORD_RE = re.compile(r"([A-Z])\s*([-+]?(?:\d+(?:\.\d*)?|\.\d+))")
DWELL_RE = re.compile(r"G0?4(?![\d.]).*?P\s*(\d+(?:\.\d*)?|\.\d+)")
