#!/usr/bin/env python3
"""

ExtruH Studio — Blender-Inspired Desktop App for ExtruH A3 Pen Plotter
Stack: Python + uv + imgui-bundle (hello_imgui docking) + vpype + vpype-gcode
Features:
  - Multi-panel Blender-style docking workspace (2D Viewport, Outliner, Properties, Console)
  - 3 switchable Blender-inspired design themes (Blender Dark, Midnight Slate, Studio Light)
  - Interactive 2D A3 Bed Viewport (pan/zoom, mm grid, X/Y axes, per-layer G-code toolpaths)
  - Animated Toolpath Timeline Scrubber (0-100% playback with simulated pen head)
  - Plot Time & Ink Distance Estimator (draw mm, travel mm, pen lifts, ETA)
  - Pen Presets (JSON save/load for Micron, Sharpie, Fountain Pen, etc.)
  - Live Pi Zero W Machine Control & real-time pen crosshair overlay
  - WSL-safe file/folder picker + Console Copy/Clear Log
"""

from extruh.app import main

if __name__ == "__main__":
    main()
