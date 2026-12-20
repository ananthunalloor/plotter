"""Data classes: the settings, the G-code layers and the state of the viewport."""

import math
from dataclasses import dataclass, field
from pathlib import Path

from . import placement
from .constants import MARGIN_FIELDS, MAX_PASSES, MAX_SPEED, MIN_AREA_MM, MIN_SPEED
from .util import wrap_angle


@dataclass
class GCodeLayerPreview:
    name: str
    filepath: str
    visible: bool = True
    color: tuple[float, float, float, float] = (0.28, 0.65, 0.95, 1.0)
    # Segments: list of ((x1, y1), (x2, y2), is_draw)
    segments: list[tuple[tuple[float, float], tuple[float, float], bool]] = field(
        default_factory=list
    )
    draw_mm: float = 0.0
    travel_mm: float = 0.0
    pen_lifts: int = 0
    # Drawn area as (min_x, max_x, min_y, max_y). None if the pen never draws.
    bounds: tuple[float, float, float, float] | None = None
    # Page and drawing position when vpype made the file. None for a loaded G-code file.
    signature: tuple | None = None
    # Number of the SVG layer in vpype. None for a loaded G-code file or a combined file.
    layer_id: int | None = None

    def is_stale(self, cfg: "PlotterConfig") -> bool:
        """True if the drawing or the page moved after vpype made this layer."""
        return self.signature is not None and self.signature != placement.signature(cfg)

    def eta_seconds(self, cfg: "PlotterConfig") -> float:
        """Calculated on demand, so it follows the current feed and dwell settings."""
        feed = placement.layer_feed(cfg, self.layer_id)
        return (
            self.draw_mm / max(100, feed) * 60.0
            + self.travel_mm / max(100, cfg.travel_feed) * 60.0
            + self.pen_lifts * cfg.dwell_sec * 2.0
        )

    def outside_bed(self, cfg: "PlotterConfig") -> bool:
        if not self.bounds:
            return False
        x0, x1, y0, y1 = self.bounds
        return (
            x0 < -0.5
            or y0 < -0.5
            or x1 > cfg.bed_width + 0.5
            or y1 > cfg.bed_height + 0.5
        )


@dataclass
class PlotterConfig:
    svg_path: str = ""
    output_dir: str = str(Path.home() / "Desktop")
    pi_server_url: str = "http://extruh.local:5000"

    # ExtruH A3 defaults (mm)
    bed_width: float = 420.0
    bed_height: float = 297.0
    auto_fit: bool = True
    # Space between the page edge and the drawing area (mm)
    margin_left: float = 10.0
    margin_top: float = 10.0
    margin_right: float = 10.0
    margin_bottom: float = 10.0

    # Page on the bed. Bed coordinates: origin at X0 Y0, Y up.
    page_name: str = "A3"
    page_landscape: bool = True
    page_w: float = 297.0  # Only for the "Custom" page
    page_h: float = 210.0
    page_x: float = 0.0  # Lower-left corner of the page
    page_y: float = 0.0

    # Drawing on the page
    art_scale: float = 100.0  # Percent of the SVG size. auto_fit sets it.
    art_angle: float = 0.0  # Degrees, clockwise
    art_dx: float = 0.0  # Offset from the centre of the drawing area, mm
    art_dy: float = 0.0
    # Passes for each SVG layer number. A layer that is not here has 1 pass.
    layer_repeats: dict[int, int] = field(default_factory=dict)
    # Draw speed in percent of draw_feed for each SVG layer. A layer that is not here has 100.
    layer_speeds: dict[int, int] = field(default_factory=dict)

    # grblHAL Servo settings
    pen_up_s: int = 120
    pen_down_s: int = 40
    dwell_sec: float = 0.15
    draw_feed: int = 2500
    travel_feed: int = 4000
    return_zero: bool = True
    park_x: float = 210.0
    park_y: float = 10.0
    clean_x: float = 10.0
    clean_y: float = 10.0
    auto_clean_pen: bool = False

    # vpype pipeline options
    linemerge: bool = True
    linesort: bool = True
    reloop: bool = True
    occult: bool = False
    splitall: bool = False
    split_layers: bool = True


