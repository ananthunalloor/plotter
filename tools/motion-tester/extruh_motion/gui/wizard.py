"""The calibration wizard: directions, steps per mm of X, Y and the pen lift, speed."""

import time

from imgui_bundle import imgui

from ..actions import apply_calibration, wizard_move, wizard_speed_test
from ..calibration import (
    SETTING_KEYS,
    Plan,
    build_plan,
    correction,
    pen_up_error,
    room_error,
    speed_seconds,
    speed_verdict,
)
from ..constants import (
    CAL_DIR_MM,
    CAL_DISTANCES,
    CAL_SPEED_LOOPS,
    CAL_SPEED_X,
    CAL_SPEED_Y,
    CAL_Z_MM,
)
from ..state import ctrl, ui, wizard
from ..util import format_duration
from .widgets import button_width, column_width, em, text_colored_wrapped

ORANGE = imgui.ImVec4(0.96, 0.68, 0.20, 1.0)
GREEN = imgui.ImVec4(0.25, 0.85, 0.48, 1.0)
RED = imgui.ImVec4(0.92, 0.35, 0.35, 1.0)
AXIS_INDEX = {"X": 0, "Y": 1, "Z": 2}


def draw_wizard():
    if not wizard.open:
        return
    viewport = imgui.get_main_viewport()
    imgui.set_next_window_pos(
        viewport.get_center(), imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5)
    )
    imgui.set_next_window_size(
        imgui.ImVec2(
            min(em(42), viewport.size.x - em(2)), min(em(34), viewport.size.y)
        ),
        imgui.Cond_.appearing,
    )
    visible, wizard.open = imgui.begin(
        "Calibration Wizard", wizard.open, imgui.WindowFlags_.no_collapse
    )
    if visible:
        _draw_window()
    imgui.end()


def _steps() -> list[str]:
    names = ["Start", "Directions", "Measure X", "Measure Y"]
    if ctrl.pen_stepper:
        names.append("Pen lift")
    return names + ["Speed", "Result"]


def _busy() -> bool:
    return (
        ctrl.streaming
        or bool(ctrl.tx_queue)
        or ctrl.state.startswith(("Run", "Jog", "Hold"))
        or time.monotonic() < wizard.busy_until
    )


def _not_ready() -> str | None:
    """Why the machine cannot move now, or None."""
    if not ctrl.connected:
        return "Connect to the machine first."
    if ctrl.state.startswith("Alarm"):
        return "The machine is in alarm. Click Home ($H) or Unlock ($X) first."
    return None


def _measure_error(axis: str) -> str | None:
    """None if the typed distance is good."""
    if axis not in wizard.commanded:
        return "Click Move first."
    try:
        correction(wizard.commanded[axis], wizard.measured.get(axis, 0.0))
    except ValueError as err:
        return str(err)
    return None


def _can_next(name: str) -> bool:
    if name == "Start":
        return _not_ready() is None
    if name == "Directions":
        return len(wizard.direction_ok) == 2
    if name.startswith("Measure"):
        return _measure_error(name[-1]) is None and not _busy()
    if name == "Pen lift":
        return _measure_error("Z") is None and not _busy()
    if name == "Speed":
        return not _busy()  # The test is not needed. The user may skip it.
    return True


def _draw_window():
    names = _steps()
    wizard.step = min(wizard.step, len(names) - 1)
    name = names[wizard.step]
    gap = imgui.get_style().item_spacing.y
    footer_h = em(2.1) * 2 + gap * 3

    imgui.text_colored(GREEN, f"Step {wizard.step + 1} of {len(names)}: {name}")
    imgui.separator()
    imgui.begin_child("wizbody", imgui.ImVec2(0, -footer_h))
    {
        "Start": _draw_start,
        "Directions": _draw_directions,
        "Measure X": lambda: _draw_measure("X"),
        "Measure Y": lambda: _draw_measure("Y"),
        "Pen lift": _draw_pen_lift,
        "Speed": _draw_speed,
        "Result": _draw_result,
    }[name]()
    imgui.end_child()

    half = column_width(2)
    height = em(2.1)
    imgui.begin_disabled(wizard.step == 0 or _busy())
    if imgui.button("< Back", imgui.ImVec2(half, height)):
        wizard.step -= 1
    imgui.end_disabled()
    imgui.same_line()
    last = wizard.step == len(names) - 1
    imgui.begin_disabled(not _can_next(name))
    if imgui.button("Close" if last else "Next >", imgui.ImVec2(half, height)):
        if last:
            wizard.open = False
        else:
            wizard.step += 1
    imgui.end_disabled()

    # The wizard moves the machine, so ABORT is always here.
    imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.72, 0.14, 0.14, 1.0))
    imgui.push_style_color(
        imgui.Col_.button_hovered, imgui.ImVec4(0.88, 0.20, 0.20, 1.0)
    )
    if imgui.button("ABORT", imgui.ImVec2(-1, height)):
        ctrl.emergency_abort()
    imgui.pop_style_color(2)


