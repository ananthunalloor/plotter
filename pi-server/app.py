#!/usr/bin/env python3
"""
ExtruH A3 Pen Plotter — Full-Featured Flask + grblHAL Server for Pi Zero W.
Features:
  - Auto-detect Pico 2 USB (VID 0x2E8A) with /dev/serial0 UART fallback
  - 128-byte character-counting RX buffer streaming
  - Multi-file Job Queue / Layer Manager (list, select, delete, start)
  - Dry-run Bounding Box ("Trace Bounds") with pen up
  - Raw G-Code / $$ console input
  - Lightweight HTML5 <canvas> 2D toolpath + live pen position preview
"""
import collections
import os
import re
import threading
import time
from pathlib import Path

from flask import Flask, jsonify, render_template_string, request
import serial
import serial.tools.list_ports

BAUD_RATE = 115200
RX_BUFFER_SIZE = 128
PICO_VID = 0x2E8A
UART_FALLBACK = "/dev/serial0"
UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

PEN_UP_CMD = "M3 S120"
PEN_DOWN_CMD = "M3 S40"
BED_WIDTH = 420.0
BED_HEIGHT = 297.0
PEN_CHANGE_POS = [210.0, 10.0]   # Accessible front-center park position (mm)
PEN_CLEAN_POS = [10.0, 10.0]     # Corner scribble/prime zone (mm)

COORD_RE = re.compile(r"([XY])([-+]?\d*\.?\d+)")

app = Flask(__name__)


def analyze_gcode(filepath: Path):
    """Parse G-code for bounding box and lightweight 2D canvas preview segments."""
    min_x, max_x = float("inf"), float("-inf")
    min_y, max_y = float("inf"), float("-inf")
    cx, cy = 0.0, 0.0
    pen_down = False
    segments = []  # [x1, y1, x2, y2, is_draw]

    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        for raw in f:
            line = re.sub(r"\(.*?\)", "", raw).split(";")[0].strip().upper()
            if not line:
                continue
            if line.startswith("M5"):
                pen_down = False
                continue
            if line.startswith("M3"):
                m = re.search(r"S(\d+\.?\d*)", line)
                if m:
                    pen_down = float(m.group(1)) < 80.0
                continue
            if line.startswith(("G0", "G1")):
                nx, ny = cx, cy
                for axis, val in COORD_RE.findall(line):
                    if axis == "X":
                        nx = float(val)
                    elif axis == "Y":
                        ny = float(val)
                if nx != cx or ny != cy:
                    is_draw = pen_down and line.startswith("G1")
                    if is_draw:
                        min_x = min(min_x, cx, nx)
                        max_x = max(max_x, cx, nx)
                        min_y = min(min_y, cy, ny)
                        max_y = max(max_y, cy, ny)
                    segments.append([round(cx, 2), round(cy, 2), round(nx, 2), round(ny, 2), 1 if is_draw else 0])
                    cx, cy = nx, ny

    bounds = None
    if min_x <= max_x and min_y <= max_y:
        bounds = {
            "min_x": round(min_x, 2),
            "max_x": round(max_x, 2),
            "min_y": round(min_y, 2),
            "max_y": round(max_y, 2),
        }
    return bounds, segments


