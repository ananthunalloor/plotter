"""What the buttons do: jog, tests and the G-code plot."""

import time

from .calibration import Plan, speed_commands
from .calibration_checks import (
    circle_commands,
    circle_room_error,
    square_commands,
    square_room_error,
)
from .constants import CAL_FEED, PEN_DOWN_CMD, PEN_UP_CMD, PEN_Z_FEED
from .gcode import check_bed, scale_feeds
from .stallguard import STALL_KEYS, alarm_outcome, set_commands, trial_commands
from .state import ctrl, stall, ui, wizard


def refresh_ports():
    ui.last_port_scan = time.monotonic()
    ui.ports = ctrl.list_ports()
    if ui.selected_port_idx >= len(ui.ports):
        ui.selected_port_idx = 0


def jog(dx: float, dy: float):
    ctrl.send_line(
        f"$J=G91 X{dx * ui.step_mm:.2f} Y{dy * ui.step_mm:.2f} F{ui.jog_feed}"
    )


def run_square_test():
    s = ui.square_size
    f = ui.jog_feed
    cmds = ["G21", "G90", PEN_UP_CMD, "G4 P0.20", f"G0 X0 Y0 F{f}"]
    if ui.pen_down_test:
        cmds += [PEN_DOWN_CMD, "G4 P0.20"]
    cmds += [
        f"G1 X{s:.2f} Y0 F{f}",
        f"G1 X{s:.2f} Y{s:.2f} F{f}",
        f"G1 X0 Y{s:.2f} F{f}",
        f"G1 X0 Y0 F{f}",
        PEN_UP_CMD,
    ]
    ctrl.log(
        f"Running {s:.0f}mm square test (pen {'DOWN' if ui.pen_down_test else 'UP'})"
    )
    ctrl.send_sequence(cmds)


def run_diagonal_test():
    s = ui.square_size
    f = ui.jog_feed
    cmds = [
        "G21",
        "G90",
        PEN_UP_CMD,
        "G4 P0.20",
        f"G0 X0 Y0 F{f}",
        f"G1 X{s:.2f} Y{s:.2f} F{f}",
        f"G1 X0 Y0 F{f}",
        f"G1 X{s:.2f} Y0 F{f}",
        f"G1 X0 Y{s:.2f} F{f}",
        f"G1 X0 Y0 F{f}",
    ]
    ctrl.log(f"Running {s:.0f}mm CoreXY diagonal test (Motor A / Motor B check)")
    ctrl.send_sequence(cmds)


def run_circle_test():
    """A circle around the pen, with four diameters. The size is the Test size slider."""
    if not ctrl.connected:
        ctrl.log("[WARN] Connect to USB serial first.")
        return
    cx, cy = ctrl.wpos[0], ctrl.wpos[1]
    problem = circle_room_error(cx, cy, ui.square_size)
    if problem:
        ctrl.log(f"[WARN] {problem}")
        return
    ctrl.log(f"Running {ui.square_size:.0f}mm circle test around X{cx:.1f} Y{cy:.1f}")
    ctrl.send_sequence(circle_commands(cx, cy, ui.square_size, ui.jog_feed), quiet=True)


