"""The StallGuard helper window: find the threshold for sensorless homing."""

from imgui_bundle import imgui

from ..actions import (
    stall_apply,
    stall_begin,
    stall_busy,
    stall_close,
    stall_record,
    stall_restore,
    stall_update,
)
from ..stallguard import (
    OUTCOME_TEXT,
    STALL_KEYS,
    StallSearch,
    warnings,
)
from ..state import ctrl, stall
from .widgets import button_width, column_width, em, text_colored_wrapped
from .wizard_common import GREEN, ORANGE, RED, abort_button, bullet


def draw_stallguard():
    stall_update()  # It ends a test when the machine has stopped
    if not stall.open:
        return
    viewport = imgui.get_main_viewport()
    imgui.set_next_window_pos(
        viewport.get_center(), imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5)
    )
    imgui.set_next_window_size(
        imgui.ImVec2(
            min(em(42), viewport.size.x - em(2)), min(em(40), viewport.size.y)
        ),
        imgui.Cond_.appearing,
    )
    visible, stall.open = imgui.begin(
        "StallGuard Helper", stall.open, imgui.WindowFlags_.no_collapse
    )
    if visible:
        _draw_window()
    imgui.end()
    if not stall.open:
        stall_close()  # The X of the window: the old values come back


def _draw_window():
    gap = imgui.get_style().item_spacing.y
    footer_h = em(2.1) * 2 + gap * 2
    imgui.begin_child("stallbody", imgui.ImVec2(0, -footer_h))
    _draw_body()
    imgui.end_child()
    if imgui.button("Close", imgui.ImVec2(-1, em(2.1))):
        stall.open = False
    abort_button()


def _draw_body():
    if _started():
        imgui.text_wrapped(
            "The helper homes one axis with different values. You say what the "
            "carriage did. If you close this window without Use, the old values "
            "come back."
        )
    else:
        imgui.text_wrapped(
            "Sensorless homing stops when the motor stalls at the frame. The "
            "threshold (StallGuard, 0 to 255) says how soon. A higher value stops "
            "sooner. This helper homes one axis again and again with different "
            "values. You say what the carriage did. It finds the good range and "
            "picks the middle."
        )
        bullet("The carriage goes to the frame. Keep your hands away. ABORT stops it.")
        bullet(
            "The fast and the slow threshold get the same value ($200 and $220 for X)."
        )
        bullet("If you close this window without Use, the old values come back.")
    imgui.separator_text("Machine")
    if not ctrl.connected:
        text_colored_wrapped(ORANGE, "Connect to the machine first.")
        return
    if not stall.settings_asked and not stall_busy():
        stall.settings_asked = True
        ctrl.read_settings()
    if STALL_KEYS[stall.axis][0] not in ctrl.settings:
        text_colored_wrapped(
            ORANGE,
            f"The board has no StallGuard setting (${STALL_KEYS[stall.axis][0]}). "
            "This needs grblHAL with TMC2209 drivers. An Arduino Nano has no "
            "sensorless homing.",
        )
        if imgui.button(
            "Read settings", imgui.ImVec2(button_width("Read settings"), 0)
        ):
            ctrl.read_settings()
        return
    text_colored_wrapped(GREEN, f"Connected. State: {ctrl.state}")
    for text in warnings(ctrl.settings, stall.axis):
        text_colored_wrapped(ORANGE, text)
    _draw_axis_choice()
    _draw_phase()  # The buttons come before the list, so they stay in view
    _draw_history()


def _started() -> bool:
    return stall.search is not None and bool(stall.search.history)


def _draw_axis_choice():
    imgui.separator_text("Axis")
    imgui.begin_disabled(_started() or stall.phase == "running")
    for axis in ("X", "Y"):
        if imgui.radio_button(f"{axis}##stallaxis", stall.axis == axis):
            stall.axis = axis
            stall.search = None
            stall.start = int(ctrl.settings.get(STALL_KEYS[axis][0], stall.start))
        imgui.same_line()
    imgui.new_line()
    imgui.end_disabled()
    seek, slow = STALL_KEYS[stall.axis]
    now = ", ".join(
        f"${key} = {ctrl.settings[key]:g}"
        for key in (seek, slow)
        if key in ctrl.settings
    )
    imgui.text(f"In the board now: {now}")


