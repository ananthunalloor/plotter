"""The two objects that all parts of the app share: the machine and the screen state."""

from dataclasses import dataclass, field
from pathlib import Path

from imgui_bundle import portable_file_dialogs as pfd

from .calibration import Plan
from .controller import DirectSerialController
from .gcode import LoadedGCode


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


ctrl = DirectSerialController()
ui = UIState()
wizard = WizardState()
