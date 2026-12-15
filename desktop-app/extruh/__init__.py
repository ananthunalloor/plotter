"""ExtruH Studio: desktop app for the ExtruH A3 pen plotter.

Start it with `uv run main.py` in the desktop-app folder.

Modules, from the bottom to the top. A module imports only from the ones above it:
  constants, util, colors, placement  no dependency on the app
  models, state, theme                settings, the one AppState object, themes
  gcode, pipeline, pi_client, files   G-code, vpype, Pi server, file dialogs
  gui/*                               the ImGui windows
  app                                 window layout and main loop
"""
