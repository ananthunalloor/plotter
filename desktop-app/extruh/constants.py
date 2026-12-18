"""Fixed values that other modules share."""

from importlib.metadata import entry_points
from pathlib import Path


PRESETS_FILE = (
    Path(__file__).resolve().parent.parent / "pen_presets.json"
)  # In desktop-app, next to main.py

DEFAULT_PRESETS = {
    "Sakura Micron 0.3": {
        "pen_up_s": 120,
        "pen_down_s": 40,
        "dwell_sec": 0.15,
        "draw_feed": 2200,
        "travel_feed": 4000,
    },
    "Sharpie Fine": {
        "pen_up_s": 120,
        "pen_down_s": 45,
        "dwell_sec": 0.12,
        "draw_feed": 2800,
        "travel_feed": 4500,
    },
    "Fountain Pen": {
        "pen_up_s": 125,
        "pen_down_s": 38,
        "dwell_sec": 0.22,
        "draw_feed": 1500,
        "travel_feed": 3500,
    },
}

MAX_LOG_LINES = 1000
MAX_PASSES = 20  # The most passes that one layer can have
CLEAN_MARKER = "; --- Pen Clean / Prime ---"
PATH_MARKER = "; path"  # Written before each line of the drawing
# The "occult" step needs the vpype-occult plugin.
OCCULT_AVAILABLE = any(
    ep.name == "occult" for ep in entry_points(group="vpype.plugins")
)
