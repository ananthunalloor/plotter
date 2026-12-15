"""Small ImGui helpers: text sizes, button rows, form tables."""

import math

from imgui_bundle import imgui

from ..state import state
from ..theme import THEMES


# Layout helpers: components wrap or shrink, so a narrow panel does not cut them
def text_width(text: str) -> float:
    return imgui.calc_text_size(text).x


def button_width(label: str) -> float:
    return text_width(label.split("##")[0]) + imgui.get_style().frame_padding.x * 2


def checkbox_width(label: str) -> float:
    return (
        imgui.get_frame_height()
        + imgui.get_style().item_inner_spacing.x
        + text_width(label)
    )


def same_line_if_fits(width: float):
    """Put the next item on the same line only if all of it fits."""
    right_edge = imgui.get_cursor_screen_pos().x + imgui.get_content_region_avail().x
    if (
        imgui.get_item_rect_max().x + imgui.get_style().item_spacing.x + width
        <= right_edge
    ):
        imgui.same_line()


def button_columns(labels: list[str]) -> int:
    gap = imgui.get_style().item_spacing.x
    widest = max(button_width(label) for label in labels)
    fit = int((imgui.get_content_region_avail().x + gap) // (widest + gap))
    return max(1, min(len(labels), fit))


def button_row(labels: list[str], disabled: tuple[str, ...] = ()) -> str | None:
    """Buttons of equal width. They go to more rows in a narrow panel. Returns the click."""
    gap = imgui.get_style().item_spacing.x
    cols = button_columns(labels)
    width = (imgui.get_content_region_avail().x - gap * (cols - 1)) / cols
    clicked = None
    for i, label in enumerate(labels):
        if i % cols:
            imgui.same_line()
        imgui.begin_disabled(label in disabled)
        if imgui.button(label, imgui.ImVec2(width, 0)):
            clicked = label
        imgui.end_disabled()
    return clicked


def button_row_height(labels: list[str]) -> float:
    rows = math.ceil(len(labels) / button_columns(labels))
    return rows * imgui.get_frame_height_with_spacing()


def colored_text(rgba: tuple, text: str):
    imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(*rgba))
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def muted(text: str):
    colored_text(THEMES[state.theme_name]["text_dim"], text)


def shorten(text: str, width: float) -> str:
    """Cut the middle of a long name, so the start and the end stay visible."""
    if text_width(text) <= width:
        return text
    for keep in range(len(text) - 1, 3, -1):
        short = text[: keep - keep // 2] + "..." + text[len(text) - keep // 2 :]
        if text_width(short) <= width:
            return short
    return "..."


def wrapped_checkbox(label: str, value: bool) -> bool:
    """A checkbox with a label that wraps."""
    _, value = imgui.checkbox(f"##{label}", value)
    imgui.same_line()
    imgui.text_wrapped(label)
    if imgui.is_item_clicked():
        value = not value
    return value


def begin_form(name: str) -> bool:
    """Two columns: label on the left, input on the right."""
    if not imgui.begin_table(name, 2):
        return False
    imgui.table_setup_column("label", imgui.TableColumnFlags_.width_fixed)
    imgui.table_setup_column("value", imgui.TableColumnFlags_.width_stretch)
    return True


def form_row(label: str):
    imgui.table_next_row()
    imgui.table_next_column()
    imgui.align_text_to_frame_padding()
    imgui.text(label)
    imgui.table_next_column()
    imgui.set_next_item_width(-1)


def input_with_button(input_id: str, value: str, button: str) -> tuple[str, bool]:
    """A text field and a button. The button moves below the field if space is small."""
    width = (
        imgui.get_content_region_avail().x
        - button_width(button)
        - imgui.get_style().item_spacing.x
    )
    same_line = width >= imgui.get_font_size() * 5
    imgui.set_next_item_width(width if same_line else -1)
    _, value = imgui.input_text(input_id, value)
    if same_line:
        imgui.same_line()
    return value, imgui.button(button)
