"""The tabs of the properties window."""

from imgui_bundle import imgui

from .. import placement
from ..colors import LAYER_PALETTE, hex_to_rgba
from ..constants import (
    MARGIN_FIELDS,
    MAX_PASSES,
    MAX_SPEED,
    MIN_SPEED,
    OCCULT_AVAILABLE,
)
from ..files import trigger_browse
from ..models import PlotterConfig
from ..pi_client import pi_post_worker
from ..state import save_presets, state
from ..theme import THEMES
from ..util import format_duration, format_finish, run_in_background, wrap_angle
from .layout import current_placement, layout_action
from .widgets import (
    begin_form,
    button_row,
    checkbox_width,
    colored_text,
    form_row,
    input_with_button,
    muted,
    same_line_if_fits,
    wrapped_checkbox,
)


def apply_preset(name: str, values: dict):
    cfg = state.cfg
    try:
        cfg.pen_up_s = int(values.get("pen_up_s", cfg.pen_up_s))
        cfg.pen_down_s = int(values.get("pen_down_s", cfg.pen_down_s))
        cfg.dwell_sec = float(values.get("dwell_sec", cfg.dwell_sec))
        cfg.draw_feed = int(values.get("draw_feed", cfg.draw_feed))
        cfg.travel_feed = int(values.get("travel_feed", cfg.travel_feed))
    except (AttributeError, TypeError, ValueError) as e:
        state.log(f"[WARN] Preset '{name}' has a bad value: {e}")
        return
    state.log(f"Applied preset: {name}")


def _page_choice_text(cfg: PlotterConfig, name: str) -> str:
    if name in placement.PAPER_SIZES:
        short, long = placement.PAPER_SIZES[name]
        return f"{name}  {short:g} x {long:g} mm"
    if name == placement.FULL_BED:
        return f"{name}  {cfg.bed_width:g} x {cfg.bed_height:g} mm"
    return name


def _number(label: str, attr: str, step: float):
    form_row(label)
    _, value = imgui.input_float(
        f"##{attr}", getattr(state.cfg, attr), step, format="%.1f"
    )
    setattr(state.cfg, attr, value)


def page_tab(cfg: PlotterConfig):
    orange = THEMES[state.theme_name]["orange"]
    full_bed = cfg.page_name == placement.FULL_BED
    if begin_form("page_form"):
        form_row("Size")
        if imgui.begin_combo("##page", _page_choice_text(cfg, cfg.page_name)):
            for name in placement.PAGE_CHOICES:
                if imgui.selectable(
                    _page_choice_text(cfg, name), name == cfg.page_name
                )[0]:
                    if name == placement.CUSTOM:  # Start from the page in use
                        cfg.page_w, cfg.page_h = placement.page_size(cfg)
                    cfg.page_name = name
            imgui.end_combo()
        if cfg.page_name == placement.CUSTOM:
            _number("Width (mm)", "page_w", 10.0)
            _number("Height (mm)", "page_h", 10.0)
        elif cfg.page_name in placement.PAPER_SIZES:
            form_row("Orientation")
            if imgui.radio_button("Landscape", cfg.page_landscape):
                cfg.page_landscape = True
            same_line_if_fits(checkbox_width("Portrait"))
            if imgui.radio_button("Portrait", not cfg.page_landscape):
                cfg.page_landscape = False
        if not full_bed:
            _number("Left (mm)", "page_x", 5.0)
            _number("Bottom (mm)", "page_y", 5.0)
        _margin_rows(cfg)
        imgui.end_table()

    if not full_bed:
        clicked = button_row(["Corner X0 Y0", "Centre on Bed"])
        if clicked == "Corner X0 Y0":
            cfg.page_x = cfg.page_y = 0.0
        elif clicked == "Centre on Bed":
            width, height = placement.page_size(cfg)
            cfg.page_x = max(0.0, (cfg.bed_width - width) / 2)
            cfg.page_y = max(0.0, (cfg.bed_height - height) / 2)

    area = placement.draw_rect(cfg)
    if area:
        muted(f"Drawing area: {area[2] - area[0]:.1f} x {area[3] - area[1]:.1f} mm")
    else:
        colored_text(orange, "No drawing area. Change the page position or the margin.")
    if not placement.page_fits_bed(cfg):
        colored_text(
            orange, "The page goes off the bed. Only the part on the bed is drawn."
        )

    imgui.separator_text("Machine bed")
    if begin_form("bed_form"):
        _number("Width (mm)", "bed_width", 10.0)
        _number("Height (mm)", "bed_height", 10.0)
        imgui.end_table()