def _draw_history():
    search = stall.search
    if search is None or not search.history:
        return
    imgui.separator_text("Results so far")
    flags = imgui.TableFlags_.borders | imgui.TableFlags_.row_bg
    if imgui.begin_table("stallhistory", 2, flags):
        imgui.table_setup_column("Value", imgui.TableColumnFlags_.width_fixed, em(5))
        imgui.table_setup_column("Result")
        imgui.table_headers_row()
        for value, outcome in search.history:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(str(value))
            imgui.table_next_column()
            imgui.text(OUTCOME_TEXT[outcome])
        imgui.end_table()


def _draw_phase():
    imgui.separator_text("Test")
    if stall.phase == "running":
        imgui.text_wrapped(
            f"The {stall.axis} axis homes at {stall.value}. Watch the carriage. "
            "Wait until it stops."
        )
        return
    if stall.phase == "ask":
        _draw_question()
        return
    if stall.message:
        if stall.phase == "error":
            text_colored_wrapped(RED, stall.message)
        else:
            imgui.text_wrapped(stall.message)
    imgui.begin_disabled(stall_busy())  # No new test while the machine moves
    _draw_next()
    imgui.end_disabled()


def _draw_question():
    imgui.text_wrapped(
        f"Homing at {stall.value} ended with no alarm. What did the carriage do?"
    )
    for outcome in ("strong", "good", "weak"):
        if imgui.button(f"{OUTCOME_TEXT[outcome]}##{outcome}", imgui.ImVec2(-1, 0)):
            stall_record(outcome)
    imgui.text_wrapped(
        "Too high: it stopped before the frame (in the middle of the bed). Too low: "
        "it hit the frame hard, or it ground against the frame (loud)."
    )


def _draw_next():
    """The buttons after a test (or before the first one)."""
    search = stall.search
    if search is None:
        imgui.text("First value to test (0 to 255)")
        imgui.set_next_item_width(-1)
        _, stall.start = imgui.input_int("##stallstart", stall.start, 5, 20)
        stall.start = max(0, min(255, stall.start))
        label = f"Test {stall.start}"
        if imgui.button(label, imgui.ImVec2(-1, 0)):
            stall.search = StallSearch(stall.axis, stall.start)
            stall_begin(stall.start)
        return
    imgui.text_wrapped(search.advice())
    value = search.next_value()
    if search.good and not search.conflict:
        _draw_use(search, value)
    elif value is not None:
        if imgui.button(f"Test {value}", imgui.ImVec2(-1, 0)):
            stall_begin(value)
    elif imgui.button("Start again", imgui.ImVec2(-1, 0)):
        stall_restore()


def _draw_use(search: StallSearch, value: int | None):
    best = search.recommended()
    if stall.applied:
        text_colored_wrapped(
            GREEN,
            f"{stall.axis} uses {best}. The board keeps it when the power is off.",
        )
        _draw_readback()
        other = "Y" if stall.axis == "X" else "X"
        if imgui.button(f"Tune the {other} axis", imgui.ImVec2(-1, 0)):
            stall.restart()
            stall.axis = other
            stall.start = int(ctrl.settings.get(STALL_KEYS[other][0], stall.start))
        return
    half = column_width(2)
    if value is not None and imgui.button(
        f"Test {value} (a better value)", imgui.ImVec2(half, 0)
    ):
        stall_begin(value)
    if value is not None:
        imgui.same_line()
    if imgui.button(f"Use {best}", imgui.ImVec2(half if value is not None else -1, 0)):
        stall_apply(best)
    if value is not None:
        imgui.text_wrapped(
            "More tests find the edges of the good range. This gives a safer value."
        )


def _draw_readback():
    seek, slow = STALL_KEYS[stall.axis]
    for key in (seek, slow):
        if key in ctrl.settings:
            imgui.text(f"${key} = {ctrl.settings[key]:g}")
