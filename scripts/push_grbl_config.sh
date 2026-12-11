#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_FILE="${REPO_ROOT}/firmware/extruh_a3_grblhal.gcode"
PORT="${1:-/dev/ttyACM0}"
PYTHON_BIN="${REPO_ROOT}/pi-server/venv/bin/python"
[[ -x "${PYTHON_BIN}" ]] || PYTHON_BIN="python3"

if [[ ! -e "${PORT}" ]]; then
  echo "[ERROR] Serial port ${PORT} not found. Pass port explicitly: $0 /dev/ttyACM0"
  exit 1
fi

"${PYTHON_BIN}" - "${PORT}" "${CONFIG_FILE}" << 'PYEOF'
import sys, time, serial

port, cfg_path = sys.argv[1], sys.argv[2]
print(f"==> Opening {port} at 115200 baud...")
with serial.Serial(port, 115200, timeout=2.0) as ser:
    time.sleep(1.5)
    ser.reset_input_buffer()
    with open(cfg_path, "r", encoding="utf-8") as f:
        for raw in f:
            cmd = raw.split(";")[0].strip()
            if not cmd:
                continue
            ser.write((cmd + "\n").encode("ascii"))
            resp = ser.readline().decode("utf-8", errors="ignore").strip()
            while resp and not (resp == "ok" or resp.startswith("error:")):
                resp = ser.readline().decode("utf-8", errors="ignore").strip()
            print(f"  {cmd:<20} -> {resp or 'TIMEOUT'}")
            if resp.startswith("error:"):
                sys.exit(f"[ERROR] grblHAL rejected command: {cmd} ({resp})")
print("[OK] All grblHAL settings applied successfully.")
PYEOF
