"""The right panel: load a G-code file, plot it and see the bed preview."""

from imgui_bundle import imgui

from ..actions import start_gcode_plot
from ..constants import BED_HEIGHT, BED_WIDTH
from ..gcode import check_bed
from ..util import format_duration
from ..files import trigger_load_gcode
from ..state import ctrl, ui
from .widgets import column_width, em, text_colored_wrapped


def draw_gcode_panel():
    imgui.separator_text("Draw Image from G-Code")
    third = column_width(3)
    imgui.begin_disabled(ctrl.streaming or ui.dialog_busy or ui.open_dialog is not None)
    if imgui.button("Load .gcode", imgui.ImVec2(third, em(2.1))):
        trigger_load_gcode()
    imgui.end_disabled()
    imgui.same_line()
    imgui.begin_disabled(not ui.gcode.commands or ctrl.streaming or not ctrl.connected)
    imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.14, 0.48, 0.28, 1.0))
    if imgui.button("Plot G-Code", imgui.ImVec2(third, em(2.1))):
        start_gcode_plot()
    imgui.pop_style_color()
    imgui.end_disabled()
    imgui.same_line()
    imgui.begin_disabled(not ctrl.streaming)
    if imgui.button("Stop Plot", imgui.ImVec2(third, em(2.1))):
        ctrl.emergency_abort()
    imgui.end_disabled()

    g = ui.gcode
    if g.name:
        text_colored_wrapped(
            imgui.ImVec4(0.30, 0.84, 0.96, 1.0),
            f"File: {g.name}  ({g.draw_mm / 1000:.2f}m draw | {len(g.commands)} lines)",
        )
    else:
        imgui.text_wrapped("No .gcode loaded. Load a file to preview and plot.")

    if ctrl.stream_total > 0:
        frac = min(1.0, ctrl.stream_sent / ctrl.stream_total)
        imgui.progress_bar(
            frac, imgui.ImVec2(-1, 0), f"{ctrl.stream_sent} / {ctrl.stream_total} lines"
        )
        left = ctrl.eta_seconds()
        if left is not None:
            imgui.text(f"Time left: about {format_duration(left)}")

    orange = imgui.ImVec4(0.96, 0.68, 0.20, 1.0)
    if ctrl.streaming and ctrl.pen_change_wait:
        text_colored_wrapped(
            orange, "Pen change (M0). Swap the pen, then click Resume."
        )
    elif ctrl.streaming and ctrl.state.startswith("Hold"):
        text_colored_wrapped(orange, "Paused. Click Resume to continue.")
    for warning in g.warnings:
        text_colored_wrapped(orange, warning)
    problem = check_bed(g, (ctrl.wco[0], ctrl.wco[1]))
    if problem:
        text_colored_wrapped(orange, problem)
        imgui.begin_disabled(ctrl.streaming)
        _, ui.force_plot = imgui.checkbox("Plot anyway", ui.force_plot)
        imgui.end_disabled()
    else:
        ui.force_plot = False

    _, ui.show_travels = imgui.checkbox("Show pen-up travel lines", ui.show_travels)
    draw_bed_preview()


def draw_bed_preview():
    """Bed preview in machine coordinates. It fits the free space and never draws outside it."""
    avail = imgui.get_content_region_avail()
    margin = 10.0  # Room for the pen marker at the bed edges
    area_w = max(avail.x, em(14))
    area_h = max(avail.y, em(9))
    scale = min((area_w - 2 * margin) / BED_WIDTH, (area_h - 2 * margin) / BED_HEIGHT)
    bed_w, bed_h = BED_WIDTH * scale, BED_HEIGHT * scale

    start = imgui.get_cursor_screen_pos()
    imgui.dummy(imgui.ImVec2(area_w, bed_h + 2 * margin))
    left = start.x + (area_w - bed_w) * 0.5
    top = start.y + margin
    bottom = top + bed_h
    low = imgui.ImVec2(left, top)
    high = imgui.ImVec2(left + bed_w, bottom)
    dl = imgui.get_window_draw_list()

    def color(r, g, b, a=1.0):
        return imgui.get_color_u32(imgui.ImVec4(r, g, b, a))

    def point(x, y):
        return imgui.ImVec2(left + x * scale, bottom - y * scale)

    dl.add_rect_filled(low, high, color(0.05, 0.06, 0.07))
    dl.push_clip_rect(low, imgui.ImVec2(high.x + 1, high.y + 1), True)

    # 50mm grid
    grid = color(0.13, 0.15, 0.19)
    for gx in range(50, int(BED_WIDTH), 50):
        dl.add_line(point(gx, 0), point(gx, BED_HEIGHT), grid, 1.0)
    for gy in range(50, int(BED_HEIGHT), 50):
        dl.add_line(point(0, gy), point(BED_WIDTH, gy), grid, 1.0)

    # Toolpaths, moved by the origin set with "Set Origin"
    wx, wy = ctrl.wco[0], ctrl.wco[1]
    draw_col = color(0.30, 0.84, 0.96)
    travel_col = color(0.96, 0.62, 0.04, 0.25)
    for (x1, y1), (x2, y2), is_draw in ui.gcode.segments:
        if not is_draw and not ui.show_travels:
            continue
        dl.add_line(
            point(x1 + wx, y1 + wy),
            point(x2 + wx, y2 + wy),
            draw_col if is_draw else travel_col,
            1.3 if is_draw else 0.8,
        )
    dl.pop_clip_rect()

    # Border, X (red) and Y (green) axes
    dl.add_rect(low, high, color(0.24, 0.28, 0.35))
    dl.add_line(point(0, 0), point(BED_WIDTH, 0), color(0.85, 0.25, 0.25, 0.9), 2.0)
    dl.add_line(point(0, 0), point(0, BED_HEIGHT), color(0.25, 0.85, 0.45, 0.9), 2.0)

    # Live pen crosshair
    pen = point(
        max(0.0, min(BED_WIDTH, ctrl.mpos[0])), max(0.0, min(BED_HEIGHT, ctrl.mpos[1]))
    )
    green = color(0.25, 0.90, 0.48)
    dl.add_line(
        imgui.ImVec2(pen.x - 7, pen.y), imgui.ImVec2(pen.x + 7, pen.y), green, 1.5
    )
    dl.add_line(
        imgui.ImVec2(pen.x, pen.y - 7), imgui.ImVec2(pen.x, pen.y + 7), green, 1.5
    )
    dl.add_circle(pen, 5.0, green, 16, 1.5)