def start_gcode_plot():
    if not ctrl.connected:
        ctrl.log("[WARN] Connect to USB serial first.")
        return
    if not ui.gcode.commands:
        ctrl.log("[WARN] Load a .gcode file first.")
        return
    if ctrl.streaming:
        ctrl.log("[WARN] Already plotting.")
        return
    if ctrl.state.startswith("Alarm"):
        ctrl.log(
            "[ERROR] The machine is in alarm. Click Home ($H) or Unlock ($X) first."
        )
        return
    g = ui.gcode
    problem = check_bed(g, (ctrl.wco[0], ctrl.wco[1]), margins=ui.margins())
    if problem and not ui.force_plot:
        ctrl.log(
            f'[ERROR] {problem} The plot did not start. Tick "Plot anyway" to start it.'
        )
        return
    commands = scale_feeds(g.commands, ui.draw_speed, ui.max_draw_feed)
    ctrl.begin_job(len(commands))
    ctrl.log(f"Starting G-Code plot: {g.name} ({ctrl.stream_total} lines)")
    if ui.draw_speed != 100 or ui.max_draw_feed > 0:
        limit = f", limit {ui.max_draw_feed} mm/min" if ui.max_draw_feed > 0 else ""
        ctrl.log(f"Draw speed: {ui.draw_speed} % of the speed in the file{limit}.")
    # Known start state: mm, absolute, pen up. An earlier G91 or G20 cannot spoil the plot.
    for cmd in ("G21", "G90", PEN_UP_CMD):
        ctrl.send_line(cmd, quiet=True)
    for index, (cmd, number) in enumerate(zip(commands, g.line_numbers), 1):
        ctrl.send_line(cmd, quiet=True, tag=("plot", index, number))
    ctrl.send_line(PEN_UP_CMD, quiet=True, tag=("end",))


def wizard_move(axis: str, distance: float, remember: bool = False):
    """One test move of the calibration wizard. remember: keep the distance for the result."""
    if not ctrl.connected:
        ctrl.log("[WARN] Not connected.")
        return
    feed = PEN_Z_FEED if axis == "Z" else CAL_FEED
    if remember:
        wizard.commanded[axis] = abs(distance)
        wizard.measured.setdefault(axis, abs(distance))
    wizard.busy_until = time.monotonic() + 0.8
    ctrl.send_line(f"$J=G91 {axis}{distance:.2f} F{feed}")


def apply_calibration(plan: Plan):
    """Send the new steps per mm to the board. Then read the settings back."""
    if not plan.commands:
        return
    ctrl.log("Calibration: " + ", ".join(plan.commands))
    ctrl.send_sequence(plan.commands)
    ctrl.read_settings()
    wizard.applied_plan = plan


def wizard_speed_test(feed: int):
    """The speed test of the calibration wizard: go round a rectangle at this feed."""
    if not ctrl.connected:
        ctrl.log("[WARN] Not connected.")
        return
    wizard.speed_ran = True
    wizard.speed_drift = None
    wizard.busy_until = time.monotonic() + 0.8
    ctrl.log(f"Speed test at {feed} mm/min.")
    ctrl.send_sequence(speed_commands(feed), quiet=True)


def wizard_square_test(size: tuple[int, int], feed: int = CAL_FEED):
    """The squareness test of the wizard: a rectangle with both diagonals."""
    if not ctrl.connected:
        ctrl.log("[WARN] Not connected.")
        return
    a, b = size
    x, y = ctrl.wpos[0], ctrl.wpos[1]
    problem = square_room_error(x, y, a, b)
    if problem:
        ctrl.log(f"[WARN] {problem}")
        return
    wizard.reset_square()
    wizard.square_drawn = size
    wizard.busy_until = time.monotonic() + 0.8
    ctrl.log(f"Squareness test: {a} x {b} mm from X{x:.1f} Y{y:.1f}.")
    ctrl.send_sequence(square_commands(x, y, a, b, feed), quiet=True)


def wizard_circle_test(diameter: int, feed: int):
    """The circle test of the wizard: a circle around the pen with four diameters."""
    if not ctrl.connected:
        ctrl.log("[WARN] Not connected.")
        return
    cx, cy = ctrl.wpos[0], ctrl.wpos[1]
    problem = circle_room_error(cx, cy, diameter)
    if problem:
        ctrl.log(f"[WARN] {problem}")
        return
    wizard.reset_circle()
    wizard.circle_drawn = diameter
    wizard.busy_until = time.monotonic() + 0.8
    ctrl.log(f"Circle test: {diameter} mm at {feed} mm/min around X{cx:.1f} Y{cy:.1f}.")
    ctrl.send_sequence(circle_commands(cx, cy, diameter, feed), quiet=True)


