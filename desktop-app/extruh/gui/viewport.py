"""The 2D viewport window."""

from imgui_bundle import imgui

from .. import placement
from ..colors import display_color
from ..state import state
from ..theme import THEMES
from .layout import (
    LAYOUT_BUTTONS,
    SHORT_LAYOUT_BUTTONS,
    apply_drag,
    art_handles,
    art_screen_lines,
    current_placement,
    hit_test,
    layout_action,
    page_text,
    preview_step,
)
from .widgets import (
    button_columns,
    button_row,
    button_row_height,
    button_width,
    checkbox_width,
    same_line_if_fits,
    text_width,
)


def gui_viewport():
    t = THEMES[state.theme_name]
    vp = state.vp
    cfg = state.cfg

    # A change of the page or the drawing shows the layout view
    signature = placement.signature(cfg)
    if signature != vp.signature:
        vp.signature = signature
        vp.view = "layout"

    # Toolbar. Items move to the next line if the panel is narrow.
    if imgui.radio_button("Layout", vp.view == "layout"):
        vp.view = "layout"
    same_line_if_fits(checkbox_width("Toolpaths"))
    if imgui.radio_button("Toolpaths", vp.view == "toolpaths"):
        vp.view = "toolpaths"
    same_line_if_fits(button_width("Fit View"))
    if imgui.button("Fit View"):
        vp.needs_fit = True
    for label, attr in (
        ("Grid", "show_grid"),
        ("Travels", "show_travels"),
        ("Margins", "show_margins"),
    ):
        same_line_if_fits(checkbox_width(label))
        _, value = imgui.checkbox(label, getattr(vp, attr))
        setattr(vp, attr, value)
    layout_view = vp.view == "layout"

    # The canvas uses all the space, except for the row below it
    avail = imgui.get_content_region_avail()
    buttons = (
        LAYOUT_BUTTONS if button_columns(LAYOUT_BUTTONS) == 4 else SHORT_LAYOUT_BUTTONS
    )
    if layout_view:
        row_h = button_row_height(buttons)
    else:
        row_h = imgui.get_frame_height() + imgui.get_style().item_spacing.y
    canvas_size = imgui.ImVec2(max(avail.x, 1.0), max(avail.y - row_h, 40.0))
    origin = imgui.get_cursor_screen_pos()
    imgui.invisible_button(
        "vp_canvas",
        canvas_size,
        imgui.ButtonFlags_.mouse_button_left
        | imgui.ButtonFlags_.mouse_button_middle
        | imgui.ButtonFlags_.mouse_button_right,
    )
    hovered = imgui.is_item_hovered()
    active = imgui.is_item_active()
    activated = imgui.is_item_activated()

    # Fit again after a resize, unless the user has set a view. The row below the
    # canvas is different in the two views, so its height is not part of the key.
    key = (round(canvas_size.x), round(avail.y), cfg.bed_width, cfg.bed_height)
    if key != vp.canvas_key:
        vp.canvas_key = key
        if vp.auto_view:
            vp.needs_fit = True
    if vp.needs_fit:
        pad = 28.0
        zx = (canvas_size.x - pad * 2) / max(1.0, cfg.bed_width)
        zy = (canvas_size.y - pad * 2) / max(1.0, cfg.bed_height)
        vp.zoom = max(0.1, min(zx, zy))
        vp.pan_x = (canvas_size.x - cfg.bed_width * vp.zoom) * 0.5
        vp.pan_y = (canvas_size.y - cfg.bed_height * vp.zoom) * 0.5
        vp.needs_fit = False
        vp.auto_view = True

    io = imgui.get_io()
    if hovered and io.mouse_wheel != 0.0:
        mx = io.mouse_pos.x - origin.x
        my = io.mouse_pos.y - origin.y
        old_zoom = vp.zoom
        vp.zoom = max(0.1, min(15.0, vp.zoom * (1.12**io.mouse_wheel)))
        scale = vp.zoom / old_zoom
        vp.pan_x = mx - (mx - vp.pan_x) * scale
        vp.pan_y = my - (my - vp.pan_y) * scale
        vp.auto_view = False

    def to_screen(x_mm: float, y_mm: float) -> imgui.ImVec2:
        sx = origin.x + vp.pan_x + x_mm * vp.zoom
        sy = origin.y + vp.pan_y + (cfg.bed_height - y_mm) * vp.zoom
        return imgui.ImVec2(sx, sy)

    def color(rgba) -> int:
        return imgui.get_color_u32(imgui.ImVec4(*rgba))

    # Mouse: the drawing and its handles first, then pan
    placed = current_placement() if layout_view else None
    mouse = io.mouse_pos
    hot = (
        hit_test(mouse, art_handles(placed, to_screen)) if placed and hovered else None
    )
    if activated:
        mode = hot if hot and imgui.is_mouse_down(imgui.MouseButton_.left) else "pan"
        vp.drag = {"mode": mode, "start": (mouse.x, mouse.y), "moved": False}
        if mode != "pan":
            center = to_screen(*placed.center)
            vp.drag.update(
                dx=cfg.art_dx,
                dy=cfg.art_dy,
                angle=cfg.art_angle,
                scale=placed.scale * 100.0,
                center=(center.x, center.y),
            )
    if not active:
        vp.drag = None
    elif vp.drag and vp.drag["mode"] != "pan":
        apply_drag(vp.drag, mouse, vp.zoom, io.key_shift)
        placed = current_placement()
    elif (io.mouse_delta.x or io.mouse_delta.y) and any(
        imgui.is_mouse_dragging(button)
        for button in (
            imgui.MouseButton_.left,
            imgui.MouseButton_.middle,
            imgui.MouseButton_.right,
        )
    ):
        vp.pan_x += io.mouse_delta.x
        vp.pan_y += io.mouse_delta.y
        vp.auto_view = False

    mode = vp.drag["mode"] if vp.drag else hot
    if mode == "move":
        imgui.set_mouse_cursor(imgui.MouseCursor_.resize_all)
    elif mode == "scale":
        imgui.set_mouse_cursor(imgui.MouseCursor_.resize_nwse)
    elif mode == "rotate":
        imgui.set_mouse_cursor(imgui.MouseCursor_.hand)

    if hovered:
        cx_mm = (mouse.x - origin.x - vp.pan_x) / vp.zoom
        cy_mm = cfg.bed_height - ((mouse.y - origin.y - vp.pan_y) / vp.zoom)
        vp.cursor_mm = (cx_mm, cy_mm)

    if vp.playing:
        vp.scrub_pct += io.delta_time * 0.15
        if vp.scrub_pct >= 1.0:
            vp.scrub_pct = 1.0
            vp.playing = False

    canvas_end = imgui.ImVec2(origin.x + canvas_size.x, origin.y + canvas_size.y)
    dl = imgui.get_window_draw_list()
    dl.push_clip_rect(origin, canvas_end, True)

    # Background, bed and page
    paper = t["vp_paper"]
    bed_rgba = tuple(v * 0.86 for v in paper[:3]) + (1.0,)
    page_rgba = tuple(v + (1.0 - v) * 0.05 for v in paper[:3]) + (1.0,)
    px0, py0, px1, py1 = placement.page_rect(cfg)
    dl.add_rect_filled(origin, canvas_end, color(t["vp_bg"]))
    dl.add_rect_filled(
        to_screen(0, cfg.bed_height), to_screen(cfg.bed_width, 0), color(bed_rgba)
    )
    dl.add_rect_filled(to_screen(px0, py1), to_screen(px1, py0), color(page_rgba))

    # Grid
    if vp.show_grid:
        grid_col = color(t["vp_grid"])
        step = 10 if vp.zoom >= 1.0 else 50
        x = step
        while x < cfg.bed_width:
            dl.add_line(to_screen(x, 0), to_screen(x, cfg.bed_height), grid_col, 1.0)
            x += step
        y = step
        while y < cfg.bed_height:
            dl.add_line(to_screen(0, y), to_screen(cfg.bed_width, y), grid_col, 1.0)
            y += step

    # X (red) and Y (green) axes
    dl.add_line(
        to_screen(0, 0),
        to_screen(cfg.bed_width, 0),
        color((0.85, 0.25, 0.25, 0.9)),
        2.0,
    )
    dl.add_line(
        to_screen(0, 0),
        to_screen(0, cfg.bed_height),
        color((0.30, 0.80, 0.30, 0.9)),
        2.0,
    )

    # Page outline, page name and drawing area (page without margin)
    dl.add_rect(
        to_screen(px0, py1),
        to_screen(px1, py0),
        color(t["text_dim"]),
        rounding=0.0,
        thickness=1.5,
    )
    corner = to_screen(
        px0, py0
    )  # The name is below the page, where no handle covers it
    dl.add_text(
        imgui.ImVec2(corner.x + 14, corner.y + 4), color(t["text_dim"]), page_text(cfg)
    )
    area = placement.draw_rect(cfg)
    if vp.show_margins and area and any(placement.margins(cfg)):
        dl.add_rect(
            to_screen(area[0], area[3]),
            to_screen(area[2], area[1]),
            color(t["orange"][:3] + (0.55,)),
            rounding=0.0,
            thickness=1.0,
        )

    def center_text(text: str):
        if text_width(text) + 16 <= canvas_size.x:
            position = imgui.ImVec2(
                origin.x + (canvas_size.x - text_width(text)) / 2,
                origin.y + canvas_size.y / 2,
            )
            dl.add_text(position, color(t["text_dim"]), text)

    sim_head = None
    stale = False
    warning: list[str] = []  # Texts for the top of the canvas, longest first
    note: list[str] = []  # Less important than a warning
    if layout_view:
        if placed is None:
            if state.art_loading:
                center_text("Reading the SVG...")
            elif state.art is None:
                center_text("Load an SVG to put it on the page.")
        else:
            step = preview_step(state.art, vp.drag is not None)
            screen = art_screen_lines(
                state.art,
                placed,
                origin.x + vp.pan_x,
                origin.y + vp.pan_y,
                vp.zoom,
                step,
            )
            if step > 1:
                note = [
                    f"Large drawing: the screen shows 1 line in {step}. The G-code has all lines.",
                    f"Shows 1 line in {step}",
                ]
            cut = placement.is_cut(placed, cfg)
            if cut:
                warning = [
                    "Faint lines are outside the drawing area. They are not drawn.",
                    "Part is outside the area",
                ]
            if cut:  # All lines faint first. The part inside the area is then drawn over them.
                faint = color(t["text_dim"][:3] + (0.35,))
                for _, polylines in screen:
                    for points in polylines:
                        dl.add_polyline(points, faint, 1.0, 0)
                dl.push_clip_rect(
                    to_screen(area[0], area[3]), to_screen(area[2], area[1]), True
                )
            for rgba, polylines in screen:
                line_col = color(display_color(rgba, page_rgba))
                for points in polylines:
                    dl.add_polyline(points, line_col, 1.5, 0)
            if cut:
                dl.pop_clip_rect()

            top_left, bottom_right, corners, top, knob = art_handles(placed, to_screen)
            handle_col = color(t["accent"])
            dl.add_rect(top_left, bottom_right, handle_col, rounding=0.0, thickness=1.0)
            dl.add_line(top, knob, handle_col, 1.0)
            dl.add_circle_filled(knob, 6.0, handle_col)
            for c in corners:
                dl.add_rect_filled(
                    imgui.ImVec2(c.x - 4, c.y - 4),
                    imgui.ImVec2(c.x + 4, c.y + 4),
                    handle_col,
                )
    else:
        # Toolpaths up to the timeline position
        travel_col = color(t["vp_travel"])
        with state.lock:
            visible_layers = [l for l in state.layers if l.visible]
            total_segs = sum(len(l.segments) for l in visible_layers)
            max_segs = int(total_segs * vp.scrub_pct)
            drawn = 0
            for layer in visible_layers:
                # A black pen on dark paper is hard to see, so adjust the screen color only
                draw_col = color(display_color(layer.color, page_rgba))
                for (x1, y1), (x2, y2), is_draw in layer.segments:
                    if drawn >= max_segs:
                        break
                    if is_draw:
                        dl.add_line(to_screen(x1, y1), to_screen(x2, y2), draw_col, 1.5)
                    elif vp.show_travels:
                        dl.add_line(
                            to_screen(x1, y1), to_screen(x2, y2), travel_col, 1.0
                        )
                    sim_head = (x2, y2)
                    drawn += 1
            stale = any(l.is_stale(cfg) for l in visible_layers)
        if stale:
            warning = ["Out of date. Press Generate G-Code.", "Out of date"]
        if not visible_layers:
            center_text("No toolpaths. Press Generate G-Code.")

    # Simulated pen head while the timeline is below 100%
    if sim_head and vp.scrub_pct < 0.999:
        dl.add_circle_filled(to_screen(*sim_head), 5.0, color(t["orange"]))

    # Live position of the machine
    if state.pi.poll_enabled and state.pi.connected:
        sp = to_screen(*state.pi.wpos)
        live_col = color((0.30, 0.90, 0.45, 1.0))
        dl.add_line(
            imgui.ImVec2(sp.x - 9, sp.y), imgui.ImVec2(sp.x + 9, sp.y), live_col, 2.0
        )
        dl.add_line(
            imgui.ImVec2(sp.x, sp.y - 9), imgui.ImVec2(sp.x, sp.y + 9), live_col, 2.0
        )
        dl.add_circle(sp, 6.0, live_col, 16, 1.5)

    # Help text inside the canvas. Use the longest one that fits.
    if vp.drag and vp.drag["mode"] != "pan":
        hints = [
            f"X {cfg.art_dx:+.1f}  Y {cfg.art_dy:+.1f} mm   {cfg.art_scale:.0f}%   {cfg.art_angle:.1f} deg"
        ]
    elif placed:
        hints = [
            "Drag: move   Corner: scale   Dot: turn (Shift: 15 deg)   Scroll: zoom",
            "Drag: move   Corner: scale   Dot: turn",
        ]
    else:
        hints = [f"{vp.zoom:.2f} px/mm   Drag: pan   Scroll: zoom"]
    dragging = bool(vp.drag and vp.drag["mode"] != "pan")
    if not dragging:
        hints = warning or note or hints
    # The help text must not cover the turn handle. A warning is always shown.
    knob = art_handles(placed, to_screen)[4] if placed else None
    for hint in hints:
        covers_knob = (
            knob is not None
            and not warning
            and knob.y - 6 < origin.y + 4 + imgui.get_text_line_height()
            and knob.x - 6 < origin.x + 8 + text_width(hint)
        )
        if covers_knob:
            continue
        if text_width(hint) + 16 <= canvas_size.x:
            hint_col = t["orange"] if warning and not dragging else t["text_dim"]
            dl.add_text(imgui.ImVec2(origin.x + 8, origin.y + 4), color(hint_col), hint)
            break

    dl.pop_clip_rect()

    if layout_view:
        clicked = button_row(buttons, disabled=() if placed else tuple(buttons))
        if clicked:
            layout_action(clicked)
        return

    # Timeline
    play_width = max(button_width("Play"), button_width("Pause")) + 8
    if imgui.button(
        "Pause##timeline" if vp.playing else "Play##timeline",
        imgui.ImVec2(play_width, 0),
    ):
        if vp.scrub_pct >= 0.999:
            vp.scrub_pct = 0.0
        vp.playing = not vp.playing
    imgui.same_line()
    imgui.set_next_item_width(-1)
    changed, val = imgui.slider_float(
        "##timeline", vp.scrub_pct * 100.0, 0.0, 100.0, "Timeline: %.1f%%"
    )
    if changed:
        vp.scrub_pct = val / 100.0
        vp.playing = False
