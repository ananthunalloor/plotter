"""What the buttons do: jog, tests and the G-code plot."""

import time

from .constants import CAL_FEED, PEN_DOWN_CMD, PEN_UP_CMD, PEN_Z_FEED
from .calibration import Plan, speed_commands
from .gcode import check_bed, scale_feeds
from .state import ctrl, ui, wizard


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