def _margin_rows(cfg: PlotterConfig):
    """One margin for all sides, or one for each side."""
    values = [getattr(cfg, name) for name in MARGIN_FIELDS]
    same = max(values) - min(values) < 0.05
    form_row("Margins")
    linked = state.margins_linked and same  # Different values cannot be linked
    changed, linked = imgui.checkbox("Same on all sides##margins_linked", linked)
    if changed:
        state.margins_linked = linked
        if linked:  # Use the left value for all sides
            for name in MARGIN_FIELDS:
                setattr(cfg, name, cfg.margin_left)
    if linked:
        form_row("All sides (mm)")
        changed, value = imgui.input_float(
            "##margin_all", cfg.margin_left, 1.0, format="%.1f"
        )
        if changed:
            for name in MARGIN_FIELDS:
                setattr(cfg, name, value)
        return
    for label, name in (
        ("Left (mm)", "margin_left"),
        ("Top (mm)", "margin_top"),
        ("Right (mm)", "margin_right"),
        ("Bottom (mm)", "margin_bottom"),
    ):
        _number(label, name, 1.0)


def passes_section(cfg: PlotterConfig):
    """Two numbers for each SVG layer: the passes and the draw speed."""
    art = state.art
    if art is None or not art.layer_ids:
        return
    imgui.separator_text("Passes and speed")
    muted(
        "More passes put more ink on the paper. A lower speed also does this. "
        "100 % is the Draw feed of the Servo tab. "
        "Click Generate G-Code again after a change."
    )
    if not imgui.begin_table("passes_form", 3):
        return
    imgui.table_setup_column("Layer", imgui.TableColumnFlags_.width_fixed)
    imgui.table_setup_column("Passes", imgui.TableColumnFlags_.width_stretch)
    imgui.table_setup_column("Speed (%)", imgui.TableColumnFlags_.width_stretch)
    imgui.table_headers_row()
    size = imgui.get_frame_height()
    for index, (layer_id, (color_text, _)) in enumerate(zip(art.layer_ids, art.layers)):
        rgba = (color_text and hex_to_rgba(color_text)) or LAYER_PALETTE[
            index % len(LAYER_PALETTE)
        ]
        imgui.table_next_row()
        imgui.table_next_column()
        top = imgui.get_cursor_pos_y()
        imgui.set_cursor_pos_y(top + size * 0.2)  # Centre the swatch in the row
        imgui.color_button(
            f"##swatch{layer_id}",
            imgui.ImVec4(*rgba),
            imgui.ColorEditFlags_.no_tooltip,
            imgui.ImVec2(size * 0.6, size * 0.6),
        )
        imgui.same_line()
        imgui.set_cursor_pos_y(top)
        imgui.align_text_to_frame_padding()
        imgui.text(f"Layer {layer_id}")
        imgui.table_next_column()
        imgui.set_next_item_width(-1)
        changed, value = imgui.input_int(
            f"##passes{layer_id}", cfg.layer_repeats.get(layer_id, 1), 1, 1
        )
        if changed:
            value = max(1, min(MAX_PASSES, value))
            if value > 1:
                cfg.layer_repeats[layer_id] = value
            else:
                cfg.layer_repeats.pop(layer_id, None)
        imgui.table_next_column()
        imgui.set_next_item_width(-1)
        changed, value = imgui.input_int(
            f"##speed{layer_id}", cfg.layer_speeds.get(layer_id, 100), 10, 10
        )
        if changed:
            value = max(MIN_SPEED, min(MAX_SPEED, value))
            if value != 100:
                cfg.layer_speeds[layer_id] = value
            else:
                cfg.layer_speeds.pop(layer_id, None)
    imgui.end_table()


def drawing_tab(cfg: PlotterConfig):
    orange = THEMES[state.theme_name]["orange"]
    if state.art is None:
        muted(
            "Reading the SVG..."
            if state.art_loading
            else "Load an SVG to move, scale or turn it. A G-code file cannot be moved."
        )
        return
    placed = current_placement()
    cfg.auto_fit = wrapped_checkbox("Fit to drawing area", cfg.auto_fit)
    if begin_form("art_form"):
        form_row("Scale (%)")
        changed, value = imgui.input_float(
            "##art_scale", cfg.art_scale, 5.0, format="%.1f"
        )
        if changed:
            cfg.art_scale, cfg.auto_fit = value, False
        _number("Move X (mm)", "art_dx", 1.0)
        _number("Move Y (mm)", "art_dy", 1.0)
        form_row("Turn (deg)")
        changed, value = imgui.slider_float(
            "##art_angle", cfg.art_angle, -180.0, 180.0, "%.1f"
        )
        if changed:
            cfg.art_angle = wrap_angle(value)
        imgui.end_table()
    clicked = button_row(["Left 90", "Right 90", "Centre", "Reset"])
    if clicked == "Reset":
        cfg.art_angle = 0.0
        layout_action("Fit to Area")
    elif clicked:
        layout_action(clicked)

    if placed:
        x0, y0, x1, y1 = placed.bbox
        muted(f"Size: {x1 - x0:.1f} x {y1 - y0:.1f} mm. Move 0, 0 is the centre.")
        if placement.is_cut(placed, cfg):
            colored_text(
                orange,
                "Part of the drawing is outside the area. That part is not drawn.",
            )
    passes_section(cfg)