class GrblController:
    def __init__(self):
        self.ser = None
        self.port_name = None
        self.connected = False
        self.write_lock = threading.Lock()
        self.buf_cond = threading.Condition()

        self.state = "Disconnected"
        self.mpos = [0.0, 0.0, 0.0]
        self.wpos = [0.0, 0.0, 0.0]
        self.wco = [0.0, 0.0, 0.0]

        self.streaming = False
        self.paused = False
        self.abort_flag = False
        self.current_file = None
        self.total_lines = 0
        self.sent_lines = 0

        self.in_flight_lengths = collections.deque()
        self.in_flight_bytes = 0
        self.logs = collections.deque(maxlen=150)

        threading.Thread(target=self._connection_loop, daemon=True).start()
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def log(self, msg: str):
        self.logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def _find_port(self):
        for p in serial.tools.list_ports.comports():
            if p.vid == PICO_VID:
                return p.device
        for p in serial.tools.list_ports.comports():
            if "ttyACM" in p.device or "ttyUSB" in p.device:
                return p.device
        if os.path.exists(UART_FALLBACK):
            return UART_FALLBACK
        return None

    def _connection_loop(self):
        while True:
            if not self.connected:
                port = self._find_port()
                if port:
                    try:
                        ser = serial.Serial(port, BAUD_RATE, timeout=0.1)
                        time.sleep(1.0)
                        ser.reset_input_buffer()
                        with self.buf_cond:
                            self.ser = ser
                            self.port_name = port
                            self.connected = True
                            self.state = "Idle"
                            self.in_flight_lengths.clear()
                            self.in_flight_bytes = 0
                            self.buf_cond.notify_all()
                        self.log(f"Connected to {port}")
                        self._read_loop()
                    except Exception as e:
                        self.log(f"Connect failed ({port}): {e}")
                        self._disconnect()
            time.sleep(2.0)

    def _disconnect(self):
        with self.buf_cond:
            if self.ser:
                try:
                    self.ser.close()
                except Exception:
                    pass
            self.ser = None
            self.connected = False
            self.state = "Disconnected"
            self.streaming = False
            self.in_flight_lengths.clear()
            self.in_flight_bytes = 0
            self.buf_cond.notify_all()

    def _read_loop(self):
        while self.connected:
            try:
                raw = self.ser.readline()
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="ignore").strip()
                if not line:
                    continue
                if line.startswith("<") and line.endswith(">"):
                    self._parse_status(line)
                elif line == "ok" or line.startswith("error:"):
                    with self.buf_cond:
                        if self.in_flight_lengths:
                            self.in_flight_bytes -= self.in_flight_lengths.popleft()
                        self.buf_cond.notify_all()
                    if line.startswith("error:"):
                        self.log(f"GRBL {line}")
                else:
                    self.log(f"RX: {line}")
            except Exception as e:
                self.log(f"Serial lost: {e}")
                self._disconnect()
                break

    def _parse_status(self, line: str):
        parts = line[1:-1].split("|")
        self.state = parts[0]
        for p in parts[1:]:
            if p.startswith("MPos:"):
                vals = [float(x) for x in p[5:].split(",")[:3]]
                self.mpos = vals
                self.wpos = [round(vals[i] - self.wco[i], 3) for i in range(3)]
            elif p.startswith("WPos:"):
                self.wpos = [float(x) for x in p[5:].split(",")[:3]]
            elif p.startswith("WCO:"):
                self.wco = [float(x) for x in p[4:].split(",")[:3]]

    def _poll_loop(self):
        while True:
            if self.connected and self.ser:
                try:
                    with self.write_lock:
                        self.ser.write(b"?")
                except Exception:
                    pass
            time.sleep(0.25)

    def send_realtime(self, byte_cmd: bytes):
        if self.connected and self.ser:
            try:
                with self.write_lock:
                    self.ser.write(byte_cmd)
            except Exception as e:
                self.log(f"RT send error: {e}")

    def send_immediate(self, gcode: str) -> bool:
        if not self.connected or not self.ser:
            return False
        try:
            with self.write_lock:
                self.ser.write((gcode.strip() + "\n").encode("ascii"))
            self.log(f"TX: {gcode.strip()}")
            return True
        except Exception as e:
            self.log(f"TX error: {e}")
            return False

    def emergency_abort(self):
        self.abort_flag = True
        self.paused = False
        self.send_realtime(b"\x18")  # Ctrl-X Soft Reset
        time.sleep(0.35)
        with self.buf_cond:
            self.in_flight_lengths.clear()
            self.in_flight_bytes = 0
            self.buf_cond.notify_all()
        self.send_immediate("$X")
        self.send_immediate(PEN_UP_CMD)  # Active PWM pen lift
        self.log("EMERGENCY ABORT executed (Ctrl-X + Pen Up)")

    def trace_bounds(self, filepath: Path) -> bool:
        if self.streaming or not self.connected:
            return False
        bounds, _ = analyze_gcode(filepath)
        if not bounds:
            self.log(f"[WARN] No drawing bounds found in {filepath.name}")
            return False
        cmds = [
            "G21",
            "G90",
            PEN_UP_CMD,
            "G4 P0.20",
            f"G0 X{bounds['min_x']:.2f} Y{bounds['min_y']:.2f} F3500",
            f"G0 X{bounds['max_x']:.2f} Y{bounds['min_y']:.2f} F3500",
            f"G0 X{bounds['max_x']:.2f} Y{bounds['max_y']:.2f} F3500",
            f"G0 X{bounds['min_x']:.2f} Y{bounds['max_y']:.2f} F3500",
            f"G0 X{bounds['min_x']:.2f} Y{bounds['min_y']:.2f} F3500",
        ]
        self.log(
            f"Tracing bounds for {filepath.name}: "
            f"X[{bounds['min_x']}..{bounds['max_x']}] Y[{bounds['min_y']}..{bounds['max_y']}]"
        )
        for c in cmds:
            self.send_immediate(c)
        return True

    def pen_change(self, x: float | None = None, y: float | None = None) -> bool:
        """Lock steppers, lift pen, and park at accessible pen-swap position."""
        if not self.connected:
            return False
        px = PEN_CHANGE_POS[0] if x is None else float(x)
        py = PEN_CHANGE_POS[1] if y is None else float(y)
        cmds = [
            "$1=255",           # Keep steppers locked for registration
            "G21",
            "G90",
            PEN_UP_CMD,
            "G4 P0.20",
            f"G0 X{px:.2f} Y{py:.2f} F4000",
        ]
        self.log(f"Pen Change: parking at X{px:.1f} Y{py:.1f} (steppers locked)")
        for c in cmds:
            self.send_immediate(c)
        return True

    def pen_clean(self, x: float | None = None, y: float | None = None, size: float = 12.0) -> bool:
        """Move to clean/prime zone and draw a small zigzag to get ink flowing."""
        if self.streaming or not self.connected:
            return False
        cx = PEN_CLEAN_POS[0] if x is None else float(x)
        cy = PEN_CLEAN_POS[1] if y is None else float(y)
        w = max(4.0, min(30.0, float(size)))
        h = w * 0.5
        cmds = [
            "G21",
            "G90",
            PEN_UP_CMD,
            "G4 P0.20",
            f"G0 X{cx:.2f} Y{cy:.2f} F4000",
            PEN_DOWN_CMD,
            "G4 P0.20",
            f"G1 X{cx + w:.2f} Y{cy:.2f} F2000",
            f"G1 X{cx:.2f} Y{cy + h * 0.5:.2f} F2000",
            f"G1 X{cx + w:.2f} Y{cy + h * 0.5:.2f} F2000",
            f"G1 X{cx:.2f} Y{cy + h:.2f} F2000",
            f"G1 X{cx + w:.2f} Y{cy + h:.2f} F2000",
            PEN_UP_CMD,
            "G4 P0.20",
            "G0 X0 Y0 F4000",
        ]
        self.log(f"Pen Clean: priming at X{cx:.1f} Y{cy:.1f} ({w:.0f}mm zigzag)")
        for c in cmds:
            self.send_immediate(c)
        return True

    def start_stream(self, filepath: Path) -> bool:
        if self.streaming or not self.connected:
            return False
        self.current_file = filepath.name
        self.abort_flag = False
        self.paused = False
        self.streaming = True
        threading.Thread(target=self._stream_worker, args=(filepath,), daemon=True).start()
        return True

    def _stream_worker(self, filepath: Path):
        self.log(f"Streaming started: {filepath.name}")
        try:
            with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                lines = [
                    clean
                    for raw in f
                    if (clean := re.sub(r"\(.*?\)", "", raw).split(";")[0].strip())
                ]

            self.total_lines = len(lines)
            self.sent_lines = 0
            with self.buf_cond:
                self.in_flight_lengths.clear()
                self.in_flight_bytes = 0

            for line in lines:
                if self.abort_flag or not self.connected:
                    break
                if line.upper().startswith("M0") and (len(line) == 2 or not line[2].isdigit()):
                    self.paused = True
                    self.log("PEN CHANGE PAUSE (M0): Swap pen and click Resume (~)")
                    self.pen_change()
                while self.paused and not self.abort_flag:
                    time.sleep(0.1)

                payload = (line + "\n").encode("ascii")
                plen = len(payload)

                with self.buf_cond:
                    while (
                        self.in_flight_bytes + plen > RX_BUFFER_SIZE
                        and not self.abort_flag
                        and self.connected
                    ):
                        self.buf_cond.wait(timeout=0.1)
                    if self.abort_flag or not self.connected:
                        break
                    with self.write_lock:
                        self.ser.write(payload)
                    self.in_flight_lengths.append(plen)
                    self.in_flight_bytes += plen

                self.sent_lines += 1

            self.log("Streaming finished." if not self.abort_flag else "Streaming aborted.")
        except Exception as e:
            self.log(f"Stream error: {e}")
        finally:
            self.streaming = False