def _bullet(text: str):
    imgui.bullet()
    imgui.text_wrapped(text)


def _move_button(label: str, axis: str, distance: float, remember: bool = False):
    """A test move. It is off while the machine moves or when it cannot move."""
    reason = _not_ready()
    imgui.begin_disabled(_busy() or reason is not None)
    if imgui.button(label, imgui.ImVec2(button_width(label), 0)):
        wizard_move(axis, distance, remember)
    imgui.end_disabled()
    if reason:
        text_colored_wrapped(ORANGE, reason)


def _draw_start():
    imgui.text_wrapped(
        "This wizard measures how far the machine really moves. Then it corrects "
        "the steps per mm."
    )
    _bullet("Take the pen out of the holder.")
    _bullet("You need a ruler or calipers.")
    _bullet("Keep 250 mm free on X and Y. The machine moves. ABORT stops it.")
    imgui.separator_text("Machine")
    reason = _not_ready()
    if reason:
        text_colored_wrapped(ORANGE, reason)
        return
    text_colored_wrapped(GREEN, f"Connected. State: {ctrl.state}")
    if not wizard.settings_asked and not _busy():
        wizard.settings_asked = True
        ctrl.read_settings()
    imgui.separator_text("Steps per mm in the board")
    if ctrl.settings:
        for axis, key in SETTING_KEYS.items():
            if key in ctrl.settings:
                imgui.text(f"${key} ({axis}) = {ctrl.settings[key]:g}")
    else:
        imgui.text_wrapped("No settings yet. An Arduino Nano has none.")
    if imgui.button("Read settings", imgui.ImVec2(button_width("Read settings"), 0)):
        ctrl.read_settings()


def _draw_directions():
    imgui.text_wrapped("Check the direction of each axis. Watch the pen.")
    checks = (
        ("X", "Did the pen move to the RIGHT?"),
        ("Y", "Did the pen move to the BACK (away from you)?"),
    )
    for axis, question in checks:
        imgui.separator_text(f"{axis}+")
        _move_button(f"Move {axis}+ {CAL_DIR_MM:g} mm", axis, CAL_DIR_MM)
        imgui.text_wrapped(question)
        half = column_width(2)
        for answer, label in ((True, "Yes"), (False, "No")):
            if imgui.button(f"{label}##{axis}", imgui.ImVec2(half, 0)):
                wizard.direction_ok[axis] = answer
            imgui.same_line()
        imgui.new_line()
        if wizard.direction_ok.get(axis) is True:
            imgui.text_colored(GREEN, f"{axis} is right.")
        elif wizard.direction_ok.get(axis) is False:
            text_colored_wrapped(
                RED,
                f"{axis} is wrong. A motor turns the wrong way. Switch the power off "
                "and turn the plug of one motor around. Then move again and answer.",
            )
    if wizard.direction_ok and not all(wizard.direction_ok.values()):
        text_colored_wrapped(
            ORANGE, "Fix the direction first. A wrong direction gives bad numbers."
        )


def _draw_measure(axis: str):
    imgui.text_wrapped(
        f"Put a ruler along {axis}. Mark where the pen is now (tape or a mark). "
        "Then click Move."
    )
    moved = axis in wizard.commanded
    if not moved:
        imgui.text("Test distance (mm)")
        for dist in CAL_DISTANCES:
            if imgui.radio_button(f"{dist}##dist{axis}", wizard.distance == dist):
                wizard.distance = float(dist)
            imgui.same_line()
        imgui.new_line()
        imgui.text_wrapped("A longer distance gives a better result.")
    dist = wizard.commanded.get(axis, wizard.distance)
    problem = None if moved else room_error(axis, ctrl.wpos[AXIS_INDEX[axis]], dist)
    if problem:
        text_colored_wrapped(ORANGE, problem)
    imgui.begin_disabled(moved or problem is not None)
    _move_button(f"Move {axis}+ {dist:g} mm", axis, dist, remember=True)
    imgui.end_disabled()
    if moved:
        _draw_typed_distance(axis, f"Move {axis} back {dist:g} mm", -dist)