def servo_tab(cfg: PlotterConfig):
    if begin_form("servo_form"):
        form_row("Pen preset")
        if imgui.begin_combo("##preset", "Select preset..."):
            for name, values in list(state.presets.items()):
                if imgui.selectable(name, False)[0]:
                    apply_preset(name, values)
            imgui.end_combo()
        form_row("Pen up (M3 S)")
        _, cfg.pen_up_s = imgui.slider_int("##pen_up", cfg.pen_up_s, 0, 255)
        form_row("Pen down (M3 S)")
        _, cfg.pen_down_s = imgui.slider_int("##pen_down", cfg.pen_down_s, 0, 255)
        form_row("Dwell (s)")
        _, cfg.dwell_sec = imgui.input_float(
            "##dwell", cfg.dwell_sec, 0.05, format="%.2f"
        )
        form_row("Draw feed")
        _, cfg.draw_feed = imgui.input_int("##draw_feed", cfg.draw_feed, 100)
        form_row("Travel feed")
        _, cfg.travel_feed = imgui.input_int("##travel_feed", cfg.travel_feed, 100)
        imgui.end_table()

    imgui.separator()
    muted("Save these values as a preset:")
    state.preset_name_input, save = input_with_button(
        "##pname", state.preset_name_input, "Save Preset"
    )
    name = state.preset_name_input.strip()
    if save and name:
        state.presets[name] = {
            "pen_up_s": cfg.pen_up_s,
            "pen_down_s": cfg.pen_down_s,
            "dwell_sec": cfg.dwell_sec,
            "draw_feed": cfg.draw_feed,
            "travel_feed": cfg.travel_feed,
        }
        save_presets()
        state.log(f"Saved pen preset: {name}")


def pipeline_tab(cfg: PlotterConfig):
    if begin_form("output_form"):
        form_row("Output folder")
        cfg.output_dir, browse = input_with_button(
            "##out_dir", cfg.output_dir, "Browse"
        )
        if browse:
            trigger_browse("dir")
        imgui.end_table()
    cfg.linemerge = wrapped_checkbox("linemerge (join paths)", cfg.linemerge)
    cfg.linesort = wrapped_checkbox("linesort (optimize travel)", cfg.linesort)
    cfg.reloop = wrapped_checkbox("reloop (randomize seams)", cfg.reloop)
    imgui.begin_disabled(not OCCULT_AVAILABLE)
    cfg.occult = wrapped_checkbox("occult (hidden-line removal)", cfg.occult)
    imgui.end_disabled()
    if not OCCULT_AVAILABLE:
        muted("Install the vpype-occult package to use occult.")
    cfg.splitall = wrapped_checkbox("splitall (split all segments)", cfg.splitall)
    cfg.return_zero = wrapped_checkbox("Return to X0 Y0", cfg.return_zero)
    cfg.split_layers = wrapped_checkbox("Split layers to files", cfg.split_layers)
    cfg.auto_clean_pen = wrapped_checkbox(
        "Auto-clean pen at layer start", cfg.auto_clean_pen
    )
    imgui.separator()
    if begin_form("pipeline_form"):
        for label, attr in (
            ("Park X (mm)", "park_x"),
            ("Park Y (mm)", "park_y"),
            ("Clean X (mm)", "clean_x"),
            ("Clean Y (mm)", "clean_y"),
        ):
            form_row(label)
            _, value = imgui.input_float(
                f"##{attr}", getattr(cfg, attr), 5.0, format="%.1f"
            )
            setattr(cfg, attr, value)
        imgui.end_table()


def pi_tab(cfg: PlotterConfig):
    if begin_form("pi_form"):
        form_row("URL")
        _, cfg.pi_server_url = imgui.input_text("##url", cfg.pi_server_url)
        imgui.end_table()
    state.pi.poll_enabled = wrapped_checkbox(
        "Live poll and viewport crosshair", state.pi.poll_enabled
    )
    if state.pi.poll_enabled:
        muted(f"State: {state.pi.machine_state}")
        muted(f"Position: X {state.pi.wpos[0]:.1f}   Y {state.pi.wpos[1]:.1f}")
        muted(f"Lines: {state.pi.sent} / {state.pi.total}")
        if state.pi.total and state.pi.eta_s is not None:
            muted(
                f"Time left: about {format_duration(state.pi.eta_s)}"
                f" (done at {format_finish(state.pi.eta_s)})"
            )
        if state.pi.paused:
            muted("Paused. Click Resume to go on.")
        if state.pi.alarm:
            colored_text(THEMES[state.theme_name]["orange"], state.pi.alarm)

    imgui.separator()
    clicked = button_row(["Start", "Trace"])
    if clicked:
        run_in_background(pi_post_worker, "/start" if clicked == "Start" else "/trace")
    clicked = button_row(["Pen Change (Park)", "Clean / Prime Pen"])
    if clicked == "Pen Change (Park)":
        run_in_background(
            pi_post_worker, "/pen/change", {"x": cfg.park_x, "y": cfg.park_y}
        )
    elif clicked == "Clean / Prime Pen":
        run_in_background(
            pi_post_worker, "/pen/clean", {"x": cfg.clean_x, "y": cfg.clean_y}
        )
