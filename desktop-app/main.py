import os
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

from imgui_bundle import imgui, immapp, portable_file_dialogs as pfd


@dataclass
class PlotterConfig:
    svg_path: str = ""
    output_dir: str = str(Path.home() / "Desktop")

    # ExtruH A3 defaults (mm)
    bed_width: float = 420.0
    bed_height: float = 297.0
    auto_fit: bool = True
    margin_mm: float = 10.0

    # grblHAL Servo settings
    pen_up_s: int = 120
    pen_down_s: int = 40
    dwell_sec: float = 0.15
    draw_feed: int = 2500
    travel_feed: int = 4000
    return_zero: bool = True

    # vpype pipeline options
    linemerge: bool = True
    linesort: bool = True
    reloop: bool = True
    split_layers: bool = True


@dataclass
class AppState:
    cfg: PlotterConfig = field(default_factory=PlotterConfig)
    logs: list[str] = field(default_factory=lambda: ["Ready. Select an SVG to begin."])
    is_running: bool = False
    open_file_dialog: pfd.open_file | None = None
    select_dir_dialog: pfd.select_folder | None = None
    generated_files: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def log(self, msg: str):
        with self.lock:
            self.logs.append(msg)


state = AppState()


def build_vpype_toml(cfg: PlotterConfig) -> str:
    """Generates a vpype-gcode TOML profile tailored for grblHAL + RC Servo."""
    doc_end = f"M3 S{cfg.pen_up_s}\nG4 P{cfg.dwell_sec:.2f}\n"
    if cfg.return_zero:
        doc_end += "G0 X0 Y0\n"

    layer_start = (
        ""
        if cfg.split_layers
        else f"; --- Layer Change ---\nM3 S{cfg.pen_up_s}\nG0 X0 Y0\nM0 ; Swap pen and resume\n"
    )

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
segment_first = \"\"\"G0 F{cfg.travel_feed} X{{x:.3f}} Y{{y:.3f}}
M3 S{cfg.pen_down_s}
G4 P{cfg.dwell_sec:.2f}
\"\"\"
segment = "G1 F{cfg.draw_feed} X{{x:.3f}} Y{{y:.3f}}\\n"
line_end = \"\"\"M3 S{cfg.pen_up_s}
G4 P{cfg.dwell_sec:.2f}
\"\"\"
document_end = \"\"\"{doc_end}\"\"\"
"""


def run_vpype_worker(cfg: PlotterConfig):
    state.is_running = True
    state.generated_files.clear()
    state.log("--- Starting vpype conversion ---")

    svg = Path(cfg.svg_path)
    out_dir = Path(cfg.output_dir)
    if not svg.is_file():
        state.log(f"[ERROR] SVG file not found: {svg}")
        state.is_running = False
        return
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as tf:
        tf.write(build_vpype_toml(cfg))
        toml_path = tf.name

    try:
        cmd = [sys.executable, "-m", "vpype", "--config", toml_path, "read", str(svg)]

        if cfg.auto_fit:
            cmd += [
                "layout",
                "--fit-to-margins",
                f"{cfg.margin_mm}mm",
                f"{cfg.bed_width}mmx{cfg.bed_height}mm",
            ]

        if cfg.linemerge:
            cmd += ["linemerge"]
        if cfg.linesort:
            cmd += ["linesort"]
        if cfg.reloop:
            cmd += ["reloop"]

        stem = svg.stem
        if cfg.split_layers:
            out_pattern = str(out_dir / f"{stem}_layer_%_lid%.gcode")
            cmd += ["forlayer", "gwrite", "--profile", "extruh", out_pattern, "end"]
        else:
            out_file = str(out_dir / f"{stem}_combined.gcode")
            cmd += ["gwrite", "--profile", "extruh", out_file]

        state.log(f"Running: {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.strip():
                state.log(line.rstrip())
        proc.wait()

        if proc.returncode == 0:
            if cfg.split_layers:
                files_out = sorted(out_dir.glob(f"{stem}_layer_*.gcode"))
                state.generated_files = [str(f) for f in files_out]
            else:
                state.generated_files = [str(out_dir / f"{stem}_combined.gcode")]
            state.log(f"[OK] Generated {len(state.generated_files)} G-code file(s).")
        else:
            state.log(f"[ERROR] vpype exited with code {proc.returncode}")
    except Exception as e:
        state.log(f"[EXCEPTION] {e}")
    finally:
        if os.path.exists(toml_path):
            os.remove(toml_path)
        state.is_running = False


def gui():
    cfg = state.cfg

    if state.open_file_dialog and state.open_file_dialog.ready():
        res = state.open_file_dialog.result()
        if res:
            cfg.svg_path = res[0]
        state.open_file_dialog = None

    if state.select_dir_dialog and state.select_dir_dialog.ready():
        res = state.select_dir_dialog.result()
        if res:
            cfg.output_dir = res
        state.select_dir_dialog = None

    imgui.separator_text("Input / Output")
    _, cfg.svg_path = imgui.input_text("SVG File", cfg.svg_path)
    imgui.same_line()
    if imgui.button("Browse SVG"):
        state.open_file_dialog = pfd.open_file("Select SVG", filters=["SVG Files", "*.svg"])

    _, cfg.output_dir = imgui.input_text("Output Folder", cfg.output_dir)
    imgui.same_line()
    if imgui.button("Browse Folder"):
        state.select_dir_dialog = pfd.select_folder("Select Output Folder")

    imgui.spacing()
    if imgui.begin_table("settings_cols", 2, imgui.TableFlags_.borders_inner_v):
        imgui.table_next_column()
        imgui.separator_text("ExtruH Bed & grblHAL Servo")
        _, cfg.bed_width = imgui.input_float("Bed Width (mm)", cfg.bed_width, 10.0)
        _, cfg.bed_height = imgui.input_float("Bed Height (mm)", cfg.bed_height, 10.0)
        _, cfg.auto_fit = imgui.checkbox("Auto-fit SVG to Bed", cfg.auto_fit)
        if cfg.auto_fit:
            _, cfg.margin_mm = imgui.input_float("Margin (mm)", cfg.margin_mm, 1.0)
        _, cfg.pen_up_s = imgui.slider_int("Pen Up (M3 S)", cfg.pen_up_s, 0, 255)
        _, cfg.pen_down_s = imgui.slider_int("Pen Down (M3 S)", cfg.pen_down_s, 0, 255)
        _, cfg.dwell_sec = imgui.input_float("Servo Dwell (s)", cfg.dwell_sec, 0.05, format="%.2f")
        _, cfg.draw_feed = imgui.input_int("Draw Feed (mm/min)", cfg.draw_feed, 100)
        _, cfg.travel_feed = imgui.input_int("Travel Feed (mm/min)", cfg.travel_feed, 100)

        imgui.table_next_column()
        imgui.separator_text("vpype Pipeline & Layers")
        _, cfg.linemerge = imgui.checkbox("linemerge (join connected paths)", cfg.linemerge)
        _, cfg.linesort = imgui.checkbox("linesort (minimize travel moves)", cfg.linesort)
        _, cfg.reloop = imgui.checkbox("reloop (randomize closed loop seams)", cfg.reloop)
        _, cfg.return_zero = imgui.checkbox("Return to X0 Y0 on finish", cfg.return_zero)
        imgui.spacing()
        _, cfg.split_layers = imgui.checkbox("Split layers into separate .gcode files", cfg.split_layers)
        if not cfg.split_layers:
            imgui.text_disabled("Single file mode inserts M0 pause between layers.")

        imgui.end_table()

    imgui.spacing()
    imgui.begin_disabled(state.is_running or not cfg.svg_path)
    if imgui.button("Generate G-Code", imgui.ImVec2(-1, 36)):
        threading.Thread(target=run_vpype_worker, args=(cfg,), daemon=True).start()
    imgui.end_disabled()

    if state.is_running:
        imgui.text_colored(imgui.ImVec4(1.0, 0.8, 0.2, 1.0), "Processing SVG with vpype...")

    if state.generated_files:
        imgui.separator_text("Generated Files")
        for f in state.generated_files:
            imgui.bullet_text(f)

    imgui.separator_text("Log Output")
    imgui.begin_child("log_box", imgui.ImVec2(0, 180), imgui.ChildFlags_.borders)
    with state.lock:
        for line in state.logs:
            imgui.text_wrapped(line)
    if imgui.get_scroll_y() >= imgui.get_scroll_max_y():
        imgui.set_scroll_here_y(1.0)
    imgui.end_child()


if __name__ == "__main__":
    immapp.run(
        gui_function=gui,
        window_title="ExtruH vpype G-Code Generator",
        window_size=(820, 680),
        fps_idle=10.0,
    )
