"""The properties window."""

from dataclasses import replace

from imgui_bundle import imgui

from .. import placement
from ..models import sanitize_config
from ..pi_client import pi_post_worker
from ..pipeline import run_vpype_worker
from ..state import state
from ..util import run_in_background
from .tabs import drawing_tab, page_tab, pi_tab, pipeline_tab, servo_tab
from .widgets import muted


def _pi_stop_row():
    """Pause, Resume and ABORT. This row does not scroll, so it is always in view."""
    gap = imgui.get_style().item_spacing.x
    size = imgui.ImVec2((imgui.get_content_region_avail().x - gap * 2) / 3, 0)
    if imgui.button("Pause", size):
        run_in_background(pi_post_worker, "/pause")
    imgui.same_line()
    if imgui.button("Resume", size):
        run_in_background(pi_post_worker, "/resume")
    imgui.same_line()
    imgui.push_style_color(imgui.Col_.button, imgui.ImVec4(0.66, 0.20, 0.20, 1.0))
    imgui.push_style_color(
        imgui.Col_.button_hovered, imgui.ImVec4(0.82, 0.25, 0.25, 1.0)
    )
    imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(1.0, 1.0, 1.0, 1.0))
    if imgui.button("ABORT", size):
        run_in_background(pi_post_worker, "/abort")
    imgui.pop_style_color(3)


def gui_properties():
    cfg = state.cfg
    gap = imgui.get_style().item_spacing.y

    # The Generate button stays at the bottom. The tab content scrolls above it.
    hint = ""
    if state.is_running:
        hint = "Running vpype..."
    elif not cfg.svg_path:
        hint = "Load an SVG file first."
    elif placement.draw_rect(cfg) is None:
        hint = "No drawing area. Change the page or the margin."
    generate_h = imgui.get_frame_height() * 1.4
    footer = generate_h + gap * 2 + 1
    if hint:
        footer += (
            imgui.calc_text_size(hint, wrap_width=imgui.get_content_region_avail().x).y
            + gap
        )

    if imgui.begin_tab_bar("prop_tabs", imgui.TabBarFlags_.fitting_policy_scroll):
        for title, draw_tab in (
            ("Page", page_tab),
            ("Drawing", drawing_tab),
            ("Servo", servo_tab),
            ("Pipeline", pipeline_tab),
            ("Pi Server", pi_tab),
        ):
            if imgui.begin_tab_item(title)[0]:
                pinned = (
                    imgui.get_frame_height_with_spacing() if draw_tab is pi_tab else 0.0
                )
                imgui.begin_child(
                    f"tab_{title}",
                    imgui.ImVec2(0, -(footer + pinned)),
                    imgui.ChildFlags_.none,
                )
                draw_tab(cfg)
                imgui.end_child()
                if pinned:
                    _pi_stop_row()
                imgui.end_tab_item()
        imgui.end_tab_bar()

    imgui.separator()
    imgui.begin_disabled(
        state.is_running or not cfg.svg_path or placement.draw_rect(cfg) is None
    )
    if imgui.button("Generate G-Code (vpype)", imgui.ImVec2(-1, generate_h)):
        sanitize_config(cfg)
        state.is_running = True  # Set here, so a second click cannot start a second run
        run_in_background(
            run_vpype_worker, replace(cfg)
        )  # A copy: edits do not change this run
    imgui.end_disabled()
    if hint:
        muted(hint)
