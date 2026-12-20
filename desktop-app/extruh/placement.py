"""Page sizes and placement of the drawing on the bed. This module has no GUI code.

Two coordinate systems are in use. Both are in millimetres.
  bed:  origin at machine X0 Y0, Y up. This is the same as the G-code.
  doc:  origin at the top-left corner of the bed, Y down. This is the same as SVG and vpype.

The preview and the vpype pipeline both use the Placement from solve(). Thus the
G-code agrees with the screen.
"""

from __future__ import annotations

import cmath
import math
import shlex
import shutil
import tempfile
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import numpy as np

MM_PER_PX = 25.4 / 96.0  # vpype units are CSS pixels

# (short side, long side) in mm
PAPER_SIZES = {
    "A3": (297.0, 420.0),
    "A4": (210.0, 297.0),
    "A5": (148.0, 210.0),
    "A6": (105.0, 148.0),
    "Letter": (215.9, 279.4),
    "Legal": (215.9, 355.6),
}
FULL_BED = "Full bed"
CUSTOM = "Custom"
PAGE_CHOICES = (FULL_BED, *PAPER_SIZES, CUSTOM)

# More points than this make the preview slow. It does not change the G-code.
MAX_PREVIEW_POINTS = 60_000

Rect = tuple[float, float, float, float]  # (x0, y0, x1, y1)


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------
def page_size(cfg) -> tuple[float, float]:
    if cfg.page_name == FULL_BED:
        return cfg.bed_width, cfg.bed_height
    if cfg.page_name == CUSTOM:
        return cfg.page_w, cfg.page_h
    short, long = PAPER_SIZES.get(cfg.page_name, PAPER_SIZES["A3"])
    return (long, short) if cfg.page_landscape else (short, long)


def page_rect(cfg) -> Rect:
    """The page in bed coordinates."""
    width, height = page_size(cfg)
    x, y = (0.0, 0.0) if cfg.page_name == FULL_BED else (cfg.page_x, cfg.page_y)
    return x, y, x + width, y + height


def page_fits_bed(cfg) -> bool:
    x0, y0, x1, y1 = page_rect(cfg)
    return (
        x0 >= -0.01
        and y0 >= -0.01
        and x1 <= cfg.bed_width + 0.01
        and y1 <= cfg.bed_height + 0.01
    )


def margins(cfg) -> tuple[float, float, float, float]:
    """Left, top, right and bottom margin in mm. Top and bottom are as on the screen."""
    return cfg.margin_left, cfg.margin_top, cfg.margin_right, cfg.margin_bottom


def draw_rect(cfg) -> Rect | None:
    """The page without its margin, limited to the bed. None if nothing is left."""
    x0, y0, x1, y1 = page_rect(cfg)
    left, top, right, bottom = margins(cfg)
    x0, y0 = max(x0 + left, 0.0), max(y0 + bottom, 0.0)
    x1, y1 = min(x1 - right, cfg.bed_width), min(y1 - top, cfg.bed_height)
    if x1 - x0 < 1.0 or y1 - y0 < 1.0:
        return None
    return x0, y0, x1, y1


# ---------------------------------------------------------------------------
# Artwork (the SVG, as vpype reads it)
# ---------------------------------------------------------------------------
@dataclass(eq=False)  # Compare by identity, not by the point arrays
class Artwork:
    path: str
    mtime: float
    # One item for each vpype layer: (color text or None, polylines in doc mm)
    layers: list[tuple[str | None, list[np.ndarray]]]
    points: np.ndarray  # All points, for the size calculations
    # The vpype layer number of each item in layers
    layer_ids: list[int] = field(default_factory=list)

    @cached_property
    def preview(self) -> list[tuple[str | None, list[np.ndarray]]]:
        """The same lines with fewer points, if the drawing is very large."""
        step = math.ceil(len(self.points) / MAX_PREVIEW_POINTS)
        if step <= 1:
            return self.layers

        def thin(line):
            out = line[::step]
            return out if (len(line) - 1) % step == 0 else np.append(out, line[-1])

        return [(color, [thin(line) for line in lines]) for color, lines in self.layers]


def load_artwork(path: str) -> Artwork:
    """Read an SVG with the vpype "read" command, the same one that makes the G-code."""
    import vpype_cli  # Slow to import, so import it only when it is necessary

    source = Path(path)
    mtime = source.stat().st_mtime
    with tempfile.TemporaryDirectory(prefix="extruh_") as tmp:
        # A safe name: vpype reads {...} and %...% in arguments as expressions
        copy = Path(tmp) / "input.svg"
        shutil.copyfile(source, copy)
        document = vpype_cli.execute(
            f"read --quantization 0.3mm {shlex.quote(copy.as_posix())}"
        )

    layers = []
    layer_ids = []
    for layer_id in sorted(document.layers):
        collection = document.layers[layer_id]
        lines = [np.asarray(line) * MM_PER_PX for line in collection if len(line) > 1]
        if lines:
            color = collection.property("vp_color")
            layers.append((str(color) if color is not None else None, lines))
            layer_ids.append(layer_id)
    points = (
        np.concatenate([p for _, lines in layers for p in lines])
        if layers
        else np.array([], complex)
    )
    return Artwork(
        path=path, mtime=mtime, layers=layers, points=points, layer_ids=layer_ids
    )


