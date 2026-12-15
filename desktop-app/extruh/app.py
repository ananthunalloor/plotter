"""Window and docking layout, and the main loop."""

import threading

from imgui_bundle import hello_imgui, imgui, immapp

from .gui.console import gui_console
from .gui.menus import show_menus
from .gui.outliner import gui_outliner
from .gui.picker import gui_global
from .gui.properties import gui_properties
from .gui.statusbar import show_status
from .gui.viewport import gui_viewport
from .pi_client import pi_poll_loop
from .state import load_presets
from .theme import apply_theme


def main():
    load_presets()
    threading.Thread(target=pi_poll_loop, daemon=True).start()

    runner_params = hello_imgui.RunnerParams()
    runner_params.app_window_params.window_title = (
        "ExtruH Studio — Blender-Style Plotter Suite"
    )
    runner_params.app_window_params.window_geometry.size = (1320, 820)

    win_params = runner_params.imgui_window_params
    win_params.default_imgui_window_type = (
        hello_imgui.DefaultImGuiWindowType.provide_full_screen_dock_space
    )
    win_params.show_menu_bar = True
    win_params.show_menu_app = False
    win_params.show_menu_view = True
    win_params.show_status_bar = True
    win_params.show_status_fps = False  # It covers the status text in a narrow window
    # The app has its own "Design Theme" menu. A theme that Hello ImGui saved
    # in the .ini file must not replace the app theme and padding.
    win_params.show_menu_view_themes = False
    win_params.remember_theme = False
    win_params.remember_status_bar_settings = False

    runner_params.callbacks.setup_imgui_style = lambda: apply_theme("Midnight Slate")
    runner_params.callbacks.show_gui = gui_global
    runner_params.callbacks.show_menus = show_menus
    runner_params.callbacks.show_status = show_status

    split_right = hello_imgui.DockingSplit()
    split_right.initial_dock = "MainDockSpace"
    split_right.new_dock = "RightTop"
    split_right.direction = imgui.Dir_.right
    split_right.ratio = 0.29

    split_props = hello_imgui.DockingSplit()
    split_props.initial_dock = "RightTop"
    split_props.new_dock = "RightBottom"
    split_props.direction = imgui.Dir_.down
    split_props.ratio = 0.50

    split_bottom = hello_imgui.DockingSplit()
    split_bottom.initial_dock = "MainDockSpace"
    split_bottom.new_dock = "BottomConsole"
    split_bottom.direction = imgui.Dir_.down
    split_bottom.ratio = 0.22

    w_vp = hello_imgui.DockableWindow()
    w_vp.label = "2D Viewport"
    w_vp.dock_space_name = "MainDockSpace"
    w_vp.gui_function = gui_viewport
    # The canvas fills the panel, and the mouse wheel is for zoom
    w_vp.imgui_window_flags = (
        imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
    )

    w_outliner = hello_imgui.DockableWindow()
    w_outliner.label = "Outliner"
    w_outliner.dock_space_name = "RightTop"
    w_outliner.gui_function = gui_outliner

    w_props = hello_imgui.DockableWindow()
    w_props.label = "Properties"
    w_props.dock_space_name = "RightBottom"
    w_props.gui_function = gui_properties

    w_console = hello_imgui.DockableWindow()
    w_console.label = "Console"
    w_console.dock_space_name = "BottomConsole"
    w_console.gui_function = gui_console

    runner_params.docking_params.docking_splits = [
        split_right,
        split_props,
        split_bottom,
    ]
    # A new name, so that a layout saved by an older version does not replace this one.
    # Changes that the user makes to this layout are still saved.
    runner_params.docking_params.layout_name = "Default v2"
    runner_params.docking_params.dockable_windows = [
        w_vp,
        w_outliner,
        w_props,
        w_console,
    ]

    immapp.run(runner_params)
