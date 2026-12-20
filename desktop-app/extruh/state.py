"""The one AppState object, the pen presets and the stale-layer check."""

import json
import threading
from dataclasses import dataclass, field

from imgui_bundle import portable_file_dialogs as pfd

from . import placement
from .constants import DEFAULT_PRESETS, MAX_LOG_LINES, PRESETS_FILE
from .history import LayoutHistory
from .models import (
    FallbackPickerState,
    GCodeLayerPreview,
    PiLiveState,
    PlotterConfig,
    ViewportState,
)


@dataclass
class AppState:
    cfg: PlotterConfig = field(default_factory=PlotterConfig)
    vp: ViewportState = field(default_factory=ViewportState)
    pi: PiLiveState = field(default_factory=PiLiveState)
    picker: FallbackPickerState = field(default_factory=FallbackPickerState)
    presets: dict[str, dict] = field(default_factory=lambda: dict(DEFAULT_PRESETS))
    preset_name_input: str = "Custom Pen"
    margins_linked: bool = True  # Page tab: one margin for all sides
    theme_name: str = "Blender Dark"
    logs: list[str] = field(
        default_factory=lambda: [
            "[ExtruH Studio] Ready. Load an SVG or .gcode file to preview."
        ]
    )
    copy_feedback_until: float = 0.0
    is_running: bool = False
    dialog_busy: bool = False
    layers: list[GCodeLayerPreview] = field(default_factory=list)
    # SVG layer numbers in the order that the user chose with Up and Down.
    # Generate G-Code keeps this order. A new SVG file clears it.
    layer_order: list[int] = field(default_factory=list)
    # The pen colour that the user chose for each SVG layer number. A new SVG clears it.
    layer_colors: dict[int, tuple] = field(default_factory=dict)
    project_path: str = ""  # The project file that Save Project writes to
    history: LayoutHistory = field(default_factory=LayoutHistory)  # Undo and redo
    art: placement.Artwork | None = None  # The loaded SVG, for the layout view
    art_loading: str = ""  # Path of the SVG that is read now
    open_svg_dialog: pfd.open_file | None = None
    open_gcode_dialog: pfd.open_file | None = None
    select_dir_dialog: pfd.select_folder | None = None
    save_gcode_dialog: pfd.save_file | None = None
    export_dir_dialog: pfd.select_folder | None = None
    open_project_dialog: pfd.open_file | None = None
    save_project_dialog: pfd.save_file | None = None
    pending_save_layer: GCodeLayerPreview | None = None  # None = all visible layers
    lock: threading.RLock = field(default_factory=threading.RLock)

    def log(self, msg: str):
        with self.lock:
            self.logs.append(msg)
            del self.logs[:-MAX_LOG_LINES]


state = AppState()


def load_presets():
    if PRESETS_FILE.is_file():
        try:
            data = json.loads(PRESETS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                state.presets.update(data)
        except Exception as e:
            state.log(f"[WARN] Could not load presets: {e}")


def save_presets():
    try:
        PRESETS_FILE.write_text(json.dumps(state.presets, indent=2), encoding="utf-8")
    except Exception as e:
        state.log(f"[ERROR] Could not save presets: {e}")


def any_stale() -> bool:
    with state.lock:
        return any(l.visible and l.is_stale(state.cfg) for l in state.layers)


def remember_layer_order():
    """Save the order of the layers in the Outliner. Call it after the user moves a layer."""
    with state.lock:
        ids = [l.layer_id for l in state.layers if l.layer_id is not None]
        # A layer that is not in the list now (cut off by the page) keeps its place at the end
        state.layer_order = ids + [i for i in state.layer_order if i not in ids]


def apply_layer_order(layers: list[GCodeLayerPreview]) -> list[GCodeLayerPreview]:
    """Sort new layers in the order that the user chose. Layers that are not known go to the end."""
    with state.lock:
        rank = {layer_id: n for n, layer_id in enumerate(state.layer_order)}
    return sorted(
        layers,
        key=lambda l: (
            rank.get(l.layer_id, len(rank)),
            l.layer_id if l.layer_id is not None else 0,
        ),
    )


def remember_layer_color(layer: GCodeLayerPreview):
    """Save the pen colour of a layer. Generate G-Code gives it back to the layer."""
    if layer.layer_id is not None:
        with state.lock:
            state.layer_colors[layer.layer_id] = tuple(layer.color)


def apply_layer_colors(layers: list[GCodeLayerPreview]):
    with state.lock:
        for layer in layers:
            color = state.layer_colors.get(layer.layer_id)
            if color is not None:
                layer.color = color
