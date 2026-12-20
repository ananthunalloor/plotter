"""The SVG to G-code pipeline (vpype)."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import placement
from .constants import OCCULT_AVAILABLE, PATH_MARKER
from .gcode import clean_scribble_gcode, parse_gcode_file
from .models import PlotterConfig, sanitize_config
from .state import apply_layer_colors, apply_layer_order, state
from .util import format_duration


def build_vpype_toml(cfg: PlotterConfig) -> str:
    doc_end = f"M3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
    if cfg.return_zero:
        doc_end += "G0 X0 Y0\n"

    clean_block = clean_scribble_gcode(cfg) if cfg.auto_clean_pen else ""
    layer_start = (
        clean_block
        if cfg.split_layers
        else (
            f"; --- Pen Change ---\nM3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
            f"G0 F{cfg.travel_feed} X{cfg.park_x:.2f} Y{cfg.park_y:.2f}\n"
            f"M0 ; Swap pen and resume\n" + clean_block
        )
    )

    # vpype knows the stroke color of each layer. Keep it in the file for the preview.
    layer_start = "; color: {vp_color}\n" + layer_start

    return f"""
[gwrite.extruh]
unit = "mm"
vertical_flip = true
invert_y = false
document_start = \"\"\"G21 ; mm
G90 ; absolute
$1=255 ; lock steppers for multi-layer registration
M3 S{cfg.pen_up_s}
G4 P{cfg.dwell_sec:.2f}
\"\"\"
layer_start = \"\"\"{layer_start}\"\"\"
segment_first = \"\"\"{PATH_MARKER}
G0 F{cfg.travel_feed} X{{x:.3f}} Y{{y:.3f}}
M3 S{cfg.pen_down_s}
G4 P{cfg.dwell_sec:.2f}
\"\"\"
segment = "G1 F{{vp_feed}} X{{x:.3f}} Y{{y:.3f}}\\n"
line_end = \"\"\"M3 S{cfg.pen_up_s}
G4 P{cfg.dwell_sec:.2f}
\"\"\"
document_end = \"\"\"{doc_end}\"\"\"

