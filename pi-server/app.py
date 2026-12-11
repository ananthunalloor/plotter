#!/usr/bin/env python3
"""ExtruH A3 Pen Plotter — Audited Flask + grblHAL Server for Pi Zero W."""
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

app = Flask(__name__)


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
        self.logs = collections.deque(maxlen=100)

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

HTML_UI = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ExtruH A3 Plotter</title>
<style>
  body { font-family: system-ui, sans-serif; background: #121212; color: #eee; margin: auto; padding: 12px; max-width: 600px; }
  .card { background: #1e1e1e; border-radius: 8px; padding: 12px; margin-bottom: 12px; }
  h2 { margin: 0 0 8px 0; font-size: 1.05rem; color: #90caf9; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
  button { flex: 1; padding: 12px 8px; border: none; border-radius: 6px; font-weight: 600; cursor: pointer; background: #333; color: #fff; min-width: 80px; }
  .green { background: #2e7d32; } .orange { background: #ef6c00; } .red { background: #c62828; } .blue { background: #1565c0; }
  .jog-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; max-width: 260px; margin: auto; }
  .stat { font-family: monospace; background: #111; padding: 8px; border-radius: 4px; }
  #logs { height: 140px; overflow-y: auto; font-family: monospace; font-size: 0.8rem; background: #0a0a0a; padding: 8px; border-radius: 4px; white-space: pre-wrap; }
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
    <h2>Job Control</h2>
    <div class="row">
      <input type="file" id="fileInput" accept=".gcode,.nc,.gc" style="flex:2;color:#ccc;">
      <button class="blue" onclick="uploadFile()">Upload</button>
    </div>
    <div class="row">
      <button class="green" onclick="api('/start')">Start</button>
      <button class="orange" onclick="api('/pause')">Pause (!)</button>
      <button class="green" onclick="api('/resume')">Resume (~)</button>
    </div>
    <div class="row"><button class="red" onclick="api('/abort')">EMERGENCY ABORT (Ctrl-X + Pen Up)</button></div>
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
  </div>
  <div class="card">
    <h2>Jog (<select id="step"><option value="1">1mm</option><option value="10" selected>10mm</option><option value="50">50mm</option></select>)</h2>
    <div class="jog-grid">
      <div></div><button onclick="jog(0,1)">Y+</button><div></div>
      <button onclick="jog(-1,0)">X-</button><button onclick="cmd('G0 X0 Y0')">0,0</button><button onclick="jog(1,0)">X+</button>
      <div></div><button onclick="jog(0,-1)">Y-</button><div></div>
    </div>
  </div>
  <div class="card"><h2>Console Log</h2><div id="logs"></div></div>
<script>
async function api(url) { await fetch(url, {method:'POST'}); }
async function cmd(c) { await fetch('/cmd', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({cmd:c})}); }
function jog(dx, dy) { const s = parseFloat(document.getElementById('step').value); cmd(`$J=G91 X${dx*s} Y${dy*s} F3000`); }
async function uploadFile() {
  const f = document.getElementById('fileInput').files[0];
  if (!f) return alert('Select a .gcode file first');
  const fd = new FormData(); fd.append('file', f);
  const r = await fetch('/upload', {method:'POST', body:fd});
  alert((await r.json()).message);
}
async function poll() {
  try {
    const d = await (await fetch('/status')).json();
    document.getElementById('status').innerText =
      `Port: ${d.port || 'None'} | State: ${d.state}\nWPos: X${d.wpos[0]} Y${d.wpos[1]} | File: ${d.file || 'None'} (${d.sent}/${d.total})`;
    document.getElementById('prog').value = d.total > 0 ? (d.sent / d.total) * 100 : 0;
    const el = document.getElementById('logs'); el.innerText = d.logs.join('\\n'); el.scrollTop = el.scrollHeight;
  } catch (e) {}
}
setInterval(poll, 500);
</script>
</body>
</html>
"""

latest_upload: Path | None = None

@app.route("/")
def index():
    return render_template_string(HTML_UI)

@app.route("/status")
def status():
    return jsonify({
        "connected": grbl.connected, "port": grbl.port_name, "state": grbl.state,
        "mpos": grbl.mpos, "wpos": grbl.wpos, "streaming": grbl.streaming,
        "file": grbl.current_file, "sent": grbl.sent_lines, "total": grbl.total_lines,
        "logs": list(grbl.logs),
    })

@app.route("/upload", methods=["POST"])
def upload():
    global latest_upload
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"message": "No file provided"}), 400
    dest = UPLOAD_DIR / Path(f.filename).name
    f.save(dest)
    latest_upload = dest
    grbl.log(f"Uploaded: {dest.name}")
    return jsonify({"message": f"Uploaded {dest.name}"})

@app.route("/start", methods=["POST"])
def start():
    if not latest_upload or not latest_upload.exists():
        return jsonify({"error": "Upload a file first"}), 400
    return jsonify({"started": grbl.start_stream(latest_upload)})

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

@app.route("/cmd", methods=["POST"])
def send_cmd():
    c = (request.get_json() or {}).get("cmd", "")
    if c:
        grbl.send_immediate(c)
    return jsonify({"ok": True})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
