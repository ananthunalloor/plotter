"""The maths of the calibration wizard. There is no screen code in this file."""

from dataclasses import dataclass, field

import math

from .constants import (
    BED_HEIGHT,
    BED_WIDTH,
    CAL_DRIFT_OK_MM,
    CAL_SPEED_LOOPS,
    CAL_SPEED_X,
    CAL_SPEED_Y,
)

MIN_FACTOR = 0.5  # A correction below 0.5 or above 2 means a wrong measurement
MAX_FACTOR = 2.0
# The pen lift has a wider range. The first value of a new mechanism can be far off
# (28BYJ-48: ULN_MM_PER_TURN is a guess until you measure it).
MIN_FACTOR_Z = 0.1
MAX_FACTOR_Z = 20.0
SAME_PERCENT = 1.0  # X and Y may differ by this much before the wizard warns you
ROOM_TOLERANCE = 0.5  # mm
SETTING_KEYS = {"X": 100, "Y": 101, "Z": 102}  # grblHAL: steps per mm
BED_LIMIT = {"X": BED_WIDTH, "Y": BED_HEIGHT}


def correction(commanded: float, measured: float, axis: str = "X") -> float:
    """Factor for the steps per mm. The pen moved less than commanded: factor above 1."""
    if commanded <= 0 or measured <= 0:
        raise ValueError("The distance must be more than 0 mm.")
    factor = commanded / measured
    low, high = (
        (MIN_FACTOR_Z, MAX_FACTOR_Z) if axis == "Z" else (MIN_FACTOR, MAX_FACTOR)
    )
    if not low <= factor <= high:
        raise ValueError(
            f"{measured:g} mm is too far from {commanded:g} mm. Measure again."
        )
    return factor


def room_error(axis: str, position: float, distance: float) -> str | None:
    """A text if the test move would leave the bed, else None."""
    limit = BED_LIMIT[axis]
    if position + distance > limit + ROOM_TOLERANCE:
        return (
            f"Not enough room. The pen is at {axis} {position:.1f} mm, and the bed "
            f"ends at {limit:g} mm. Move the pen toward 0 first."
        )
    if position < -ROOM_TOLERANCE:
        return f"The pen is at {axis} {position:.1f} mm, outside the bed."
    return None


def pen_up_error(z: float) -> str | None:
    """The pen lift test starts with the pen up (Z near 0)."""
    if z < -0.5:
        return f"The pen is down (Z {z:.1f} mm). Lift it first: Pen Up, or Z+."
    return None


@dataclass
class Row:
    axis: str
    commanded: float
    measured: float
    factor: float
    old: float | None  # The setting now, if the board told us
    new: float | None

    @property
    def error_percent(self) -> float:
        return (self.measured - self.commanded) / self.commanded * 100.0


@dataclass
class Plan:
    rows: list[Row] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)  # $100=... lines to send
    notes: list[str] = field(default_factory=list)


def build_plan(
    settings: dict[int, float],
    commanded: dict[str, float],
    measured: dict[str, float],
) -> Plan:
    """Make the new settings from the measured distances.

    A CoreXY machine has one pulley size for both motors. So X and Y get the same
    factor: the mean of the X and the Y factor. Z (the pen lift) has its own.
    """
    for axis in ("X", "Y"):
        if axis not in measured or axis not in commanded:
            raise ValueError(f"Measure {axis} first.")
    plan = Plan()
    fx = correction(commanded["X"], measured["X"])
    fy = correction(commanded["Y"], measured["Y"])
    mean = (fx + fy) / 2
    gap = abs(fx - fy) / mean * 100.0
    if gap > SAME_PERCENT:
        plan.notes.append(
            f"X and Y differ by {gap:.1f} %. Check the belts, the pulleys and that "
            "the axes are square. Both axes get the mean."
        )
    factors = {"X": mean, "Y": mean}
    if "Z" in measured and "Z" in commanded:
        factors["Z"] = correction(commanded["Z"], measured["Z"], "Z")
        if not MIN_FACTOR <= factors["Z"] <= MAX_FACTOR:
            plan.notes.append(
                "The pen lift changes a lot. Apply it, then measure again to check."
            )

    for axis, factor in factors.items():
        old = settings.get(SETTING_KEYS[axis])
        new = old * factor if old is not None else None
        plan.rows.append(Row(axis, commanded[axis], measured[axis], factor, old, new))
        if new is not None:
            plan.commands.append(f"${SETTING_KEYS[axis]}={new:.3f}")

    if not plan.commands:
        plan.notes.append(
            "No settings were read ($$). A grblHAL board: click Read settings. "
            "An Arduino Nano: change the sketch, see below."
        )
        plan.notes.append(f"Nano: multiply STEPS_PER_MM by {mean:.4f} (X and Y).")
        if "Z" in factors:
            plan.notes.append(
                f"Nano: divide PEN_MM_PER_TURN by {factors['Z']:.4f} (pen lift). "
                "With a 28BYJ-48, divide ULN_MM_PER_TURN."  # Pico: $102 above
            )
    return plan


# ---------------------------------------------------------------------------
# Speed test: the pen goes round a rectangle and must end at the start mark
# ---------------------------------------------------------------------------
MAX_DRIFT_MM = 50.0  # More than this is not a lost-step error: the test went wrong


@dataclass
class SpeedResult:
    ok: bool  # No lost steps at the tested feed
    feed: int  # The feed to use as the speed limit (mm/min)
    text: str


def speed_commands(feed: int) -> list[str]:
    """Jog moves that go round the rectangle. The pen ends where it started."""
    loop = [
        f"$J=G91 X{CAL_SPEED_X:.2f} F{feed}",
        f"$J=G91 Y{CAL_SPEED_Y:.2f} F{feed}",
        f"$J=G91 X{-CAL_SPEED_X:.2f} F{feed}",
        f"$J=G91 Y{-CAL_SPEED_Y:.2f} F{feed}",
    ]
    return loop * CAL_SPEED_LOOPS


def speed_seconds(feed: int) -> float:
    """The time of the test, without the speed up and slow down."""
    length = 2 * (CAL_SPEED_X + CAL_SPEED_Y) * CAL_SPEED_LOOPS
    return length / max(1, feed) * 60.0


def speed_verdict(feed: int, drift: float) -> SpeedResult:
    """drift: how far the pen ended from the start mark (mm)."""
    if not math.isfinite(drift) or drift < 0:
        raise ValueError("The distance cannot be less than 0 mm.")
    if drift > MAX_DRIFT_MM:
        raise ValueError(
            f"{drift:g} mm is too much for lost steps. Check the mark and measure again."
        )
    if drift <= CAL_DRIFT_OK_MM:
        return SpeedResult(
            True, feed, f"No steps were lost at {feed} mm/min. This speed is safe."
        )
    factor = 0.8 if drift <= 2.0 else 0.6
    safe = max(100, int(feed * factor) // 100 * 100)
    return SpeedResult(
        False,
        safe,
        f"The pen ended {drift:g} mm from the mark. Steps were lost at {feed} mm/min. "
        f"Test again at {safe} mm/min.",
    )