# ---------------------------------------------------------------------------
# StallGuard helper
# ---------------------------------------------------------------------------
def stall_busy() -> bool:
    """True while the machine homes or a line is waiting."""
    return (
        bool(ctrl.tx_queue)
        or ctrl.state.startswith(("Home", "Run", "Jog", "Hold"))
        or time.monotonic() < stall.busy_until
    )


def stall_begin(value: int):
    """Set the thresholds of the axis to this value and home the axis."""
    if not ctrl.connected:
        ctrl.log("[WARN] Not connected.")
        return
    axis = stall.axis
    keys = STALL_KEYS[axis]
    if not stall.original:  # What the board has now. It comes back if the user cancels.
        stall.original = {k: ctrl.settings[k] for k in keys if k in ctrl.settings}
    stall.value = value
    stall.phase = "running"
    stall.message = ""
    stall.alarm_before = ctrl.alarm_count
    stall.generation = ctrl.generation
    stall.busy_until = time.monotonic() + 0.8
    cmds = trial_commands(axis, value, ctrl.state.startswith("Alarm"))
    stall.target = ctrl.lines_done + len(cmds)
    ctrl.log(f"StallGuard test: {axis} at {value}. The carriage homes now.")
    ctrl.send_sequence(cmds)


def stall_update():
    """Call it on each frame. It ends a test when the machine has stopped."""
    if stall.phase != "running" or stall_busy():
        return
    if ctrl.ack_error:
        stall.phase = "error"
        stall.message = (
            f"The board refused a line ({ctrl.ack_error}). The value was not tested."
        )
    elif ctrl.alarm_count != stall.alarm_before:
        outcome = alarm_outcome(ctrl.alarm_code)
        if outcome and stall.search is not None:
            stall_record(outcome, f"{ctrl.alarm} " if ctrl.alarm else "")
        else:
            stall.phase = "error"
            stall.message = (
                f"{ctrl.alarm} The helper cannot tell if the value is too low or too "
                "high. Fix the cause, then test again."
            )
    elif ctrl.generation != stall.generation:
        stall.phase = "error"  # ABORT cleared the queue
        stall.message = "The test was stopped. Test the value again."
    elif ctrl.lines_done >= stall.target:
        # Every line has its "ok", and the homing line gets it only when homing ends.
        stall.phase = "ask"  # No alarm. The user says where the carriage stopped.


def stall_record(outcome: str, prefix: str = ""):
    """Save what the test showed. The next value comes from the search."""
    if stall.search is None:
        return
    stall.search.record(stall.value, outcome)
    stall.phase = "idle"
    stall.message = f"{prefix}{stall.value}: {outcome_word(outcome)}."
    ctrl.log(f"StallGuard: {stall.axis} {stall.value} was {outcome}.")


def outcome_word(outcome: str) -> str:
    return {"weak": "too low", "good": "good", "strong": "too high"}[outcome]


def stall_apply(value: int):
    """Keep this value (fast and slow threshold). Then read the settings back."""
    ctrl.log(f"StallGuard: {stall.axis} threshold {value}.")
    ctrl.send_sequence(set_commands(stall.axis, value))
    ctrl.read_settings()
    stall.applied = True


def stall_restore():
    """Put the settings back that the board had before the tests. Then start again."""
    if stall.original and ctrl.connected:
        cmds = [f"${key}={value:g}" for key, value in sorted(stall.original.items())]
        ctrl.log("StallGuard: the old values go back: " + ", ".join(cmds))
        ctrl.send_sequence(cmds)
        ctrl.read_settings()
    stall.original = {}
    stall.search = None
    stall.phase = "idle"
    stall.message = ""


def stall_close():
    """The window closes. Tests that were not kept are undone."""
    stall.open = False
    if stall.search is not None and stall.search.history and not stall.applied:
        stall_restore()
    stall.restart()
