"""The console: raw commands and the log."""

import time

from imgui_bundle import imgui

from ..constants import REALTIME_CMDS
from ..state import ctrl, ui
from .widgets import button_width, em, text_colored_wrapped


def draw_console_panel():
    copied = time.monotonic() < ui.copy_feedback_until
    copy_label = ("Copied!" if copied else "Copy") + "###copy"
    send_w, copy_w, clear_w = (
        button_width("Send"),
        button_width("Copied!"),
        button_width("Clear Console"),
    )
    gap = imgui.get_style().item_spacing.x

    imgui.set_next_item_width(
        max(
            em(8),
            imgui.get_content_region_avail().x - send_w - copy_w - clear_w - 3 * gap,
        )
    )
    enter_pressed, ui.raw_cmd = imgui.input_text_with_hint(
        "##raw",
        "G-code command, then Enter",
        ui.raw_cmd,
        imgui.InputTextFlags_.enter_returns_true,
    )
    imgui.same_line()
    if imgui.button("Send", imgui.ImVec2(send_w, 0)) or enter_pressed:
        if ctrl.streaming and ui.raw_cmd.strip() not in REALTIME_CMDS:
            ctrl.log("[WARN] A plot is running. The command was not sent.")
        else:
            ctrl.send_line(ui.raw_cmd)
            ui.raw_cmd = ""
    imgui.same_line()
    if imgui.button(copy_label, imgui.ImVec2(copy_w, 0)):
        with ctrl.log_lock:
            imgui.set_clipboard_text("\n".join(ctrl.logs))
        ui.copy_feedback_until = time.monotonic() + 1.5
    imgui.same_line()
    if imgui.button("Clear Console", imgui.ImVec2(clear_w, 0)):
        ctrl.clear_logs()

    imgui.begin_child("log_scroll", imgui.ImVec2(0, 0), imgui.ChildFlags_.borders)
    with ctrl.log_lock:
        for line in ctrl.logs:
            if "[ERROR]" in line or "ABORT" in line:
                col = imgui.ImVec4(0.95, 0.40, 0.40, 1.0)
            elif "[WARN]" in line:
                col = imgui.ImVec4(0.96, 0.68, 0.20, 1.0)
            elif "[OK]" in line:
                col = imgui.ImVec4(0.30, 0.88, 0.50, 1.0)
            elif "TX:" in line:
                col = imgui.ImVec4(0.45, 0.82, 0.98, 1.0)
            else:
                col = imgui.ImVec4(0.78, 0.81, 0.86, 1.0)
            text_colored_wrapped(col, line)
    if imgui.get_scroll_y() >= imgui.get_scroll_max_y() - 1.0:
        imgui.set_scroll_here_y(1.0)
    imgui.end_child()
