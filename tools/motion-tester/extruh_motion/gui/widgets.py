"""Small drawing helpers. Sizes follow the font, so the layout follows the screen scaling."""

from imgui_bundle import imgui


def em(n: float) -> float:
    """Size in font units, so the layout follows the screen scaling."""
    return imgui.get_font_size() * n


def column_width(columns: int) -> float:
    """Width of one of N equal items on the current line."""
    gap = imgui.get_style().item_spacing.x
    return (imgui.get_content_region_avail().x - gap * (columns - 1)) / columns


def button_width(label: str) -> float:
    return max(
        em(5),
        imgui.calc_text_size(label).x + 2 * imgui.get_style().frame_padding.x + em(1),
    )


def text_colored_wrapped(color: imgui.ImVec4, text: str):
    imgui.push_style_color(imgui.Col_.text, color)
    imgui.text_wrapped(text)
    imgui.pop_style_color()