# ---------------------------------------------------------------------------
# Placement
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Placement:
    scale: float
    angle: float  # Degrees, clockwise on the screen
    tx: float  # doc mm, applied after rotation and scale
    ty: float
    bbox: Rect  # The placed drawing, in bed coordinates

    def apply(self, line: np.ndarray) -> np.ndarray:
        """Source points to doc coordinates."""
        return line * (self.scale * cmath.exp(1j * math.radians(self.angle))) + complex(
            self.tx, self.ty
        )

    @property
    def center(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.bbox
        return (x0 + x1) / 2, (y0 + y1) / 2


def solve(points: np.ndarray, cfg) -> Placement | None:
    """Find the scale and position of the drawing. None if there is nothing to place."""
    area = draw_rect(cfg)
    if area is None or len(points) == 0:
        return None
    rotated = points * cmath.exp(1j * math.radians(cfg.art_angle))
    min_x, max_x = float(rotated.real.min()), float(rotated.real.max())
    min_y, max_y = float(rotated.imag.min()), float(rotated.imag.max())
    width, height = max_x - min_x, max_y - min_y

    ax0, ay0, ax1, ay1 = area
    if cfg.auto_fit:
        ratios = [
            a / s for a, s in ((ax1 - ax0, width), (ay1 - ay0, height)) if s > 1e-9
        ]
        # A very small reserve keeps the outer lines off the crop edge
        scale = min(ratios) * 0.9999 if ratios else 1.0
    else:
        scale = cfg.art_scale / 100.0

    center_x = (ax0 + ax1) / 2 + cfg.art_dx
    center_y = (ay0 + ay1) / 2 + cfg.art_dy
    tx = center_x - scale * (min_x + max_x) / 2
    ty = (cfg.bed_height - center_y) - scale * (min_y + max_y) / 2
    half_w, half_h = width * scale / 2, height * scale / 2
    return Placement(
        scale=scale,
        angle=cfg.art_angle,
        tx=tx,
        ty=ty,
        bbox=(
            center_x - half_w,
            center_y - half_h,
            center_x + half_w,
            center_y + half_h,
        ),
    )


def is_cut(placed: Placement, cfg) -> bool:
    """True if a part of the drawing is outside the drawing area."""
    area = draw_rect(cfg)
    if area is None:
        return True
    x0, y0, x1, y1 = placed.bbox
    return (
        x0 < area[0] - 0.05
        or y0 < area[1] - 0.05
        or x1 > area[2] + 0.05
        or y1 > area[3] + 0.05
    )


def signature(cfg) -> tuple:
    """Changes when the lines of the G-code must move or repeat."""
    return (
        cfg.svg_path,
        tuple(round(v, 3) for v in page_rect(cfg)),
        tuple(round(m, 3) for m in margins(cfg)),
        round(cfg.bed_width, 3),
        round(cfg.bed_height, 3),
        cfg.auto_fit,
        None if cfg.auto_fit else round(cfg.art_scale, 3),
        round(cfg.art_angle, 3),
        round(cfg.art_dx, 3),
        round(cfg.art_dy, 3),
        repeats_key(cfg),
        speeds_key(cfg),
    )


def repeats_key(cfg) -> tuple:
    """The layers that draw more than one pass, as sorted (layer, passes) pairs."""
    return tuple(sorted((k, v) for k, v in cfg.layer_repeats.items() if v > 1))


def transform_steps(placed: Placement, cfg) -> list[str]:
    """vpype commands that do the same as Placement.apply(), before occult."""
    steps = []
    if placed.angle:
        steps += ["rotate", "--origin", "0", "0", "--", f"{placed.angle:.6f}"]
    steps += [
        "scale",
        "--origin",
        "0",
        "0",
        "--",
        f"{placed.scale:.8f}",
        f"{placed.scale:.8f}",
    ]
    steps += ["translate", "--", f"{placed.tx:.4f}mm", f"{placed.ty:.4f}mm"]
    # G-code Y is flipped against the page height, so the page is the full bed
    steps += ["pagesize"]
    if cfg.bed_width >= cfg.bed_height:
        steps += ["--landscape"]  # Without this, "pagesize" turns the page to portrait
    steps += [f"{cfg.bed_width}mmx{cfg.bed_height}mm"]
    return steps


def crop_steps(cfg) -> list[str]:
    """vpype commands that remove all lines outside the drawing area."""
    x0, y0, x1, y1 = draw_rect(cfg)
    # 0.001 mm keeps lines that are exactly on the edge, but never leaves the bed
    x0, y0 = max(x0 - 0.001, 0.0), max(y0 - 0.001, 0.0)
    x1, y1 = min(x1 + 0.001, cfg.bed_width), min(y1 + 0.001, cfg.bed_height)
    return [
        "crop",
        "--",
        f"{x0:.4f}mm",
        f"{cfg.bed_height - y1:.4f}mm",
        f"{x1 - x0:.4f}mm",
        f"{y1 - y0:.4f}mm",
    ]


def speeds_key(cfg) -> tuple:
    """The layers with a speed other than 100 %, as sorted (layer, percent) pairs."""
    return tuple(sorted((k, v) for k, v in cfg.layer_speeds.items() if v != 100))


def speed_percent(cfg, layer_id: int | None) -> int:
    return 100 if layer_id is None else cfg.layer_speeds.get(layer_id, 100)


def layer_feed(cfg, layer_id: int | None) -> int:
    """The draw feed (mm/min) of one SVG layer. None is a G-code file: it has 100 %."""
    feed = round(cfg.draw_feed * speed_percent(cfg, layer_id) / 100.0)
    return max(100, min(20000, feed))
