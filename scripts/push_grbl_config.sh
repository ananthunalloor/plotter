#!/usr/bin/env bash
# Send the grblHAL settings in firmware/extruh_a3_grblhal.gcode to the Pico.
#
# Usage: scripts/push_grbl_config.sh [PORT] [--pen-stepper | --pen-28byj48] [--dry-run] [--no-backup] [--force]
#
#   PORT          serial port of the Pico (default /dev/ttyACM0)
#   --pen-stepper also send firmware/extruh_pen_stepper.gcode (pen lift on a stepper, Z axis)
#   --pen-28byj48 also send firmware/extruh_pen_28byj48.gcode (28BYJ-48 motor on a ULN2003 board)
#   --dry-run     show the commands. Send nothing.
#   --no-backup   do not save the old settings
#   --force       go on even if the firmware is not grblHAL
#
# What it does:
#   1. Checks that the firmware is grblHAL with the Trinamic plugin ($I).
#   2. Saves the old settings ($$) in firmware/backups/.
#   3. Sends every setting of the file.
#   4. Reads $$ again and compares every value.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_FILE="${REPO_ROOT}/firmware/extruh_a3_grblhal.gcode"
PEN_FILE="${REPO_ROOT}/firmware/extruh_pen_stepper.gcode"
BACKUP_DIR="${EXTRUH_BACKUP_DIR:-${REPO_ROOT}/firmware/backups}"
SERVICE_NAME="extruh.service"

PORT="/dev/ttyACM0"
DRY_RUN=0
BACKUP=1
FORCE=0
PEN_STEPPER=0

usage() { sed -n '2,18p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

while (( $# )); do
  case "$1" in
    --dry-run)   DRY_RUN=1 ;;
    --no-backup) BACKUP=0 ;;
    --force)     FORCE=1 ;;
    --pen-stepper) PEN_STEPPER=1 ;;
    --pen-28byj48) PEN_STEPPER=1; PEN_FILE="${REPO_ROOT}/firmware/extruh_pen_28byj48.gcode" ;;
    -h|--help)   usage; exit 0 ;;
    -*)          echo "[ERROR] Unknown option: $1" >&2; usage >&2; exit 2 ;;
    *)           PORT="$1" ;;
  esac
  shift
done

[[ -f "${CONFIG_FILE}" ]] || { echo "[ERROR] Settings file not found: ${CONFIG_FILE}" >&2; exit 1; }
PEN_ARG=""
if (( PEN_STEPPER )); then
  [[ -f "${PEN_FILE}" ]] || { echo "[ERROR] Settings file not found: ${PEN_FILE}" >&2; exit 1; }
  PEN_ARG="${PEN_FILE}"
fi

# Find a Python that has pyserial.
PY=()
find_python() {
  local venv_python="${REPO_ROOT}/pi-server/venv/bin/python"
  if [[ -x "${venv_python}" ]] && "${venv_python}" -c "import serial" 2>/dev/null; then
    PY=("${venv_python}")
  elif python3 -c "import serial" 2>/dev/null; then
    PY=(python3)
  elif command -v uv >/dev/null 2>&1; then
    PY=(uv run --quiet --no-project --with pyserial python)
  else
    echo "[ERROR] pyserial is not installed. Run: pip install pyserial" >&2
    exit 1
  fi
}
find_python

if (( ! DRY_RUN )); then
  if [[ ! -e "${PORT}" ]]; then
    echo "[ERROR] Serial port ${PORT} not found. Pass the port: $0 /dev/ttyACM0" >&2
    exit 1
  fi
  # The Pi server holds the port. Two programs on one port give wrong data.
  if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet "${SERVICE_NAME}" 2>/dev/null; then
    echo "[ERROR] The Pi server (${SERVICE_NAME}) is running and uses the port." >&2
    echo "        Stop it first:  sudo systemctl stop ${SERVICE_NAME}" >&2
    echo "        Start it after: sudo systemctl start ${SERVICE_NAME}" >&2
    exit 1
  fi
fi

BACKUP_ARG="${BACKUP_DIR}"
(( BACKUP )) || BACKUP_ARG=""

"${PY[@]}" - "${PORT}" "${CONFIG_FILE}" "${BACKUP_ARG}" "${DRY_RUN}" "${FORCE}" "${PEN_ARG}" << 'PYEOF'
import datetime
import os
import re
import sys
import time

port, cfg_path, backup_dir, dry_run, force, pen_path = sys.argv[1:7]
dry_run, force = dry_run == "1", force == "1"


def read_commands(path):
    commands = []
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            cmd = raw.split(";")[0].strip()
            if cmd:
                commands.append(cmd)
    return commands


def drop_repeats(commands):
    """If a setting is in the list twice, only the last value counts."""
    last = {}
    for i, cmd in enumerate(commands):
        m = re.match(r"^\$(\d+)=", cmd)
        if m:
            last[m.group(1)] = i
    return [
        cmd
        for i, cmd in enumerate(commands)
        if not (m := re.match(r"^\$(\d+)=", cmd)) or last[m.group(1)] == i
    ]


