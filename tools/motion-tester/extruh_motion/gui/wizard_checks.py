"""Wizard steps that draw on paper: the squareness check and the circle test."""

import math

from imgui_bundle import imgui

from ..actions import wizard_circle_test, wizard_square_test
from ..calibration_checks import (
    circle_check,
    circle_room_error,
    square_check,
    square_room_error,
)
from ..constants import CAL_CIRCLE_SIZES, CAL_SQUARE_SIZES
from ..state import ctrl, wizard
from .widgets import button_width, text_colored_wrapped
from .wizard_common import (
    GREEN,
    LEVEL_COLORS,
    ORANGE,
    RED,
    bullet,
    busy,
    mm_rows,
    not_ready,
    typed_mm,
)


def draw_squareness():
    drawn = wizard.square_drawn
    if drawn is None:
        imgui.text_wrapped(
            "This step checks that X and Y are at 90 degrees. The pen draws a "
            "rectangle with both diagonals. You measure the two diagonals. If they "
            "are not equal, the machine is not square."
        )
        bullet("Put paper on the bed. Put the pen in the holder.")
        bullet(
            "The pen is the front left corner of the rectangle. It goes right and back."
        )
        bullet("You can skip this step.")
        _draw_square_start()
        return
    if busy():
        imgui.text_wrapped("The pen draws. Wait until it stops.")
        return
    _draw_square_measure(drawn)


def _draw_square_start():
    imgui.separator_text("Rectangle")
    imgui.text("Size X x Y (mm)")
    for size in CAL_SQUARE_SIZES:
        if imgui.radio_button(
            f"{size[0]} x {size[1]}##square", wizard.square_size == size
        ):
            wizard.square_size = size
        imgui.same_line()
    imgui.new_line()
    imgui.text_wrapped("A bigger rectangle gives a better result.")
    problem = square_room_error(ctrl.wpos[0], ctrl.wpos[1], *wizard.square_size)
    if problem:
        text_colored_wrapped(ORANGE, problem)
    reason = not_ready()
    imgui.begin_disabled(busy() or reason is not None or problem is not None)
    label = "Draw the rectangle"
    if imgui.button(label, imgui.ImVec2(button_width(label), 0)):
        wizard_square_test(wizard.square_size)
    imgui.end_disabled()
    if reason:
        text_colored_wrapped(ORANGE, reason)


def _draw_square_measure(drawn: tuple[int, int]):
    a, b = drawn
    imgui.separator_text("Measure")
    imgui.text_wrapped(
        f"Measure both diagonals from corner to corner. Each is about "
        f"{math.hypot(a, b):.0f} mm."
    )
    wizard.diag1 = typed_mm(
        "Diagonal 1: front left corner to back right corner", "diag1", wizard.diag1
    )
    wizard.diag2 = typed_mm(
        "Diagonal 2: front right corner to back left corner", "diag2", wizard.diag2
    )
    if wizard.diag1 > 0 and wizard.diag2 > 0:
        try:
            result = square_check(a, b, wizard.diag1, wizard.diag2)
        except ValueError as err:
            text_colored_wrapped(RED, str(err))
        else:
            text_colored_wrapped(LEVEL_COLORS[result.level], result.text)
    else:
        imgui.text_wrapped("Type both diagonals to see the result.")
    if imgui.button("Draw again", imgui.ImVec2(button_width("Draw again"), 0)):
        wizard.reset_square()


def draw_circle():
    drawn = wizard.circle_drawn
    if drawn is None:
        imgui.text_wrapped(
            "The pen draws a circle with four lines through its centre. You measure "
            "the four lines. They show the size of X and Y, and if the axes are "
            "square. Look at the circle too: small flat spots or steps where X or Y "
            "turns round (at the four lines) show play in the belts."
        )
        bullet(
            "Put the pen in the holder, on paper, at the middle of the bed. The pen "
            "is the centre of the circle."
        )
        bullet("You can skip this step.")
        _draw_circle_start()
        return
    if busy():
        imgui.text_wrapped("The pen draws. Wait until it stops.")
        return
    _draw_circle_measure(drawn)


def _draw_circle_start():
    imgui.separator_text("Circle")
    imgui.text("Diameter (mm)")
    for size in CAL_CIRCLE_SIZES:
        if imgui.radio_button(f"{size}##circle", wizard.circle_d == size):
            wizard.circle_d = size
        imgui.same_line()
    imgui.new_line()
    imgui.text("Speed (mm/min)")
    imgui.set_next_item_width(-1)
    _, wizard.circle_feed = imgui.input_int(
        "##circlefeed", wizard.circle_feed, 100, 500
    )
    wizard.circle_feed = max(300, min(20000, wizard.circle_feed))
    problem = circle_room_error(ctrl.wpos[0], ctrl.wpos[1], wizard.circle_d)
    if problem:
        text_colored_wrapped(ORANGE, problem)
    reason = not_ready()
    imgui.begin_disabled(busy() or reason is not None or problem is not None)
    label = "Draw the circle"
    if imgui.button(label, imgui.ImVec2(button_width(label), 0)):
        wizard_circle_test(wizard.circle_d, wizard.circle_feed)
    imgui.end_disabled()
    if reason:
        text_colored_wrapped(ORANGE, reason)


def _draw_circle_measure(drawn: int):
    imgui.separator_text("Measure")
    imgui.text_wrapped(
        f"Measure each line from circle to circle. Each is about {drawn:g} mm. "
        "The last three are optional. 0 means: not measured."
    )
    (
        wizard.circle_h,
        wizard.circle_v,
        wizard.circle_d45,
        wizard.circle_d135,
        wizard.circle_gap,
    ) = mm_rows(
        [
            ("Horizontal line (X)", "ch", wizard.circle_h),
            ("Vertical line (Y)", "cv", wizard.circle_v),
            ("Diagonal: front left to back right", "c45", wizard.circle_d45),
            ("Diagonal: front right to back left", "c135", wizard.circle_d135),
            ("Gap where the circle closes", "cgap", wizard.circle_gap),
        ]
    )
    result = circle_lines()
    if result is None:
        imgui.text_wrapped(
            "Type the horizontal and the vertical line to see the result."
        )
    for color, text in result or []:
        text_colored_wrapped(color, text)
    if imgui.button("Draw again", imgui.ImVec2(button_width("Draw again"), 0)):
        wizard.reset_circle()


def circle_lines():
    """The result of the circle test as (colour, text) lines. None if nothing is typed."""
    if wizard.circle_drawn is None or wizard.circle_h <= 0 or wizard.circle_v <= 0:
        return None
    try:
        result = circle_check(
            wizard.circle_drawn,
            wizard.circle_h,
            wizard.circle_v,
            wizard.circle_d45,
            wizard.circle_d135,
            wizard.circle_gap,
        )
    except ValueError as err:
        return [(RED, str(err))]
    head = (
        f"X {result.x_error:+.2f} %, Y {result.y_error:+.2f} %"
        + (
            f", axes {abs(result.skew_deg):.2f} deg from square"
            if result.skew_deg is not None
            else ""
        )
        + "."
    )
    if result.ok:
        return [(GREEN, f"The circle is round. {head}")]
    return [(ORANGE, head)] + [(ORANGE, note) for note in result.notes]


def square_line():
    """The result of the squareness check as one (colour, text), or None."""
    if wizard.square_drawn is None or wizard.diag1 <= 0 or wizard.diag2 <= 0:
        return None
    try:
        result = square_check(*wizard.square_drawn, wizard.diag1, wizard.diag2)
    except ValueError:
        return None
    return LEVEL_COLORS[result.level], f"Squareness: {result.text}"
