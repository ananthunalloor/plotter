"""Read G-code files and write G-code files."""

import math
import re
from pathlib import Path

from .colors import LAYER_PALETTE, hex_to_rgba
from .constants import CLEAN_MARKER
from .models import GCodeLayerPreview, PlotterConfig, sanitize_config
from .state import state


WORD_RE = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
PAREN_RE = re.compile(r"\([^)]*\)")


def parse_gcode_file(
    filepath: Path,
    color_idx: int,
    override_color: tuple[float, float, float, float] | None = None,
) -> GCodeLayerPreview:
    """Read G-code into preview segments. Positions are in mm."""
    segments = []
    x = y = 0.0
    off_x = off_y = 0.0  # Origin offset from G92 or G10 L20
    pen_down = False
    absolute = True
    unit = 1.0  # 25.4 after G20
    motion = 0  # G0..G3 stay active until a new one appears
    draw_mm = 0.0
    travel_mm = 0.0
    pen_lifts = 0

    pen_mid = (state.cfg.pen_up_s + state.cfg.pen_down_s) / 2.0
    down_is_lower = state.cfg.pen_down_s < state.cfg.pen_up_s

    embedded_color = None
    try:
        with open(filepath, "r", encoding="utf-8-sig", errors="ignore") as f:
            for raw in f:
                if embedded_color is None and ";" in raw and "color" in raw.lower():
                    embedded_color = hex_to_rgba(raw.split(";", 1)[1])
                line = PAREN_RE.sub(" ", raw.split(";")[0]).strip().upper()
                if not line or line.startswith("$"):
                    continue
                words = WORD_RE.findall(line)
                # Compare numbers, so that G1 and G01 are the same
                gcodes = {float(v) for k, v in words if k == "G"}
                mcodes = {float(v) for k, v in words if k == "M"}
                args = {k: float(v) for k, v in words if k not in "GM"}

                if 20 in gcodes:
                    unit = 25.4
                if 21 in gcodes:
                    unit = 1.0
                if 90 in gcodes:
                    absolute = True
                if 91 in gcodes:
                    absolute = False
                if mcodes & {3, 4} and "S" in args:
                    new_down = (
                        (args["S"] < pen_mid)
                        if down_is_lower
                        else (args["S"] > pen_mid)
                    )
                    if pen_down and not new_down:
                        pen_lifts += 1
                    pen_down = new_down
                if 5 in mcodes:
                    if pen_down:
                        pen_lifts += 1
                    pen_down = False
                for g in (0, 1, 2, 3):
                    if g in gcodes:
                        motion = g

                if gcodes & {10, 92}:  # Sets the origin. It is not a move.
                    if "X" in args:
                        off_x = x - args["X"] * unit
                    if "Y" in args:
                        off_y = y - args["Y"] * unit
                    continue
                if gcodes & {4, 28, 30, 53} or ("X" not in args and "Y" not in args):
                    continue

                if absolute:
                    nx = off_x + args["X"] * unit if "X" in args else x
                    ny = off_y + args["Y"] * unit if "Y" in args else y
                else:
                    nx = x + args.get("X", 0.0) * unit
                    ny = y + args.get("Y", 0.0) * unit
                if nx != x or ny != y:
                    dist = math.hypot(nx - x, ny - y)
                    is_draw = pen_down and motion != 0  # Arcs show as straight lines
                    if is_draw:
                        draw_mm += dist
                    else:
                        travel_mm += dist
                    segments.append(((x, y), (nx, ny), is_draw))
                    x, y = nx, ny
    except Exception as e:
        state.log(f"[ERROR] Failed parsing {filepath.name}: {e}")

    drawn = [p for a, b, is_draw in segments if is_draw for p in (a, b)]
    bounds = None
    if drawn:
        xs = [p[0] for p in drawn]
        ys = [p[1] for p in drawn]
        bounds = (min(xs), max(xs), min(ys), max(ys))

    final_color = (
        override_color
        or embedded_color
        or LAYER_PALETTE[color_idx % len(LAYER_PALETTE)]
    )
    return GCodeLayerPreview(
        name=filepath.name,
        filepath=str(filepath),
        visible=True,
        color=final_color,
        segments=segments,
        draw_mm=draw_mm,
        travel_mm=travel_mm,
        pen_lifts=pen_lifts,
        bounds=bounds,
    )


def clean_scribble_gcode(cfg: PlotterConfig) -> str:
    cx, cy = cfg.clean_x, cfg.clean_y
    return (
        f"{CLEAN_MARKER}\n"
        f"M3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
        f"G0 F{cfg.travel_feed} X{cx:.2f} Y{cy:.2f}\n"
        f"M3 S{cfg.pen_down_s}\nG4 P{cfg.dwell_sec:.2f}\n"
        f"G1 F{cfg.draw_feed} X{cx + 12.0:.2f} Y{cy:.2f}\n"
        f"G1 F{cfg.draw_feed} X{cx:.2f} Y{cy + 3.0:.2f}\n"
        f"G1 F{cfg.draw_feed} X{cx + 12.0:.2f} Y{cy + 3.0:.2f}\n"
        f"G1 F{cfg.draw_feed} X{cx:.2f} Y{cy + 6.0:.2f}\n"
        f"M3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
    )


