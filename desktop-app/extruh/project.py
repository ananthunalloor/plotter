"""Project files: save the page, the drawing position, the settings and the layers.

A project file is a JSON text file with the extension ".extruh". It does not hold the
SVG itself. It holds the path of the SVG, so a moved SVG must be found again. This
module has no GUI code and does not use the app state.
"""

import json
import math
import os
from dataclasses import fields
from pathlib import Path

from .constants import MARGIN_FIELDS, MAX_PASSES, MAX_SPEED, MIN_SPEED
from .models import PlotterConfig, sanitize_config

FORMAT = "extruh-project"
VERSION = 1
EXTENSION = ".extruh"

# Not saved with the other settings. The SVG path and the passes have their own entry.
# The output folder and the Pi address belong to the computer.
SKIP = {"svg_path", "output_dir", "pi_server_url", "layer_repeats", "layer_speeds"}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def settings_to_dict(cfg: PlotterConfig) -> dict:
    return {f.name: getattr(cfg, f.name) for f in fields(cfg) if f.name not in SKIP}


def apply_settings(cfg: PlotterConfig, data: dict) -> list[str]:
    """Copy saved values into cfg. Returns the names of the values that were not used."""
    unused = []
    old_margin = data.get("margin_mm")  # Older files have one margin for all sides
    if isinstance(old_margin, (int, float)) and not isinstance(old_margin, bool):
        if not any(name in data for name in MARGIN_FIELDS):
            data = {**data, **dict.fromkeys(MARGIN_FIELDS, float(old_margin))}
    for f in fields(cfg):
        if f.name in SKIP or f.name not in data:
            continue
        old, new = getattr(cfg, f.name), data[f.name]
        number = isinstance(new, (int, float)) and not isinstance(new, bool)
        if isinstance(old, bool):
            ok = isinstance(new, bool)
        elif isinstance(old, int):
            ok = isinstance(new, int) and not isinstance(new, bool)
        elif isinstance(old, float):
            ok = number and math.isfinite(new)
            new = float(new) if ok else new
        else:
            ok = isinstance(new, type(old))
        if ok:
            setattr(cfg, f.name, new)
        else:
            unused.append(f.name)
    sanitize_config(cfg)
    return unused


# ---------------------------------------------------------------------------
# File content
# ---------------------------------------------------------------------------
def encode(
    cfg: PlotterConfig,
    project_path: Path,
    layer_order: list[int],
    layer_colors: dict[int, tuple],
) -> dict:
    svg = None
    if cfg.svg_path:
        relative = None
        try:
            relative = Path(
                os.path.relpath(cfg.svg_path, project_path.parent)
            ).as_posix()
        except ValueError:  # Another drive on Windows has no relative path
            pass
        svg = {"path": cfg.svg_path, "relative": relative}
    return {
        "format": FORMAT,
        "version": VERSION,
        "svg": svg,
        "settings": settings_to_dict(cfg),
        "layer_order": [int(i) for i in layer_order],
        "layer_repeats": {str(i): int(n) for i, n in cfg.layer_repeats.items()},
        "layer_speeds": {str(i): int(n) for i, n in cfg.layer_speeds.items()},
        "layer_colors": {
            str(i): [float(v) for v in c] for i, c in layer_colors.items()
        },
    }


def decode(text: str) -> dict:
    """Read the text of a project file. Raises ValueError with a plain message."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"This is not a project file ({e}).") from e
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("This is not an ExtruH project file.")
    version = data.get("version")
    if not isinstance(version, int) or version > VERSION:
        raise ValueError(
            "This project file is from a newer version of ExtruH Studio. Update the app."
        )
    if not isinstance(data.get("settings"), dict):
        raise ValueError("The project file has no settings.")
    return data


def layer_order_from(data: dict) -> list[int]:
    order = data.get("layer_order")
    if not isinstance(order, list):
        return []
    return [i for i in order if isinstance(i, int) and not isinstance(i, bool)]


def layer_repeats_from(data: dict) -> dict[int, int]:
    repeats = {}
    saved = data.get("layer_repeats")
    for key, value in saved.items() if isinstance(saved, dict) else ():
        try:
            passes = int(value)
            if passes > 1 and not isinstance(value, bool):
                repeats[int(key)] = min(passes, MAX_PASSES)
        except (TypeError, ValueError):
            continue  # Skip a bad entry. The other entries stay.
    return repeats


def layer_speeds_from(data: dict) -> dict[int, int]:
    speeds = {}
    saved = data.get("layer_speeds")
    for key, value in saved.items() if isinstance(saved, dict) else ():
        try:
            percent = int(value)
            if percent != 100 and not isinstance(value, bool):
                speeds[int(key)] = max(MIN_SPEED, min(percent, MAX_SPEED))
        except (TypeError, ValueError):
            continue  # Skip a bad entry. The other entries stay.
    return speeds


def layer_colors_from(data: dict) -> dict[int, tuple]:
    colors = {}
    saved = data.get("layer_colors")
    for key, value in saved.items() if isinstance(saved, dict) else ():
        try:
            rgba = tuple(float(v) for v in value)
            if len(rgba) == 4 and all(0.0 <= v <= 1.0 for v in rgba):
                colors[int(key)] = rgba
        except (TypeError, ValueError):
            continue  # Skip a bad entry. The other colours stay.
    return colors


def find_svg(data: dict, project_path: Path) -> Path | None:
    """The SVG of the project. The path next to the project file is tried first."""
    svg = data.get("svg")
    if not isinstance(svg, dict):
        return None
    relative, absolute = svg.get("relative"), svg.get("path")
    candidates = []
    if isinstance(relative, str) and relative:
        candidates.append(project_path.parent / relative)
    if isinstance(absolute, str) and absolute:
        candidates.append(Path(absolute))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def write(path: Path, data: dict):
    """Write the file in one step, so a crash does not leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".part")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(temp, path)
