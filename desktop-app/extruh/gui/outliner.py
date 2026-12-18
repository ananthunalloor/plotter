"""The outliner window: layers, export and Pi upload."""

from pathlib import Path

from imgui_bundle import imgui

from ..files import trigger_browse
from ..pi_client import upload_to_pi_worker
from ..state import any_stale, remember_layer_color, remember_layer_order, state
from ..theme import THEMES
from ..util import format_duration, run_in_background
from .widgets import button_row, button_row_height, colored_text, muted, shorten


def gui_outliner():
    cfg = state.cfg
    imgui.separator_text("Scene / Layers")
    clicked = button_row(["Load SVG", "Load G-Code", "Clear"])
    if clicked == "Load SVG":
        trigger_browse("svg")
    elif clicked == "Load G-Code":
        trigger_browse("gcode")
    elif clicked == "Clear":
        with state.lock:
            state.layers.clear()

    if cfg.svg_path:
        muted(f"SVG: {Path(cfg.svg_path).name}")
    imgui.separator()

    # The layer list scrolls. The export buttons stay at the bottom.
    export_labels = ["Save G-Code As...", "Export Layers..."]
    footer = (
        button_row_height(export_labels) + imgui.get_style().item_spacing.y
        if state.layers
        else 0.0
    )
    imgui.begin_child("layer_list", imgui.ImVec2(0, -footer), imgui.ChildFlags_.borders)
    swap_pair: tuple[int, int] | None = None
    with state.lock:
        count = len(state.layers)
        if count == 0:
            muted("No toolpaths loaded.")
        for i, layer in enumerate(state.layers):
            imgui.push_id(i)
            _, layer.visible = imgui.checkbox("##vis", layer.visible)
            imgui.same_line()
            changed_col, new_col = imgui.color_edit4(
                "##col",
                list(layer.color),
                imgui.ColorEditFlags_.no_inputs | imgui.ColorEditFlags_.no_label,
            )
            if changed_col:
                layer.color = (new_col[0], new_col[1], new_col[2], new_col[3])
                remember_layer_color(layer)
            imgui.same_line()
            imgui.align_text_to_frame_padding()
            imgui.text(
                shorten(f"{i + 1}. {layer.name}", imgui.get_content_region_avail().x)
            )
            if imgui.is_item_hovered():
                imgui.set_tooltip(layer.name)

            stale = layer.is_stale(cfg)
            off = ("Up",) if i == 0 else ()
            off += ("Down",) if i == count - 1 else ()
            off += ("Save", "Send Pi") if stale else ()
            action = button_row(["Up", "Down", "Save", "Send Pi"], disabled=off)
            if action == "Up":
                swap_pair = (i, i - 1)
            elif action == "Down":
                swap_pair = (i, i + 1)
            elif action == "Save":
                trigger_browse("save_gcode", layer)
            elif action == "Send Pi":
                run_in_background(
                    upload_to_pi_worker, layer.filepath, cfg.pi_server_url
                )

            muted(
                f"Draw {layer.draw_mm / 1000:.2f} m   Travel {layer.travel_mm / 1000:.2f} m   "
                f"Lifts {layer.pen_lifts}   ETA {format_duration(layer.eta_seconds(cfg))}"
            )
            if stale:
                colored_text(
                    THEMES[state.theme_name]["orange"],
                    "Out of date. Press Generate G-Code.",
                )
            if layer.outside_bed(cfg):
                colored_text(
                    THEMES[state.theme_name]["orange"],
                    "Warning: draws outside the bed.",
                )
            imgui.separator()
            imgui.pop_id()

        if swap_pair is not None:
            a, b = swap_pair
            state.layers[a], state.layers[b] = state.layers[b], state.layers[a]
            remember_layer_order()  # Generate G-Code keeps this order
    imgui.end_child()

    if state.layers:
        clicked = button_row(
            export_labels, disabled=tuple(export_labels) if any_stale() else ()
        )
        if clicked == export_labels[0]:
            trigger_browse("save_gcode", None)
        elif clicked == export_labels[1]:
            trigger_browse("export_dir")
