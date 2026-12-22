"""The maths of the StallGuard helper. There is no screen code here.

Sensorless homing needs a threshold (StallGuard4, 0 to 255). A higher value stops
sooner. Too high: the carriage stops before the frame. Too low: it does not stop at
the frame (grinding, or ALARM:9). The helper tests values, and the user says what
happened. It looks for the range that works and picks the middle.
"""

from dataclasses import dataclass, field

from .constants import PEN_UP_CMD, STALL_EDGE_GAP, STALL_MAX

# axis: (seek threshold, feed threshold). The same numbers as in firmware/*.gcode.
STALL_KEYS = {"X": (200, 220), "Y": (201, 221)}
HOME_CMD = {"X": "$HX", "Y": "$HY"}
HOMING_ENABLE_KEY = 22  # $22: homing on
SENSORLESS_KEY = 339  # $339: mask of the axes that home without switches (3 = X and Y)
AXIS_BIT = {"X": 1, "Y": 2}
NARROW_WINDOW = 12  # A good range narrower than this is a hint of a hardware problem

WEAK_ALARMS = {9}  # No stop found in the search distance: the value is too low
STRONG_ALARMS = {1, 8}  # A limit fired too soon: the value is too high

OUTCOME_TEXT = {
    "weak": "Too low (it did not stop at the frame)",
    "good": "Good (it stopped at the frame)",
    "strong": "Too high (it stopped early)",
}


def alarm_outcome(code: int | None) -> str | None:
    """What an alarm during a test means: "weak", "strong" or None (not known)."""
    if code in WEAK_ALARMS:
        return "weak"
    if code in STRONG_ALARMS:
        return "strong"
    return None


def set_commands(axis: str, value: int) -> list[str]:
    """Set the fast and the slow threshold of the axis to one value."""
    seek, feed = STALL_KEYS[axis]
    return [f"${seek}={value}", f"${feed}={value}"]


def trial_commands(axis: str, value: int, in_alarm: bool) -> list[str]:
    """Lines for one test: the value, then homing of one axis.

    G-code (the pen lift) is not allowed in an alarm. So an alarm is unlocked first.
    """
    cmds = ["$X"] if in_alarm else []
    cmds += [PEN_UP_CMD] + set_commands(axis, value) + [HOME_CMD[axis]]
    return cmds


def warnings(settings: dict[int, float], axis: str) -> list[str]:
    """Settings that stop sensorless homing. Only keys that the board sent are checked."""
    found = []
    if HOMING_ENABLE_KEY in settings and not int(settings[HOMING_ENABLE_KEY]):
        found.append("Homing is off ($22=0). Send $22=1.")
    if (
        SENSORLESS_KEY in settings
        and not int(settings[SENSORLESS_KEY]) & AXIS_BIT[axis]
    ):
        found.append(
            f"Sensorless homing is off for {axis} (${SENSORLESS_KEY}="
            f"{int(settings[SENSORLESS_KEY])}). Send ${SENSORLESS_KEY}=3."
        )
    return found


@dataclass
class StallSearch:
    """The tests of one axis and what they say.

    weak: the highest value that did not stop at the frame (too low).
    strong: the lowest value that stopped early (too high).
    good: values that stopped at the frame.
    """

    axis: str
    start: int
    weak: int | None = None
    strong: int | None = None
    good: list[int] = field(default_factory=list)
    history: list[tuple[int, str]] = field(default_factory=list)

    def record(self, value: int, outcome: str):
        if outcome not in OUTCOME_TEXT:
            raise ValueError(f"Unknown outcome: {outcome}")
        self.history.append((value, outcome))
        if outcome == "weak":
            self.weak = value if self.weak is None else max(self.weak, value)
        elif outcome == "strong":
            self.strong = value if self.strong is None else min(self.strong, value)
        else:
            self.good.append(value)

    @property
    def conflict(self) -> bool:
        """The answers do not fit together. For example, a lower value stopped early."""
        if (
            self.weak is not None
            and self.strong is not None
            and self.weak >= self.strong
        ):
            return True
        if self.good:
            if self.weak is not None and min(self.good) <= self.weak:
                return True
            if self.strong is not None and max(self.good) >= self.strong:
                return True
        return False

    def next_value(self) -> int | None:
        """The next value to test. None: no more tests are needed, or no value fits."""
        if self.conflict:
            return None
        low = -1 if self.weak is None else self.weak
        high = STALL_MAX + 1 if self.strong is None else self.strong
        if not self.good:
            if not self.history:
                return max(0, min(STALL_MAX, self.start))
            if high - low <= 1:
                return None  # No number is left between "too low" and "too high"
            return (low + high) // 2
        # A good value is known. Look for the edges of the good range, the larger gap first.
        gaps = (
            (min(self.good) - low, (low + min(self.good)) // 2),
            (high - max(self.good), (max(self.good) + high) // 2),
        )
        open_gaps = [gap for gap in gaps if gap[0] > STALL_EDGE_GAP]
        return max(open_gaps)[1] if open_gaps else None

    @property
    def done(self) -> bool:
        """A good range is known and both edges are known well."""
        return bool(self.good) and not self.conflict and self.next_value() is None

    def window(self) -> tuple[float, float] | None:
        """The good range, from the edges that are known. None if no value was good."""
        if not self.good or self.conflict:
            return None
        lowest, highest = min(self.good), max(self.good)
        low = lowest if self.weak is None else (self.weak + lowest) / 2.0
        high = highest if self.strong is None else (highest + self.strong) / 2.0
        return low, high

    def recommended(self) -> int | None:
        """The value in the middle of the good range."""
        window = self.window()
        if window is None:
            return None
        return int((window[0] + window[1]) / 2.0 + 0.5)

    def advice(self) -> str:
        """A text for the user about the state of the search."""
        if self.conflict:
            return (
                "The answers do not fit together (a lower value stopped early, or a "
                "higher value did not stop). The stall signal is not stable. Check the "
                "motor current ($140, $141), the belts and the DIAG wires. Then start again."
            )
        if not self.good:
            if self.history and self.next_value() is None:
                return (
                    "No value between 0 and 255 worked. Check the DIAG wires, the "
                    "motor current ($140, $141), the homing speed ($25) and StealthChop."
                )
            return "Test the value below. Watch the carriage."
        window = self.window()
        text = f"A good range is about {window[0]:.0f} to {window[1]:.0f}."
        if window[1] - window[0] < NARROW_WINDOW:
            text += (
                " The range is narrow. Homing may not be reliable. Check the motor "
                "current ($140, $141), the homing speed ($25) and the belt tension."
            )
        return text
