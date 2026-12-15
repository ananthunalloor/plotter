"""The console window."""

import time

from imgui_bundle import imgui

from ..state import state
from .widgets import same_line_if_fits, text_width


def gui_console():
    if imgui.button("Copy Log"):
        with state.lock:
            log_text = "\n".join(state.logs)
        imgui.set_clipboard_text(log_text)
        state.copy_feedback_until = time.monotonic() + 1.5

    imgui.same_line()
    if imgui.button("Clear Log"):
        with state.lock:
            state.logs.clear()

    if time.monotonic() < state.copy_feedback_until:
        same_line_if_fits(text_width("Copied to clipboard!"))
        imgui.align_text_to_frame_padding()
        imgui.text_colored(imgui.ImVec4(0.35, 0.85, 0.48, 1.0), "Copied to clipboard!")

    imgui.begin_child("console_scroll", imgui.ImVec2(0, 0), imgui.ChildFlags_.borders)
    with state.lock:
        for line in state.logs:
            imgui.text_wrapped(line)
    if imgui.get_scroll_y() >= imgui.get_scroll_max_y():
        imgui.set_scroll_here_y(1.0)
    imgui.end_child()
