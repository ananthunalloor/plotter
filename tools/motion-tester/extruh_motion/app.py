"""Start the window."""

from imgui_bundle import hello_imgui, immapp

from .actions import refresh_ports
from .gui import gui
from .gui.theme import apply_clean_style
from .state import ctrl


def main():
    refresh_ports()
    params = hello_imgui.RunnerParams()
    params.app_window_params.window_title = "ExtruH Direct USB Motion Tester"
    params.app_window_params.window_geometry.size = (1100, 840)
    params.callbacks.show_gui = gui
    params.callbacks.setup_imgui_style = apply_clean_style
    params.fps_idling.fps_idle = 15.0
    immapp.run(params)
    ctrl.disconnect()