grbl = GrblController()
selected_file: str | None = None

HTML_UI = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ExtruH A3 Plotter</title>
<style>
  body { font-family: system-ui, sans-serif; background: #121212; color: #eee; margin: auto; padding: 12px; max-width: 640px; }
  .card { background: #1e1e1e; border-radius: 8px; padding: 12px; margin-bottom: 12px; }
  h2 { margin: 0 0 8px 0; font-size: 1.05rem; color: #90caf9; display: flex; justify-content: space-between; align-items: center; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
  button { flex: 1; padding: 10px 8px; border: none; border-radius: 6px; font-weight: 600; cursor: pointer; background: #333; color: #fff; min-width: 72px; }
  button.sm { flex: 0 0 auto; padding: 6px 10px; font-size: 0.85rem; }
  input[type=text] { flex: 2; padding: 8px; border-radius: 6px; border: 1px solid #444; background: #111; color: #eee; font-family: monospace; }
  .green { background: #2e7d32; } .orange { background: #ef6c00; } .red { background: #c62828; } .blue { background: #1565c0; }
  .jog-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; max-width: 260px; margin: auto; }
  .stat { font-family: monospace; background: #111; padding: 8px; border-radius: 4px; font-size: 0.9rem; }
  .file-item { display: flex; align-items: center; gap: 6px; padding: 6px 8px; border-radius: 5px; background: #161616; margin-bottom: 5px; font-family: monospace; font-size: 0.88rem; }
  .file-item.active { border: 1px solid #42a5f5; background: #1a2634; }
  .file-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; cursor: pointer; }
  #previewCanvas { width: 100%; height: auto; background: #0f0f10; border-radius: 6px; border: 1px solid #333; display: block; }
  #logs { height: 150px; overflow-y: auto; font-family: monospace; font-size: 0.8rem; background: #0a0a0a; padding: 8px; border-radius: 4px; white-space: pre-wrap; }
  progress { width: 100%; height: 14px; margin-top: 8px; }
</style>
</head>
<body>
  <div class="card">
    <h2>ExtruH A3 Status</h2>
    <div class="stat" id="status">Connecting...</div>
    <progress id="prog" value="0" max="100"></progress>
  </div>

  <div class="card">
    <h2>2D Bed Preview (420 × 297 mm) <span id="boundsLabel" style="font-size:0.8rem;color:#aaa;font-weight:normal;"></span></h2>
    <canvas id="previewCanvas" width="420" height="297"></canvas>
  </div>

  <div class="card">
    <h2>Job Queue & Layers</h2>
    <div class="row">
      <input type="file" id="fileInput" accept=".gcode,.nc,.gc" style="flex:2;color:#ccc;">
      <button class="blue" onclick="uploadFile()">Upload</button>
    </div>
    <div id="fileList" style="margin-bottom:8px;"></div>
    <div class="row">
      <button class="green" onclick="api('/start')">Start Selected</button>
      <button class="blue" onclick="api('/trace')">Trace Bounds</button>
    </div>
    <div class="row">
      <button class="orange" onclick="api('/pause')">Pause (!)</button>
      <button class="green" onclick="api('/resume')">Resume (~)</button>
      <button class="red" onclick="api('/abort')">ABORT</button>
    </div>
  </div>

  <div class="card">
    <h2>Machine & Pen</h2>
    <div class="row">
      <button class="blue" onclick="cmd('$H')">Home ($H)</button>
      <button onclick="cmd('$X')">Unlock ($X)</button>
      <button onclick="cmd('G92 X0 Y0')">Set Origin</button>
    </div>
    <div class="row">
      <button onclick="api('/pen/up')">Pen Up</button>
      <button onclick="api('/pen/down')">Pen Down</button>
    </div>
    <div class="row">
      <button class="orange" onclick="api('/pen/change')">Pen Change (Park)</button>
      <button class="blue" onclick="api('/pen/clean')">Clean / Prime Pen</button>
    </div>
  </div>

  <div class="card">
    <h2>Jog (<select id="step"><option value="1">1mm</option><option value="10" selected>10mm</option><option value="50">50mm</option></select>)</h2>
    <div class="jog-grid">
      <div></div><button onclick="jog(0,1)">Y+</button><div></div>
      <button onclick="jog(-1,0)">X-</button><button onclick="cmd('G0 X0 Y0')">0,0</button><button onclick="jog(1,0)">X+</button>
      <div></div><button onclick="jog(0,-1)">Y-</button><div></div>
    </div>
  </div>

  <div class="card">
    <h2>grblHAL Console</h2>
    <div class="row">
      <input type="text" id="rawCmd" placeholder="e.g. $$, M122, $210=85" onkeydown="if(event.key==='Enter') sendRaw()">
      <button class="blue sm" onclick="sendRaw()">Send</button>
    </div>
    <div id="logs"></div>
  </div>

<script>
let previewSegs = [];
let previewBounds = null;
let lastWPos = [0, 0];

async function api(url) { await fetch(url, {method:'POST'}); }
async function cmd(c) { await fetch('/cmd', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({cmd:c})}); }
function jog(dx, dy) { const s = parseFloat(document.getElementById('step').value); cmd(`$J=G91 X${dx*s} Y${dy*s} F3000`); }
function sendRaw() {
  const el = document.getElementById('rawCmd');
  if (!el.value.trim()) return;
  cmd(el.value.trim());
  el.value = '';
}

async function uploadFile() {
  const f = document.getElementById('fileInput').files[0];
  if (!f) return alert('Select a .gcode file first');
  const fd = new FormData(); fd.append('file', f);
  const r = await fetch('/upload', {method:'POST', body:fd});
  const d = await r.json();
  await refreshFiles();
  if (d.filename) await selectFile(d.filename);
}

async function refreshFiles() {
  const d = await (await fetch('/files')).json();
  const box = document.getElementById('fileList');
  if (!d.files.length) { box.innerHTML = '<div style="color:#777;font-size:0.85rem;">No G-code files uploaded yet.</div>'; return; }
  box.innerHTML = d.files.map(f => `
    <div class="file-item ${f.name === d.selected ? 'active' : ''}">
      <span class="file-name" onclick="selectFile('${f.name}')">${f.name} (${f.size_kb} KB)</span>
      <button class="sm red" onclick="deleteFile('${f.name}')">Del</button>
    </div>
  `).join('');
}

async function selectFile(name) {
  await fetch('/select', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({filename:name})});
  await refreshFiles();
  await loadPreview(name);
}

async function deleteFile(name) {
  await fetch('/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({filename:name})});
  await refreshFiles();
}

async function loadPreview(name) {
  const d = await (await fetch('/preview?filename=' + encodeURIComponent(name))).json();
  previewSegs = d.segments || [];
  previewBounds = d.bounds || null;
  document.getElementById('boundsLabel').innerText = previewBounds
    ? `X[${previewBounds.min_x}..${previewBounds.max_x}] Y[${previewBounds.min_y}..${previewBounds.max_y}]`
    : '';
  drawPreview();
}

function drawPreview() {
  const cv = document.getElementById('previewCanvas');
  const ctx = cv.getContext('2d');
  const W = cv.width, H = cv.height;
  ctx.clearRect(0, 0, W, H);

  // Subtle 50mm grid
  ctx.strokeStyle = '#222'; ctx.lineWidth = 1;
  for (let x = 50; x < W; x += 50) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
  for (let y = 50; y < H; y += 50) { ctx.beginPath(); ctx.moveTo(0, H - y); ctx.lineTo(W, H - y); ctx.stroke(); }

  // Bounds box
  if (previewBounds) {
    ctx.strokeStyle = 'rgba(239,108,0,0.6)'; ctx.lineWidth = 1;
    ctx.strokeRect(
      previewBounds.min_x, H - previewBounds.max_y,
      previewBounds.max_x - previewBounds.min_x,
      previewBounds.max_y - previewBounds.min_y
    );
  }

  // Toolpath segments
  for (const s of previewSegs) {
    ctx.strokeStyle = s[4] ? '#4fc3f7' : 'rgba(239,108,0,0.2)';
    ctx.lineWidth = s[4] ? 1.2 : 0.6;
    ctx.beginPath();
    ctx.moveTo(s[0], H - s[1]);
    ctx.lineTo(s[2], H - s[3]);
    ctx.stroke();
  }

  // Live pen crosshair
  const px = lastWPos[0], py = H - lastWPos[1];
  ctx.strokeStyle = '#66bb6a'; ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(px - 6, py); ctx.lineTo(px + 6, py);
  ctx.moveTo(px, py - 6); ctx.lineTo(px, py + 6);
  ctx.stroke();
}

async function poll() {
  try {
    const d = await (await fetch('/status')).json();
    lastWPos = [d.wpos[0], d.wpos[1]];
    document.getElementById('status').innerText =
      `Port: ${d.port || 'None'} | State: ${d.state}\nWPos: X${d.wpos[0]} Y${d.wpos[1]} | Selected: ${d.selected || 'None'} (${d.sent}/${d.total})`;
    document.getElementById('prog').value = d.total > 0 ? (d.sent / d.total) * 100 : 0;
    const el = document.getElementById('logs'); el.innerText = d.logs.join('\n'); el.scrollTop = el.scrollHeight;
    drawPreview();
  } catch (e) {}
}

refreshFiles();
setInterval(poll, 500);
</script>
</body>
</html>
"""


def _get_selected_path() -> Path | None:
    global selected_file
    if selected_file:
        p = UPLOAD_DIR / selected_file
        if p.is_file():
            return p
    files = sorted(UPLOAD_DIR.glob("*.gcode"))
    if files:
        selected_file = files[0].name
        return files[0]
    return None


@app.route("/")
def index():
    return render_template_string(HTML_UI)


@app.route("/status")
def status():
    return jsonify({
        "connected": grbl.connected,
        "port": grbl.port_name,
        "state": grbl.state,
        "mpos": grbl.mpos,
        "wpos": grbl.wpos,
        "streaming": grbl.streaming,
        "file": grbl.current_file,
        "selected": selected_file,
        "sent": grbl.sent_lines,
        "total": grbl.total_lines,
        "logs": list(grbl.logs),
    })


@app.route("/files")
def list_files():
    items = []
    for p in sorted(UPLOAD_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_file() and p.suffix.lower() in (".gcode", ".nc", ".gc"):
            items.append({"name": p.name, "size_kb": round(p.stat().st_size / 1024.0, 1)})
    return jsonify({"files": items, "selected": selected_file})


@app.route("/select", methods=["POST"])
def select_file_route():
    global selected_file
    name = (request.get_json() or {}).get("filename", "")
    p = UPLOAD_DIR / Path(name).name
    if not p.is_file():
        return jsonify({"error": "File not found"}), 404
    selected_file = p.name
    return jsonify({"selected": selected_file})


@app.route("/delete", methods=["POST"])
def delete_file_route():
    global selected_file
    name = (request.get_json() or {}).get("filename", "")
    p = UPLOAD_DIR / Path(name).name
    if p.is_file():
        p.unlink()
        if selected_file == p.name:
            selected_file = None
        grbl.log(f"Deleted: {p.name}")
    return jsonify({"ok": True})


@app.route("/preview")
def preview_file():
    name = request.args.get("filename", "")
    p = UPLOAD_DIR / Path(name).name
    if not p.is_file():
        return jsonify({"bounds": None, "segments": []})
    bounds, segs = analyze_gcode(p)
    return jsonify({"bounds": bounds, "segments": segs})


@app.route("/upload", methods=["POST"])
def upload():
    global selected_file
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"message": "No file provided"}), 400
    dest = UPLOAD_DIR / Path(f.filename).name
    f.save(dest)
    selected_file = dest.name
    grbl.log(f"Uploaded: {dest.name}")
    return jsonify({"message": f"Uploaded {dest.name}", "filename": dest.name})


@app.route("/start", methods=["POST"])
def start():
    p = _get_selected_path()
    if not p:
        return jsonify({"error": "Upload or select a file first"}), 400
    return jsonify({"started": grbl.start_stream(p)})


@app.route("/trace", methods=["POST"])
def trace():
    p = _get_selected_path()
    if not p:
        return jsonify({"error": "Upload or select a file first"}), 400
    return jsonify({"traced": grbl.trace_bounds(p)})


@app.route("/pause", methods=["POST"])
def pause():
    grbl.paused = True
    grbl.send_realtime(b"!")
    return jsonify({"ok": True})


@app.route("/resume", methods=["POST"])
def resume():
    grbl.paused = False
    grbl.send_realtime(b"~")
    return jsonify({"ok": True})


@app.route("/abort", methods=["POST"])
def abort():
    grbl.emergency_abort()
    return jsonify({"ok": True})


@app.route("/pen/up", methods=["POST"])
def pen_up():
    grbl.send_immediate(PEN_UP_CMD)
    return jsonify({"ok": True})


@app.route("/pen/down", methods=["POST"])
def pen_down():
    grbl.send_immediate(PEN_DOWN_CMD)
    return jsonify({"ok": True})


@app.route("/pen/change", methods=["POST"])
def pen_change_route():
    data = request.get_json(silent=True) or {}
    ok = grbl.pen_change(data.get("x"), data.get("y"))
    return jsonify({"ok": ok})


@app.route("/pen/clean", methods=["POST"])
def pen_clean_route():
    data = request.get_json(silent=True) or {}
    ok = grbl.pen_clean(data.get("x"), data.get("y"), data.get("size", 12.0))
    return jsonify({"ok": ok})


@app.route("/cmd", methods=["POST"])
def send_cmd():
    c = (request.get_json() or {}).get("cmd", "")
    if c:
        grbl.send_immediate(c)
    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