@dataclass
class ViewportState:
    zoom: float = 1.6  # pixels per mm
    pan_x: float = 40.0  # screen offset X
    pan_y: float = 40.0  # screen offset Y
    show_grid: bool = True
    show_travels: bool = True
    show_margins: bool = True
    cursor_mm: tuple[float, float] = (0.0, 0.0)
    needs_fit: bool = True
    auto_view: bool = True  # Refit on resize until the user pans or zooms
    canvas_key: tuple = ()
    scrub_pct: float = 1.0  # 0.0..1.0 timeline scrubber
    playing: bool = False
    view: str = "layout"  # "layout" (SVG on the page) or "toolpaths" (G-code)
    drag: dict | None = None  # Mouse operation on the canvas while the button is down
    signature: tuple = ()  # To see when the placement changes


@dataclass
class PiLiveState:
    poll_enabled: bool = False
    connected: bool = False
    machine_state: str = "Offline"
    wpos: tuple[float, float] = (0.0, 0.0)
    sent: int = 0
    total: int = 0
    paused: bool = False
    alarm: str = ""  # Plain text of the last alarm. Empty if there is none.
    eta_s: int | None = None  # Seconds left for the job. None if not known yet.


@dataclass
class FallbackPickerState:
    active: bool = False
    mode: str = "svg"  # "svg" | "gcode" | "dir" | "save_gcode" | "export_dir"
    current_dir: Path = field(default_factory=Path.home)
    selected_name: str = ""
    save_filename: str = "extruh_output.gcode"
    extensions: tuple[str, ...] = ()


def sanitize_config(cfg: PlotterConfig):
    """Keep the settings in a safe range. Bad values give bad G-code."""

    def clamp(v, low, high):
        return low if not math.isfinite(v) else min(max(v, low), high)

    cfg.bed_width = clamp(cfg.bed_width, 50.0, 2000.0)
    cfg.bed_height = clamp(cfg.bed_height, 50.0, 2000.0)
    if cfg.page_name not in placement.PAGE_CHOICES:
        cfg.page_name = "A3"
    cfg.page_w = clamp(cfg.page_w, 20.0, 2000.0)
    cfg.page_h = clamp(cfg.page_h, 20.0, 2000.0)
    cfg.page_x = clamp(cfg.page_x, 0.0, cfg.bed_width)
    cfg.page_y = clamp(cfg.page_y, 0.0, cfg.bed_height)
    width, height = placement.page_size(cfg)
    margins = {name: clamp(getattr(cfg, name), 0.0, 5000.0) for name in MARGIN_FIELDS}
    for first, second, size in (
        ("margin_left", "margin_right", width),
        ("margin_bottom", "margin_top", height),
    ):
        room = max(0.0, size - MIN_AREA_MM)
        total = margins[first] + margins[second]
        if total > room:  # Make both smaller by the same factor
            margins[first] *= room / total
            margins[second] *= room / total
    for name, value in margins.items():
        setattr(cfg, name, value)
    cfg.art_scale = clamp(cfg.art_scale, 1.0, 10000.0)
    cfg.art_angle = wrap_angle(cfg.art_angle)
    cfg.art_dx = clamp(cfg.art_dx, -2000.0, 2000.0)
    cfg.art_dy = clamp(cfg.art_dy, -2000.0, 2000.0)
    cfg.layer_repeats = {
        int(k): int(min(v, MAX_PASSES))
        for k, v in cfg.layer_repeats.items()
        if isinstance(v, int) and v > 1  # 1 pass is the normal case. Do not keep it.
    }
    cfg.layer_speeds = {
        int(k): int(clamp(v, MIN_SPEED, MAX_SPEED))
        for k, v in cfg.layer_speeds.items()
        if isinstance(v, (int, float)) and int(v) != 100  # 100 is the normal case
    }
    cfg.dwell_sec = clamp(cfg.dwell_sec, 0.0, 10.0)
    cfg.draw_feed = int(clamp(cfg.draw_feed, 100, 20000))
    cfg.travel_feed = int(clamp(cfg.travel_feed, 100, 20000))
    cfg.park_x = clamp(cfg.park_x, 0.0, cfg.bed_width)
    cfg.park_y = clamp(cfg.park_y, 0.0, cfg.bed_height)
    # The clean pattern is 12 x 6 mm
    cfg.clean_x = clamp(cfg.clean_x, 0.0, cfg.bed_width - 12.0)
    cfg.clean_y = clamp(cfg.clean_y, 0.0, cfg.bed_height - 6.0)
