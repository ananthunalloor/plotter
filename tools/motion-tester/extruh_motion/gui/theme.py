"""Colours and spacing of the window."""

from imgui_bundle import imgui


def apply_clean_style():
    s = imgui.get_style()
    s.window_padding = imgui.ImVec2(12, 12)
    s.frame_padding = imgui.ImVec2(8, 5)
    s.item_spacing = imgui.ImVec2(8, 8)
    s.cell_padding = imgui.ImVec2(10, 6)
    s.window_rounding = 4.0
    s.child_rounding = 4.0
    s.frame_rounding = 4.0
    s.grab_rounding = 3.0
    s.frame_border_size = 1.0
    s.child_border_size = 1.0

    Col = imgui.Col_
    s.set_color_(Col.window_bg, imgui.ImVec4(0.09, 0.10, 0.12, 1.0))
    s.set_color_(Col.child_bg, imgui.ImVec4(0.06, 0.07, 0.09, 1.0))
    s.set_color_(Col.popup_bg, imgui.ImVec4(0.11, 0.13, 0.16, 1.0))
    s.set_color_(Col.border, imgui.ImVec4(0.18, 0.21, 0.26, 1.0))
    s.set_color_(Col.frame_bg, imgui.ImVec4(0.13, 0.15, 0.19, 1.0))
    s.set_color_(Col.frame_bg_hovered, imgui.ImVec4(0.18, 0.21, 0.27, 1.0))
    s.set_color_(Col.button, imgui.ImVec4(0.15, 0.18, 0.23, 1.0))
    s.set_color_(Col.button_hovered, imgui.ImVec4(0.20, 0.38, 0.52, 1.0))
    s.set_color_(Col.button_active, imgui.ImVec4(0.16, 0.50, 0.68, 1.0))
