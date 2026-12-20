"""The top bar: port, connect and machine state."""

import time

from imgui_bundle import imgui

from ..actions import refresh_ports
from ..state import ctrl, ui
from .widgets import button_width, em, text_colored_wrapped


def draw_connection_panel():
    flags = imgui.ChildFlags_.borders | imgui.ChildFlags_.auto_resize_y
    imgui.begin_child("connection", imgui.ImVec2(0, 0), flags)
    if not ui.ports and time.monotonic() - ui.last_port_scan > 1.0:
        refresh_ports()

    preview = ui.ports[ui.selected_port_idx] if ui.ports else "No serial ports found"
    imgui.set_next_item_width(em(15))
    if imgui.begin_combo("##port", preview):
        for i, p in enumerate(ui.ports):
            if imgui.selectable(p, i == ui.selected_port_idx)[0]:
                ui.selected_port_idx = i
        imgui.end_combo()

    imgui.same_line()
    if imgui.button("Refresh", imgui.ImVec2(button_width("Refresh"), 0)):
        refresh_ports()

    imgui.same_line()
    size = imgui.ImVec2(button_width("Connecting..."), 0)
    if ctrl.connecting:
        imgui.begin_disabled()
        imgui.button("Connecting...", size)
        imgui.end_disabled()
    elif not ctrl.connected:
        imgui.begin_disabled(not ui.ports)
        if imgui.button("Connect", size):
            ctrl.connect_async(ui.ports[ui.selected_port_idx])
        imgui.end_disabled()
    elif imgui.button("Disconnect", size):
        ctrl.disconnect()

    status = f"[{ctrl.state}]   X: {ctrl.wpos[0]:.2f} mm   Y: {ctrl.wpos[1]:.2f} mm"
    if ctrl.pen_stepper:
        status += f"   Z: {ctrl.wpos[2]:.2f} mm"
    imgui.same_line(0, em(1.5))
    if imgui.get_content_region_avail().x < imgui.calc_text_size(status).x:
        imgui.new_line()  # Not enough room: use the next line
    imgui.align_text_to_frame_padding()
    ok = ctrl.connected and not ctrl.state.startswith("Alarm")
    color = (
        imgui.ImVec4(0.25, 0.85, 0.48, 1.0)
        if ok
        else imgui.ImVec4(0.92, 0.35, 0.35, 1.0)
    )
    imgui.text_colored(color, status)
    if ctrl.alarm and ctrl.connected:
        _draw_alarm_banner()
    imgui.end_child()


def _draw_alarm_banner():
    """Plain text for the alarm, with the two buttons that clear it."""
    red = imgui.ImVec4(0.92, 0.35, 0.35, 1.0)
    text_colored_wrapped(red, f"Alarm: {ctrl.alarm}")
    if imgui.button("Home ($H)", imgui.ImVec2(button_width("Home ($H)"), 0)):
        ctrl.send_line("$H")
    imgui.same_line()
    if imgui.button("Unlock ($X)", imgui.ImVec2(button_width("Unlock ($X)"), 0)):
        ctrl.send_line("$X")
