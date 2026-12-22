"""Small parts that the wizard and the StallGuard helper share."""

import time

from imgui_bundle import imgui

from ..state import ctrl, wizard
from .widgets import em

ORANGE = imgui.ImVec4(0.96, 0.68, 0.20, 1.0)
GREEN = imgui.ImVec4(0.25, 0.85, 0.48, 1.0)
RED = imgui.ImVec4(0.92, 0.35, 0.35, 1.0)
LEVEL_COLORS = {"good": GREEN, "fine": GREEN, "bad": ORANGE}


def busy() -> bool:
    """The machine moves, or a line waits, or a command was sent a moment ago."""
    return (
        ctrl.streaming
        or bool(ctrl.tx_queue)
        or ctrl.state.startswith(("Run", "Jog", "Hold", "Home"))
        or time.monotonic() < wizard.busy_until
    )


def not_ready() -> str | None:
    """Why the machine cannot move now, or None."""
    if not ctrl.connected:
        return "Connect to the machine first."
    if ctrl.state.startswith("Alarm"):
        return "The machine is in alarm. Click Home ($H) or Unlock ($X) first."
    return None


def bullet(text: str):
    imgui.bullet()
    imgui.text_wrapped(text)


def abort_button(height: float | None = None):
    """The wizards move the machine, so ABORT is always on the screen."""
    imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.72, 0.14, 0.14, 1.0))
    imgui.push_style_color(
        imgui.Col_.button_hovered, imgui.ImVec4(0.88, 0.20, 0.20, 1.0)
    )
    if imgui.button("ABORT", imgui.ImVec2(-1, height or em(2.1))):
        ctrl.emergency_abort()
    imgui.pop_style_color(2)


def typed_mm(label: str, name: str, value: float) -> float:
    """A number field for a measured length. 0 means that it was not typed."""
    imgui.text_wrapped(label)
    imgui.set_next_item_width(-1)
    _, value = imgui.input_float(f"##{name}", value, 0.1, 1.0, "%.2f mm")
    return max(0.0, value)


def mm_rows(rows: list[tuple[str, str, float]]) -> list[float]:
    """Number fields for measured lengths, one row each: label on the left.

    rows: (label, name, value). It gives the new values. 0 means: not typed.
    """
    values = []
    if imgui.begin_table("mmrows", 2):
        imgui.table_setup_column("label", imgui.TableColumnFlags_.width_fixed, em(19))
        imgui.table_setup_column("value", imgui.TableColumnFlags_.width_stretch)
        for label, name, value in rows:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(label)
            imgui.table_next_column()
            imgui.set_next_item_width(-1)
            _, value = imgui.input_float(f"##{name}", value, 0.1, 1.0, "%.2f mm")
            values.append(max(0.0, value))
        imgui.end_table()
    return values
