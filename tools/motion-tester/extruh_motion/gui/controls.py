"""The left panel: jog, pen, machine buttons, tests and the safety row."""

from imgui_bundle import imgui

from ..actions import jog, run_circle_test, run_diagonal_test, run_square_test
from ..constants import PEN_DOWN_CMD, PEN_UP_CMD, PEN_Z_FEED, PEN_Z_STEP
from ..state import ctrl, stall, ui, wizard
from .widgets import column_width, em


def draw_control_panel():
    busy = ctrl.streaming  # No manual motion during a plot

    imgui.separator_text("Manual Jog")
    imgui.begin_disabled(busy)
    step_w = column_width(4)
    for idx, step in enumerate((1.0, 10.0, 50.0, 100.0)):
        if idx > 0:
            imgui.same_line()
        active = ui.step_mm == step
        if active:
            imgui.push_style_color(
                imgui.Col_.button, imgui.ImVec4(0.16, 0.52, 0.70, 1.0)
            )
        if imgui.button(f"{step:.0f} mm", imgui.ImVec2(step_w, 0)):
            ui.step_mm = step
        if active:
            imgui.pop_style_color()

    imgui.text("Feed (mm/min)")
    imgui.set_next_item_width(-1)
    _, ui.jog_feed = imgui.slider_int("##feed", ui.jog_feed, 500, 4500)

    gap = imgui.get_style().item_spacing.x
    pad = imgui.ImVec2(min(column_width(3), em(6.5)), em(1.9))
    left = imgui.get_cursor_pos_x() + max(
        0.0, (column_width(1) - (pad.x * 3 + gap * 2)) * 0.5
    )
    imgui.set_cursor_pos_x(left + pad.x + gap)
    if imgui.button("Y+", pad):
        jog(0, 1)
    imgui.set_cursor_pos_x(left)
    if imgui.button("X-", pad):
        jog(-1, 0)
    imgui.same_line()
    if imgui.button("0, 0", pad):
        ctrl.send_sequence(["G90", f"G0 X0 Y0 F{ui.jog_feed}"])
    imgui.same_line()
    if imgui.button("X+", pad):
        jog(1, 0)
    imgui.set_cursor_pos_x(left + pad.x + gap)
    if imgui.button("Y-", pad):
        jog(0, -1)
    imgui.end_disabled()

    imgui.separator_text("Pen Lift & Machine")
    imgui.begin_disabled(busy)
    draw_pen_lift_controls()
    third = column_width(3)
    if imgui.button("Home ($H)", imgui.ImVec2(third, 0)):
        ctrl.send_line("$H")
    imgui.same_line()
    if imgui.button("Unlock ($X)", imgui.ImVec2(third, 0)):
        ctrl.send_line("$X")
    imgui.same_line()
    if imgui.button("Set Origin", imgui.ImVec2(third, 0)):
        ctrl.send_line("G92 X0 Y0")
    imgui.end_disabled()

    draw_test_controls()


def draw_pen_lift_controls():
    """Pen up and down. A stepper pen lift (Z axis) has a depth and Z buttons too."""
    half = column_width(2)
    imgui.align_text_to_frame_padding()
    imgui.text("Pen lift")
    imgui.same_line()
    imgui.set_next_item_width(-1)
    kinds = ("Servo (M3 S...)", "Stepper (Z / 28BYJ-48)")
    if imgui.begin_combo("##penlift", kinds[ctrl.pen_stepper]):
        for idx, name in enumerate(kinds):
            if imgui.selectable(name, ctrl.pen_stepper == bool(idx))[0]:
                ctrl.pen_stepper = bool(idx)
        imgui.end_combo()

    if ctrl.pen_stepper:
        up_label, down_label = "Pen Up (Z0)", f"Pen Down (Z{ctrl.pen_z_down:g})"
    else:
        up_label, down_label = "Pen Up (M3 S120)", "Pen Down (M3 S40)"
    if imgui.button(up_label, imgui.ImVec2(half, 0)):
        ctrl.send_line(PEN_UP_CMD)
    imgui.same_line()
    if imgui.button(down_label, imgui.ImVec2(half, 0)):
        ctrl.send_line(PEN_DOWN_CMD)

    if not ctrl.pen_stepper:
        return
    imgui.text("Pen-down Z (mm)")
    imgui.set_next_item_width(-1)
    _, ctrl.pen_z_down = imgui.slider_float(
        "##penz", ctrl.pen_z_down, -10.0, -0.5, "%.1f mm"
    )
    third = column_width(3)
    if imgui.button(f"Z- {PEN_Z_STEP:g}", imgui.ImVec2(third, 0)):
        ctrl.send_line(f"$J=G91 Z{-PEN_Z_STEP:.2f} F{PEN_Z_FEED}")
    imgui.same_line()
    if imgui.button(f"Z+ {PEN_Z_STEP:g}", imgui.ImVec2(third, 0)):
        ctrl.send_line(f"$J=G91 Z{PEN_Z_STEP:.2f} F{PEN_Z_FEED}")
    imgui.same_line()
    if imgui.button("Set Z0", imgui.ImVec2(third, 0)):
        ctrl.send_line("G92 Z0")  # The pen is up here
    imgui.text_wrapped(
        "Lift the pen with Z+, then click Set Z0. Pen down goes below it."
    )


def draw_safety_row():
    """Pause, resume and abort. Always visible, also during a plot."""
    third = column_width(3)
    if imgui.button("Pause (!)", imgui.ImVec2(third, em(2.1))):
        ctrl.send_realtime(b"!", "Feed Hold (!)")
    imgui.same_line()
    if imgui.button("Resume (~)", imgui.ImVec2(third, em(2.1))):
        ctrl.resume()  # Ends a pen-change wait, or sends ~
    imgui.same_line()
    imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.72, 0.14, 0.14, 1.0))
    imgui.push_style_color(
        imgui.Col_.button_hovered, imgui.ImVec4(0.88, 0.20, 0.20, 1.0)
    )
    if imgui.button("ABORT", imgui.ImVec2(third, em(2.1))):
        ctrl.emergency_abort()
    imgui.pop_style_color(2)


def draw_test_controls():
    busy = ctrl.streaming
    imgui.separator_text("Quick Calibration Tests")
    imgui.begin_disabled(busy)
    imgui.text("Test size (mm)")
    imgui.set_next_item_width(-1)
    _, ui.square_size = imgui.slider_float(
        "##size", ui.square_size, 10.0, 200.0, "%.0f mm"
    )
    _, ui.pen_down_test = imgui.checkbox(
        "Lower pen during square test", ui.pen_down_test
    )
    half = column_width(2)
    if imgui.button("Run Square Test", imgui.ImVec2(half, 0)):
        run_square_test()
    imgui.same_line()
    if imgui.button("Run Circle Test", imgui.ImVec2(half, 0)):
        run_circle_test()
    if imgui.button("CoreXY Diagonal Test", imgui.ImVec2(-1, 0)):
        run_diagonal_test()
    if imgui.button("Calibration Wizard...", imgui.ImVec2(-1, 0)):
        wizard.restart()
        wizard.open = True
    if imgui.button("StallGuard Helper...", imgui.ImVec2(-1, 0)):
        stall.restart()
        stall.open = True
    imgui.end_disabled()
