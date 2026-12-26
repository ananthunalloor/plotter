#!/usr/bin/env bash
# Set up the Raspberry Pi Zero W for the ExtruH Pi server.
# It also works on other Linux devices with apt and systemd (another Pi, Orange Pi,
# a PC with Debian or Ubuntu). It skips the steps that only Raspberry Pi OS has.
#
# Usage: scripts/setup_pi.sh [--hostname NAME | --keep-hostname] [--pen-lift servo|stepper]
#                            [--port DEVICE]
#
#   --hostname NAME   name of the Pi on the network (default: extruh)
#                     The page is then at http://NAME.local:5000
#   --keep-hostname   do not change the name of the Pi
#   --pen-lift MODE   servo (default) or stepper (motor on the Z axis, or a
#                     28BYJ-48 on an Arduino Nano)
#   --port DEVICE     serial port of the board, for example /dev/ttyUSB0 (Arduino Nano
#                     with a CH340 chip). Default: the server finds the port.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVER_DIR="${REPO_ROOT}/pi-server"
CURRENT_USER="$(whoami)"
SERVICE_NAME="extruh.service"
NEW_HOSTNAME="extruh"
CHANGE_HOSTNAME=1
PEN_LIFT="servo"
BOARD_PORT=""

usage() { sed -n '2,14p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

while (( $# )); do
  case "$1" in
    --hostname)
      [[ $# -ge 2 ]] || { echo "[ERROR] --hostname needs a name." >&2; exit 2; }
      NEW_HOSTNAME="$2"; shift ;;
    --keep-hostname) CHANGE_HOSTNAME=0 ;;
    --pen-lift)
      [[ $# -ge 2 ]] || { echo "[ERROR] --pen-lift needs servo or stepper." >&2; exit 2; }
      PEN_LIFT="$2"; shift ;;
    --port)
      [[ $# -ge 2 ]] || { echo "[ERROR] --port needs a device, for example /dev/ttyUSB0." >&2; exit 2; }
      BOARD_PORT="$2"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[ERROR] Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

if [[ "${PEN_LIFT}" != "servo" && "${PEN_LIFT}" != "stepper" ]]; then
  echo "[ERROR] --pen-lift must be servo or stepper, not '${PEN_LIFT}'." >&2
  exit 2
fi

if [[ -n "${BOARD_PORT}" && ! "${BOARD_PORT}" =~ ^/dev/[A-Za-z0-9/_.:-]+$ ]]; then
  echo "[ERROR] --port must be a device like /dev/ttyUSB0, not '${BOARD_PORT}'." >&2
  exit 2
fi

# A host name has letters, digits and "-". It does not start or end with "-".
if (( CHANGE_HOSTNAME )) && [[ ! "${NEW_HOSTNAME}" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]]; then
  echo "[ERROR] Bad host name '${NEW_HOSTNAME}'. Use lower-case letters, digits and '-'." >&2
  exit 2
fi

have() { command -v "$1" >/dev/null 2>&1; }

echo "==> [1/6] Updating OS and installing Python venv and avahi (for the .local name)..."
if have apt-get; then
  sudo apt-get update
  sudo apt-get install -y python3-venv python3-pip avahi-daemon
else
  echo "[SKIP] apt-get not found. Install python3 with venv and pip (and avahi) yourself."
fi

echo "==> [2/6] Enabling hardware UART (/dev/serial0) & disabling serial console..."
if have raspi-config; then
  sudo raspi-config nonint do_serial_cons 1
  sudo raspi-config nonint do_serial_hw 0
else
  echo "[SKIP] raspi-config not found: this is not Raspberry Pi OS. The UART fallback is not set up."
  echo "       The USB cable to the board works without it."
fi

echo "==> [3/6] Adding '${CURRENT_USER}' to the serial port group..."
if getent group dialout >/dev/null; then
  sudo usermod -aG dialout "${CURRENT_USER}"
elif getent group uucp >/dev/null; then
  sudo usermod -aG uucp "${CURRENT_USER}"
else
  echo "[SKIP] No 'dialout' or 'uucp' group. Give '${CURRENT_USER}' access to the serial port yourself."
fi

if (( CHANGE_HOSTNAME )); then
  if have raspi-config; then
    echo "==> [4/6] Setting the host name to '${NEW_HOSTNAME}'..."
    sudo raspi-config nonint do_hostname "${NEW_HOSTNAME}"
    PAGE_HOST="${NEW_HOSTNAME}.local"
  elif have hostnamectl; then
    echo "==> [4/6] Setting the host name to '${NEW_HOSTNAME}'..."
    sudo hostnamectl set-hostname "${NEW_HOSTNAME}"
    PAGE_HOST="${NEW_HOSTNAME}.local"
  else
    echo "==> [4/6] [SKIP] No tool to set the host name. Keeping '$(hostname)'."
    PAGE_HOST="$(hostname).local"
  fi
else
  echo "==> [4/6] Keeping the host name '$(hostname)'."
  PAGE_HOST="$(hostname).local"
fi

if ! have python3 || ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "[ERROR] The server needs Python 3.10 or newer. Found: $(python3 --version 2>&1 || echo 'no python3')." >&2
  echo "        Use Raspberry Pi OS Bookworm (or newer), or install a newer Python." >&2
  exit 1
fi

echo "==> [5/6] Setting up Python virtual environment..."
mkdir -p "${SERVER_DIR}/uploads"
python3 -m venv "${SERVER_DIR}/venv"
"${SERVER_DIR}/venv/bin/pip" install --upgrade pip
"${SERVER_DIR}/venv/bin/pip" install -r "${SERVER_DIR}/requirements.txt"

if ! have systemctl; then
  echo "==> [6/6] [SKIP] systemd not found, so there is no service."
  echo ""
  echo "[OK] The server is installed. Start it with:"
  echo "     ${SERVER_DIR}/venv/bin/python ${SERVER_DIR}/app.py"
  exit 0
fi

echo "==> [6/6] Installing systemd service (${SERVICE_NAME})..."
sudo tee "/etc/systemd/system/${SERVICE_NAME}" > /dev/null << EOF
[Unit]
Description=ExtruH A3 Pen Plotter G-Code Server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${CURRENT_USER}
WorkingDirectory=${SERVER_DIR}
Environment=PYTHONUNBUFFERED=1
Environment=EXTRUH_PEN_LIFT=${PEN_LIFT}
Environment=EXTRUH_PORT=${BOARD_PORT}
ExecStart=${SERVER_DIR}/venv/bin/python ${SERVER_DIR}/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "${SERVICE_NAME}"

echo ""
echo "[OK] Setup complete!"
echo "     Reboot now to apply the UART, group and host name changes: sudo reboot"
echo "     After reboot, open: http://${PAGE_HOST}:5000"
echo "     If the name does not work, use the IP address: http://$(hostname -I | awk '{print $1}'):5000"
echo "     See the log with:   journalctl -u ${SERVICE_NAME} -f"