[gwrite.extruh.default_values]
vp_color = "none"
vp_feed = {cfg.draw_feed}
"""


def repeat_steps(cfg: PlotterConfig, layer_ids: list[int]) -> list[str]:
    """vpype steps that add the extra passes of each layer. Run them after the sort,
    so each pass has the same order of lines. A pass is a copy of the whole layer."""
    steps = []
    temp = max(layer_ids, default=0) + 1  # A layer number that no layer uses
    for layer_id in layer_ids:
        passes = cfg.layer_repeats.get(layer_id, 1)
        if passes > 1:
            steps += ["lcopy", str(layer_id), str(temp)]
            steps += ["lcopy", str(temp), str(layer_id)] * (passes - 1)
            steps += ["ldelete", str(temp)]
    return steps


def speed_steps(cfg: PlotterConfig, layer_ids: list[int]) -> list[str]:
    """vpype steps that give each layer its own draw feed. The G-code template reads it
    as {vp_feed}. A layer with no step has the Draw feed of the settings."""
    steps = []
    for layer_id in layer_ids:
        if placement.speed_percent(cfg, layer_id) != 100:
            feed = placement.layer_feed(cfg, layer_id)
            steps += ["propset", "--layer", str(layer_id), "-t", "int", "vp_feed"]
            steps += [str(feed)]
    return steps


def has_drawing(path: Path) -> bool:
    """False for a layer file with no lines, for example when the crop removed all of them."""
    text = path.read_text(encoding="utf-8", errors="ignore")
    return PATH_MARKER in text


def layer_id_from_name(name: str) -> int | None:
    """The vpype layer number in a file name such as "art_layer_2.gcode"."""
    match = re.search(r"_layer_(\d+)\.gcode$", name)
    return int(match.group(1)) if match else None


def run_vpype_worker(cfg: PlotterConfig):
    state.is_running = True
    state.log("--- Starting vpype pipeline ---")
    try:
        _run_vpype(cfg)
    except Exception as e:
        state.log(f"[ERROR] vpype pipeline failed: {e}")
    finally:
        state.is_running = False


def _run_vpype(cfg: PlotterConfig):
    sanitize_config(cfg)
    svg = Path(cfg.svg_path)
    if not svg.is_file():
        state.log(f"[ERROR] SVG file not found: {svg}")
        return
    if placement.draw_rect(cfg) is None:
        state.log(
            "[ERROR] No drawing area. Move the page onto the bed or make the margins smaller."
        )
        return
    out_dir = Path(cfg.output_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Use the SVG of the layout view. Read it again if the file changed.
    art = state.art
    if art is None or art.path != cfg.svg_path or art.mtime != svg.stat().st_mtime:
        art = placement.load_artwork(cfg.svg_path)
        with state.lock:
            if state.cfg.svg_path == cfg.svg_path:
                state.art, state.art_loading = art, ""
    placed = placement.solve(art.points, cfg)
    if placed is None:
        state.log("[WARN] The SVG has no lines to draw.")
        return

    # vpype reads {...} and %...% in its arguments as expressions. A file name
    # such as "art {v2}.svg" then fails, so vpype works on copies with safe names.
    # A new folder for each run also keeps old layer files out of the result.
    with tempfile.TemporaryDirectory(prefix="extruh_") as tmp_name:
        tmp = Path(tmp_name)
        shutil.copyfile(svg, tmp / "input.svg")
        (tmp / "profile.toml").write_text(build_vpype_toml(cfg), encoding="utf-8")

        # Curves become short lines of 0.2 mm on paper, for any scale
        quantization = 0.2 / placed.scale
        steps = [
            "read",
            "--quantization",
            f"{quantization:.5f}mm",
            str(tmp / "input.svg"),
        ]
        steps += placement.transform_steps(placed, cfg)
        if cfg.occult and OCCULT_AVAILABLE:
            steps += ["occult"]
        steps += placement.crop_steps(cfg)  # After occult, which needs closed shapes
        if cfg.splitall:
            steps += ["splitall"]
        if cfg.linemerge:
            steps += ["linemerge"]
        if cfg.linesort:
            steps += ["linesort"]
        if cfg.reloop:
            steps += ["reloop"]
        steps += repeat_steps(cfg, art.layer_ids)
        steps += speed_steps(cfg, art.layer_ids)
        if cfg.split_layers:
            steps += [
                "forlayer",
                "gwrite",
                "--profile",
                "extruh",
                str(tmp / "layer_%_lid%.gcode"),
                "end",
            ]
        else:
            steps += ["gwrite", "--profile", "extruh", str(tmp / "combined.gcode")]

        shown = (
            " ".join(steps)
            .replace(str(tmp / "input.svg"), svg.name)
            .replace(str(tmp) + os.sep, "")
        )
        state.log(f"$ vpype {shown}")
        cmd = [
            sys.executable,
            "-m",
            "vpype_cli",
            "--config",
            str(tmp / "profile.toml"),
            *steps,
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip():
                state.log(line.rstrip())
        proc.wait()
        if proc.returncode != 0:
            state.log(f"[ERROR] vpype exited with code {proc.returncode}")
            return

        if cfg.split_layers:
            made = sorted(
                tmp.glob("layer_*.gcode"), key=lambda p: int(p.stem.split("_")[1])
            )
            targets = [(p, out_dir / f"{svg.stem}_{p.name}") for p in made]
        else:
            targets = [(tmp / "combined.gcode", out_dir / f"{svg.stem}_combined.gcode")]
        files = []
        for source, dest in targets:
            if source.exists() and has_drawing(source):
                shutil.move(str(source), str(dest))
                files.append(dest)

    parsed = [parse_gcode_file(f, i) for i, f in enumerate(files)]
    for layer, f in zip(parsed, files):
        layer.signature = placement.signature(cfg)
        layer.layer_id = layer_id_from_name(f.name)
    parsed = apply_layer_order(parsed)  # The order that the user set with Up and Down
    apply_layer_colors(parsed)  # The pen colours that the user set
    with state.lock:
        state.layers = parsed
    state.vp.needs_fit = True
    state.vp.scrub_pct = 1.0
    if not parsed:
        state.log("[WARN] Nothing to draw inside the drawing area.")
        return
    state.vp.view = "toolpaths"
    if placement.is_cut(placed, cfg):
        state.log(
            "[WARN] Part of the drawing is outside the drawing area. It is not in the G-code."
        )
    ids = [l.layer_id for l in parsed]
    if None not in ids and ids != sorted(ids):
        state.log(
            "[OK] Your layer order is kept. Drawing order: "
            + ", ".join(f"layer {i}" for i in ids)
            + "."
        )
    if placement.repeats_key(cfg):
        passes = ", ".join(f"layer {k} x{v}" for k, v in placement.repeats_key(cfg))
        state.log(f"[OK] Passes: {passes}.")
    if placement.speeds_key(cfg):
        speeds = ", ".join(f"layer {k} {v} %" for k, v in placement.speeds_key(cfg))
        state.log(f"[OK] Draw speed: {speeds}.")
    total_eta = sum(l.eta_seconds(cfg) for l in parsed)
    state.log(
        f"[OK] Loaded {len(parsed)} layer(s) into 2D Viewport "
        f"(Total ETA: {format_duration(total_eta)})."
    )
    for layer in parsed:
        if layer.outside_bed(cfg):
            state.log(f"[WARN] {layer.name} draws outside the bed.")