def _draw_pen_lift():
    imgui.text_wrapped(
        "Take the pen out. Put a ruler next to the pen holder and mark the holder. "
        "The holder must be up now. Then click Move."
    )
    moved = "Z" in wizard.commanded
    problem = None if moved else pen_up_error(ctrl.wpos[2])
    if problem:
        text_colored_wrapped(ORANGE, problem)
    imgui.begin_disabled(moved or problem is not None)
    _move_button(f"Move Z down {CAL_Z_MM:g} mm", "Z", -CAL_Z_MM, remember=True)
    imgui.end_disabled()
    if moved:
        _draw_typed_distance("Z", f"Move Z up {CAL_Z_MM:g} mm", CAL_Z_MM)


def _speed_room_problem() -> str | None:
    """Both sides of the rectangle must stay on the bed."""
    for axis, side in (("X", CAL_SPEED_X), ("Y", CAL_SPEED_Y)):
        problem = room_error(axis, ctrl.wpos[AXIS_INDEX[axis]], side)
        if problem:
            return problem
    return None


def _draw_speed():
    imgui.text_wrapped(
        f"This test finds a safe draw speed. The pen goes round a rectangle of "
        f"{CAL_SPEED_X:g} x {CAL_SPEED_Y:g} mm, {CAL_SPEED_LOOPS} times, and must end "
        "at the start. If the motors lose steps, it ends away from the start. "
        "You can skip this step."
    )
    imgui.text_wrapped(
        "Put the pen on a mark (tape). Do not move it by hand during the test."
    )
    imgui.begin_disabled(wizard.speed_ran)
    imgui.text("Test speed (mm/min)")
    imgui.set_next_item_width(-1)
    _, wizard.speed_feed = imgui.input_int("##speedfeed", wizard.speed_feed, 100, 500)
    imgui.end_disabled()
    wizard.speed_feed = max(300, min(20000, wizard.speed_feed))
    limit = min(ctrl.settings.get(110, 1e9), ctrl.settings.get(111, 1e9))
    if wizard.speed_feed > limit:
        text_colored_wrapped(
            ORANGE,
            f"The board limits X and Y to {limit:g} mm/min ($110, $111). "
            "A higher test speed does not test more.",
        )
    if not wizard.speed_ran:
        problem = _speed_room_problem()
        if problem:
            text_colored_wrapped(ORANGE, problem)
        imgui.text(
            f"The test takes about {format_duration(speed_seconds(wizard.speed_feed))}."
        )
        reason = _not_ready()
        imgui.begin_disabled(_busy() or reason is not None or problem is not None)
        label = f"Run test at {wizard.speed_feed} mm/min"
        if imgui.button(label, imgui.ImVec2(button_width(label), 0)):
            wizard_speed_test(wizard.speed_feed)
        imgui.end_disabled()
        if reason:
            text_colored_wrapped(ORANGE, reason)
        return
    _draw_speed_result()


def _draw_speed_result():
    imgui.separator_text("Result")
    if _busy():
        imgui.text_wrapped("The pen moves. Wait until it stops.")
        return
    imgui.text_wrapped("How far is the pen from the start mark now? (mm)")
    imgui.set_next_item_width(-1)
    changed, value = imgui.input_float(
        "##speeddrift", wizard.speed_drift or 0.0, 0.1, 1.0, "%.2f mm"
    )
    if changed:
        wizard.speed_drift = value
    if imgui.button("The pen is on the mark", imgui.ImVec2(-1, 0)):
        wizard.speed_drift = 0.0
    if wizard.speed_drift is None:  # The user must say it. ABORT leaves no result.
        return
    try:
        result = speed_verdict(wizard.speed_feed, wizard.speed_drift)
    except ValueError as err:
        text_colored_wrapped(RED, str(err))
        return
    text_colored_wrapped(GREEN if result.ok else ORANGE, result.text)
    if result.ok:
        label = f"Use {result.feed} mm/min as the speed limit"
        if imgui.button(label, imgui.ImVec2(-1, 0)):
            ui.max_draw_feed = result.feed
            wizard.speed_saved = result.feed
            ctrl.log(f"[OK] Speed limit for plots: {result.feed} mm/min.")
    elif imgui.button(f"Test again at {result.feed} mm/min", imgui.ImVec2(-1, 0)):
        wizard.speed_feed = result.feed
        wizard.speed_ran = False
        wizard.speed_drift = None
    if wizard.speed_saved is not None:
        imgui.text_colored(
            GREEN, f"Speed limit is {wizard.speed_saved} mm/min. Plots use it."
        )