def rgba_to_hex(rgba: tuple[float, float, float, float]) -> str:
    r, g, b, _ = rgba
    return f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"


def export_single_layer_gcode(layer: GCodeLayerPreview, dest_path: Path) -> Path | None:
    """Save a single layer's G-code to dest_path, embedding its assigned color comment."""
    if layer.is_stale(state.cfg):
        state.log(f"[ERROR] {layer.name} is out of date. Press Generate G-Code first.")
        return None
    try:
        body = Path(layer.filepath).read_text(encoding="utf-8", errors="ignore")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        header = f"; ExtruH Layer: {layer.name} | Color: {rgba_to_hex(layer.color)}\n"
        dest_path.write_text(header + body, encoding="utf-8", newline="\n")
        state.log(f"[OK] Saved layer G-code: {dest_path}")
        return dest_path
    except Exception as e:
        state.log(f"[ERROR] Failed saving {layer.name}: {e}")
        return None


def export_visible_layers_to_folder(dest_dir: Path) -> list[Path]:
    """Export all visible layers in their current Outliner order as numbered .gcode files."""
    with state.lock:
        visible = [l for l in state.layers if l.visible]
    if not visible:
        state.log("[WARN] No visible layers to export.")
        return []
    if any(l.is_stale(state.cfg) for l in visible):
        state.log("[ERROR] The G-code is out of date. Press Generate G-Code first.")
        return []

    saved: list[Path] = []
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        # Read every source first. A new file can have the same name as a source.
        bodies = [
            Path(l.filepath).read_text(encoding="utf-8", errors="ignore")
            for l in visible
        ]
        for idx, (layer, body) in enumerate(zip(visible, bodies), start=1):
            # Remove only the two-digit number that an earlier export added
            clean_name = re.sub(r"^\d{2}_", "", Path(layer.name).name)
            out_path = dest_dir / f"{idx:02d}_{clean_name}"
            if not out_path.suffix:
                out_path = out_path.with_suffix(".gcode")
            header = f"; ExtruH Layer {idx}: {layer.name} | Color: {rgba_to_hex(layer.color)}\n"
            out_path.write_text(header + body, encoding="utf-8", newline="\n")
            saved.append(out_path)
    except Exception as e:
        state.log(f"[ERROR] Export stopped after {len(saved)} file(s): {e}")
        return saved
    state.log(f"[OK] Exported {len(saved)} ordered layer file(s) to {dest_dir}")
    return saved


def export_ordered_combined_gcode(dest_path: Path | None = None) -> Path | None:
    """Combine visible layers in their current Outliner order into one multi-color .gcode file."""
    cfg = state.cfg
    sanitize_config(cfg)
    with state.lock:
        visible = [l for l in state.layers if l.visible]
    if not visible:
        state.log("[WARN] No visible layers to export.")
        return None
    if any(l.is_stale(cfg) for l in visible):
        state.log("[ERROR] The G-code is out of date. Press Generate G-Code first.")
        return None

    if dest_path is None:
        stem = Path(cfg.svg_path).stem if cfg.svg_path else "extruh_ordered"
        out_path = Path(cfg.output_dir) / f"{stem}_ordered_combined.gcode"
    else:
        out_path = dest_path

    clean_block = clean_scribble_gcode(cfg) if cfg.auto_clean_pen else ""
    chunks: list[str] = [
        f"; ExtruH Ordered Combined G-Code ({len(visible)} layers)\n",
        f"G21 ; mm\nG90 ; absolute\n$1=255 ; lock steppers\nM3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n",
    ]

    try:
        for idx, layer in enumerate(visible):
            hex_col = rgba_to_hex(layer.color)
            body = Path(layer.filepath).read_text(encoding="utf-8", errors="ignore")
            chunks.append(
                f"\n; === Layer {idx + 1}: {layer.name} | Color: {hex_col} ===\n"
            )
            if idx > 0:
                chunks.append(
                    f"; --- Pen Change ---\n"
                    f"M3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
                    f"G0 F{cfg.travel_feed} X{cfg.park_x:.2f} Y{cfg.park_y:.2f}\n"
                    f"M0 ; Swap to {layer.name} ({hex_col}) and resume\n"
                )
            if (
                clean_block and CLEAN_MARKER not in body
            ):  # A layer file can have it already
                chunks.append(clean_block)
            chunks.append(body.rstrip() + "\n")

        chunks.append(f"\nM3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n")
        if cfg.return_zero:
            chunks.append("G0 X0 Y0\n")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("".join(chunks), encoding="utf-8", newline="\n")
    except Exception as e:  # Do not save a file with a missing layer
        state.log(f"[ERROR] Combined export failed: {e}")
        return None
    state.log(f"[OK] Exported ordered combined G-code: {out_path}")
    return out_path
