"""The design themes and the ImGui style."""

from imgui_bundle import imgui

from .state import state


THEMES = {
    "Blender Dark": {
        "window_bg": (0.19, 0.19, 0.19, 1.0),
        "child_bg": (0.15, 0.15, 0.15, 1.0),
        "frame_bg": (0.25, 0.25, 0.25, 1.0),
        "frame_hover": (0.31, 0.31, 0.31, 1.0),
        "header": (0.24, 0.24, 0.24, 1.0),
        "accent": (0.28, 0.45, 0.70, 1.0),
        "accent_hover": (0.34, 0.53, 0.80, 1.0),
        "orange": (0.90, 0.50, 0.14, 1.0),
        "text": (0.90, 0.90, 0.90, 1.0),
        "text_dim": (0.58, 0.58, 0.58, 1.0),
        "border": (0.11, 0.11, 0.11, 1.0),
        "vp_bg": (0.12, 0.12, 0.12, 1.0),
        "vp_paper": (0.16, 0.16, 0.17, 1.0),
        "vp_grid": (0.22, 0.22, 0.23, 0.8),
        "vp_travel": (0.85, 0.45, 0.15, 0.25),
    },
    "Midnight Slate": {
        "window_bg": (0.11, 0.12, 0.15, 1.0),
        "child_bg": (0.08, 0.09, 0.12, 1.0),
        "frame_bg": (0.16, 0.18, 0.22, 1.0),
        "frame_hover": (0.21, 0.24, 0.30, 1.0),
        "header": (0.15, 0.17, 0.21, 1.0),
        "accent": (0.18, 0.62, 0.72, 1.0),
        "accent_hover": (0.24, 0.72, 0.82, 1.0),
        "orange": (0.95, 0.65, 0.18, 1.0),
        "text": (0.92, 0.94, 0.97, 1.0),
        "text_dim": (0.55, 0.60, 0.68, 1.0),
        "border": (0.06, 0.07, 0.09, 1.0),
        "vp_bg": (0.07, 0.08, 0.10, 1.0),
        "vp_paper": (0.11, 0.12, 0.15, 1.0),
        "vp_grid": (0.17, 0.20, 0.25, 0.85),
        "vp_travel": (0.95, 0.65, 0.20, 0.25),
    },
    "Studio Light": {
        "window_bg": (0.86, 0.86, 0.86, 1.0),
        "child_bg": (0.81, 0.81, 0.81, 1.0),
        "frame_bg": (0.94, 0.94, 0.94, 1.0),
        "frame_hover": (0.98, 0.98, 0.98, 1.0),
        "header": (0.78, 0.78, 0.78, 1.0),
        "accent": (0.22, 0.46, 0.78, 1.0),
        "accent_hover": (0.28, 0.54, 0.88, 1.0),
        "orange": (0.88, 0.44, 0.10, 1.0),
        "text": (0.12, 0.12, 0.12, 1.0),
        "text_dim": (0.42, 0.42, 0.42, 1.0),
        "border": (0.68, 0.68, 0.68, 1.0),
        "vp_bg": (0.75, 0.76, 0.78, 1.0),
        "vp_paper": (0.97, 0.97, 0.96, 1.0),
        "vp_grid": (0.85, 0.86, 0.88, 0.9),
        "vp_travel": (0.85, 0.40, 0.10, 0.30),
    },
}


def apply_theme(name: str | None = None):
    if name:
        state.theme_name = name
    t = THEMES[state.theme_name]
    s = imgui.get_style()

    # Start from a complete palette, so no colors stay from another theme
    if state.theme_name == "Studio Light":
        imgui.style_colors_light()
    else:
        imgui.style_colors_dark()

    s.window_rounding = 4.0
    s.child_rounding = 4.0
    s.frame_rounding = 4.0
    s.popup_rounding = 4.0
    s.grab_rounding = 3.0
    s.tab_rounding = 4.0
    s.scrollbar_rounding = 6.0
    s.window_padding = imgui.ImVec2(12, 10)
    s.frame_padding = imgui.ImVec2(8, 5)
    s.item_spacing = imgui.ImVec2(8, 7)
    s.item_inner_spacing = imgui.ImVec2(8, 4)
    s.cell_padding = imgui.ImVec2(4, 3)
    s.scrollbar_size = 14.0
    s.window_border_size = 1.0
    s.child_border_size = 1.0
    s.frame_border_size = 0.0

    def c(rgba):
        return imgui.ImVec4(*rgba)

    Col = imgui.Col_
    s.set_color_(Col.window_bg, c(t["window_bg"]))
    s.set_color_(Col.child_bg, c(t["child_bg"]))
    s.set_color_(Col.popup_bg, c(t["window_bg"]))
    s.set_color_(Col.border, c(t["border"]))
    s.set_color_(Col.separator, c(t["frame_hover"]))
    s.set_color_(Col.frame_bg, c(t["frame_bg"]))
    s.set_color_(Col.frame_bg_hovered, c(t["frame_hover"]))
    s.set_color_(Col.frame_bg_active, c(t["accent"]))
    s.set_color_(Col.title_bg, c(t["child_bg"]))
    s.set_color_(Col.title_bg_active, c(t["header"]))
    s.set_color_(Col.title_bg_collapsed, c(t["child_bg"]))
    s.set_color_(Col.menu_bar_bg, c(t["child_bg"]))
    s.set_color_(Col.header, c(t["header"]))
    s.set_color_(Col.header_hovered, c(t["accent"]))
    s.set_color_(Col.header_active, c(t["accent_hover"]))
    s.set_color_(Col.button, c(t["frame_bg"]))
    s.set_color_(Col.button_hovered, c(t["accent"]))
    s.set_color_(Col.button_active, c(t["accent_hover"]))
    s.set_color_(Col.tab, c(t["child_bg"]))
    s.set_color_(Col.tab_hovered, c(t["accent_hover"]))
    s.set_color_(Col.tab_selected, c(t["accent"]))
    s.set_color_(Col.tab_dimmed, c(t["child_bg"]))
    s.set_color_(Col.tab_dimmed_selected, c(t["header"]))
    s.set_color_(Col.check_mark, c(t["orange"]))
    s.set_color_(Col.slider_grab, c(t["accent"]))
    s.set_color_(Col.slider_grab_active, c(t["orange"]))
    s.set_color_(Col.text, c(t["text"]))
    s.set_color_(Col.text_disabled, c(t["text_dim"]))