def _draw_typed_distance(axis: str, back_label: str, back_distance: float):
    """The user types the distance from the ruler. The error shows at once."""
    commanded = wizard.commanded[axis]
    imgui.separator_text("Measure")
    imgui.text_wrapped("How far did the pen move? Measure from the mark (mm).")
    imgui.set_next_item_width(-1)
    _, wizard.measured[axis] = imgui.input_float(
        f"##measured{axis}", wizard.measured[axis], 0.1, 1.0, "%.2f mm"
    )
    err = _measure_error(axis)
    if err:
        text_colored_wrapped(RED, err)
    else:
        percent = (wizard.measured[axis] - commanded) / commanded * 100.0
        imgui.text(f"Commanded {commanded:g} mm. Difference: {percent:+.2f} %")
    _move_button(back_label, axis, back_distance)


def _plan() -> tuple[Plan | None, str]:
    try:
        return build_plan(ctrl.settings, wizard.commanded, wizard.measured), ""
    except ValueError as err:
        return None, str(err)


def _draw_result():
    plan = wizard.applied_plan
    if plan is None:
        plan, error = _plan()
        if plan is None:
            text_colored_wrapped(RED, error)
            return
    _draw_table(plan)
    for note in plan.notes:
        text_colored_wrapped(ORANGE, note)
    if wizard.speed_saved is not None:
        imgui.text_colored(
            GREEN, f"Speed limit for plots: {wizard.speed_saved} mm/min."
        )

    if wizard.applied_plan is not None:
        text_colored_wrapped(
            GREEN, "Sent. grblHAL keeps the settings when the power is off."
        )
        _draw_readback(plan)
        if imgui.button("Measure again", imgui.ImVec2(-1, 0)):
            wizard.step = 2
            wizard.commanded.clear()
            wizard.measured.clear()
            wizard.applied_plan = None
        return
    if plan.commands:
        label = "Apply: " + ", ".join(plan.commands)
        imgui.begin_disabled(_busy() or _not_ready() is not None)
        if imgui.button(label, imgui.ImVec2(-1, 0)):
            apply_calibration(plan)
        imgui.end_disabled()


def _draw_table(plan: Plan):
    flags = imgui.TableFlags_.borders | imgui.TableFlags_.row_bg
    if not imgui.begin_table("calresult", 5, flags):
        return
    for title in ("Axis", "Moved", "Measured", "Error", "Steps per mm"):
        imgui.table_setup_column(title)
    imgui.table_headers_row()
    for row in plan.rows:
        imgui.table_next_row()
        imgui.table_next_column()
        imgui.text(row.axis)
        imgui.table_next_column()
        imgui.text(f"{row.commanded:g} mm")
        imgui.table_next_column()
        imgui.text(f"{row.measured:g} mm")
        imgui.table_next_column()
        imgui.text(f"{row.error_percent:+.2f} %")
        imgui.table_next_column()
        if row.old is not None and row.new is not None:
            imgui.text(f"{row.old:g} > {row.new:.3f}")
        else:
            imgui.text(f"x {row.factor:.4f}")
    imgui.end_table()


def _draw_readback(plan: Plan):
    """After Apply: what the board says now."""
    for cmd in plan.commands:
        key, want = cmd[1:].split("=")
        got = ctrl.settings.get(int(key))
        if got is None:
            imgui.text(f"${key}: waiting for the board...")
        elif abs(got - float(want)) < 0.01:
            imgui.text_colored(GREEN, f"${key} = {got:g} (the board has it)")
        else:
            text_colored_wrapped(
                ORANGE, f"${key} = {got:g}, not {want}. The board did not take it."
            )
