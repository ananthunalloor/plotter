"""The two objects that all parts of the app share: the machine and the screen state."""

from dataclasses import dataclass, field
from pathlib import Path

from imgui_bundle import portable_file_dialogs as pfd

from .calibration import Plan
from .constants import CAL_CIRCLE_FEED, CAL_CIRCLE_SIZES, CAL_SQUARE_SIZES
from .controller import DirectSerialController
from .gcode import LoadedGCode
from .stallguard import StallSearch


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
    force_plot: bool = False  # Plot even if the G-code goes outside the bed
    draw_speed: int = 100  # Percent of the speed in the G-code file
    max_draw_feed: int = 0  # Highest draw feed in mm/min. 0 = no limit
    margins_linked: bool = True  # One safe margin for all sides
    # Safe margin on each side of the bed (mm). Top is the back (Y+).
    margin_left: float = 0.0
    margin_top: float = 0.0
    margin_right: float = 0.0
    margin_bottom: float = 0.0
    raw_cmd: str = ""
    copy_feedback_until: float = 0.0
    last_port_scan: float = 0.0
    gcode: LoadedGCode = field(default_factory=LoadedGCode)
    open_dialog: pfd.open_file | None = None
    picker: FallbackPickerState = field(default_factory=FallbackPickerState)
    dialog_busy: bool = False

    def margins(self) -> tuple[float, float, float, float]:
        """Left, top, right and bottom safe margin of the bed (mm). Top is the back."""
        return self.margin_left, self.margin_top, self.margin_right, self.margin_bottom


@dataclass
class WizardState:
    """Where the calibration wizard is. The measured values are what the user typed."""

    open: bool = False
    step: int = 0
    distance: float = 100.0  # Test distance for X and Y (mm)
    commanded: dict[str, float] = field(default_factory=dict)  # axis -> test move (mm)
    measured: dict[str, float] = field(default_factory=dict)  # axis -> typed (mm)
    direction_ok: dict[str, bool] = field(default_factory=dict)
    speed_feed: int = 2500  # Speed test: feed in mm/min
    speed_drift: float | None = None  # Speed test: typed distance from the start mark
    speed_ran: bool = False  # The speed test moves were sent
    speed_saved: int | None = None  # The speed limit that the wizard set (mm/min)
    # Squareness: a rectangle with both diagonals. The user types the diagonals.
    square_size: tuple[int, int] = CAL_SQUARE_SIZES[1]  # Chosen size X, Y (mm)
    square_drawn: tuple[int, int] | None = None  # The size that was drawn
    diag1: float = 0.0  # Typed: front left to back right. 0 = not typed
    diag2: float = 0.0  # Typed: front right to back left
    # Circle: a circle with four diameters. The user types them.
    circle_d: int = CAL_CIRCLE_SIZES[1]  # Chosen diameter (mm)
    circle_feed: int = CAL_CIRCLE_FEED
    circle_drawn: int | None = None  # The diameter that was drawn
    circle_h: float = 0.0  # Typed diameters. 0 = not typed
    circle_v: float = 0.0
    circle_d45: float = 0.0
    circle_d135: float = 0.0
    circle_gap: float = 0.0  # Typed: gap where the circle closes. 0 = closes
    busy_until: float = 0.0  # The status report is slow: block the buttons for a moment
    settings_asked: bool = False  # $$ was sent when the wizard opened
    applied_plan: Plan | None = None  # What was sent. Kept, because $$ then changes

    def restart(self):
        self.step = 0
        self.commanded.clear()
        self.measured.clear()
        self.direction_ok.clear()
        self.settings_asked = False
        self.applied_plan = None
        self.speed_drift = None
        self.speed_ran = False
        self.speed_saved = None
        self.reset_square()
        self.reset_circle()

    def reset_square(self):
        self.square_drawn = None
        self.diag1 = self.diag2 = 0.0

    def reset_circle(self):
        self.circle_drawn = None
        self.circle_h = self.circle_v = 0.0
        self.circle_d45 = self.circle_d135 = 0.0
        self.circle_gap = 0.0


@dataclass
class StallState:
    """The StallGuard helper. phase: idle, running, ask (the user answers) or error."""

    open: bool = False
    axis: str = "X"
    start: int = 80  # First value to test
    search: StallSearch | None = None
    phase: str = "idle"
    value: int = 0  # The value that is under test
    alarm_before: int = 0  # ctrl.alarm_count when the test started
    generation: int = 0  # ctrl.generation when the test started (ABORT changes it)
    target: int = 0  # ctrl.lines_done when every line of the test is acknowledged
    busy_until: float = 0.0
    message: str = ""  # What the last test showed
    original: dict[int, float] = field(
        default_factory=dict
    )  # Settings before the tests
    applied: bool = False
    settings_asked: bool = False

    def restart(self):
        self.search = None
        self.phase = "idle"
        self.message = ""
        self.original = {}
        self.applied = False
        self.settings_asked = False


ctrl = DirectSerialController()
ui = UIState()
wizard = WizardState()
stall = StallState()