commands = read_commands(cfg_path)
if pen_path:
    commands = drop_repeats(commands + read_commands(pen_path))

if dry_run:
    for cmd in commands:
        print(f"  {cmd}")
    print(f"[DRY RUN] {len(commands)} commands. Nothing was sent.")
    sys.exit(0)

import serial  # noqa: E402  (not needed for a dry run)


def talk(ser, cmd, timeout=5.0):
    """Send one line. Return (answer lines, 'ok' or 'error:N' or None for no answer)."""
    ser.write((cmd + "\n").encode("ascii"))
    lines = []
    end = time.time() + timeout
    while time.time() < end:
        raw = ser.readline().decode("utf-8", errors="ignore").strip()
        if not raw or raw.startswith("<"):  # nothing, or a status report
            continue
        if raw == "ok" or raw.startswith("error:"):
            return lines, raw
        lines.append(raw)
    return lines, None


def read_settings(ser):
    lines, result = talk(ser, "$$")
    if result != "ok":
        sys.exit(f"[ERROR] The Pico did not answer $$ ({result or 'timeout'}).")
    settings = {}
    for line in lines:
        m = re.match(r"^\$(\d+)=(.*)$", line)
        if m:
            settings[int(m.group(1))] = m.group(2).strip()
    return settings, lines


def same(expected, got):
    try:
        return abs(float(expected) - float(got)) < 1e-3
    except ValueError:
        return expected == got


print(f"==> Opening {port} at 115200 baud...")
with serial.Serial(port, 115200, timeout=0.5) as ser:
    time.sleep(2.0)
    ser.reset_input_buffer()

    # 1. Is this grblHAL with the Trinamic plugin?
    info, result = talk(ser, "$I")
    print("==> Firmware:")
    for line in info:
        print(f"    {line}")
    text = " ".join(info)
    if result != "ok" or not ("grblhal" in text.lower() or "[NEWOPT:" in text):
        print("[WARN] The Pico does not look like grblHAL.")
        if not force:
            sys.exit("[ERROR] Stop. Use --force to send the settings anyway.")
    elif "Trinamic" not in text:
        print("[WARN] The firmware has no Trinamic plugin. $338, $339, $140, $150 and $200-$221 will fail.")
        print("       Build the firmware with firmware/build_grblhal.sh.")

    # 2. Save the old settings.
    old, old_lines = read_settings(ser)
    if backup_dir:
        os.makedirs(backup_dir, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = os.path.join(backup_dir, f"settings-{stamp}.txt")
        with open(backup_path, "w", encoding="utf-8") as f:
            f.write("; Settings of the Pico before the push. Send this file back to restore them.\n")
            for line in info:
                f.write(f"; {line}\n")
            for line in old_lines:
                if line.startswith("$"):
                    f.write(line + "\n")
        print(f"==> Old settings saved: {backup_path}")

    # 3. Send the new settings.
    errors = []
    for cmd in commands:
        _, result = talk(ser, cmd)
        print(f"  {cmd:<20} -> {result or 'TIMEOUT'}")
        if result != "ok":
            errors.append(f"{cmd} ({result or 'timeout'})")

    # 4. Read them back and compare.
    new, _ = read_settings(ser)
    wrong = []
    for cmd in commands:
        m = re.match(r"^\$(\d+)=(.+)$", cmd)
        if not m:
            continue
        number, expected = int(m.group(1)), m.group(2).strip()
        if number not in new:
            wrong.append(f"${number}: not in the Pico settings")
        elif not same(expected, new[number]):
            wrong.append(f"${number}: file {expected}, Pico {new[number]}")

# 5. Step rate check. The H-Bot moves one motor with X + Y. grblHAL makes at most
#    1 / ($0 + $29 + 2 us) steps each second, and a Pico makes fewer than that.
def number_of(settings, n):
    try:
        return float(settings[n])
    except (KeyError, ValueError):
        return None


steps = [number_of(new, 100), number_of(new, 101)]
rates = [number_of(new, 110), number_of(new, 111)]
pulse = number_of(new, 0)
if None not in steps + rates and pulse is not None:
    delay = number_of(new, 29) or 0.0
    worst = (rates[0] + rates[1]) / 60.0 * max(steps)
    limit = 1e6 / (pulse + delay + 2.0)
    print(f"==> Most steps each second at the max rates: {worst / 1000:.0f} kHz. "
          f"Limit of the pulse settings: {limit / 1000:.0f} kHz.")
    if worst > 0.8 * limit:
        print("[WARN] This is too close to the limit. Lower $110/$111, or use fewer microsteps")
        print("       with a smaller $100/$101, or set a shorter step pulse with $0 (minimum 1).")

if errors:
    print("\n[ERROR] The Pico rejected these commands:")
    for item in errors:
        print(f"  {item}")
if wrong:
    print("\n[ERROR] These values are not the same after the push:")
    for item in wrong:
        print(f"  {item}")
if errors or wrong:
    sys.exit(1)
print(f"\n[OK] {len(commands)} settings applied and checked.")
PYEOF
