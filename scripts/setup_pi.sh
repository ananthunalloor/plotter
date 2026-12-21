#!/usr/bin/env bash
# Set up the Raspberry Pi Zero W for the ExtruH Pi server.
#
# Usage: scripts/setup_pi.sh [--hostname NAME | --keep-hostname] [--pen-lift servo|stepper]
#                            [--port DEVICE]
#
#   --hostname NAME   name of the Pi on the network (default: extruh)
#                     The page is then at http://NAME.local:5000
#   --keep-hostname   do not change the name of the Pi
#   --pen-lift MODE   servo (default) or stepper (pen lift motor on the Z axis)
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

usage() { sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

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

echo "==> [1/6] Updating OS and installing Python venv and avahi (for the .local name)..."
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip avahi-daemon

echo "==> [2/6] Enabling hardware UART (/dev/serial0) & disabling serial console..."
sudo raspi-config nonint do_serial_cons 1
sudo raspi-config nonint do_serial_hw 0

echo "==> [3/6] Adding '${CURRENT_USER}' to dialout group..."
sudo usermod -aG dialout "${CURRENT_USER}"

if (( CHANGE_HOSTNAME )); then
  echo "==> [4/6] Setting the host name to '${NEW_HOSTNAME}'..."
  sudo raspi-config nonint do_hostname "${NEW_HOSTNAME}"
  PAGE_HOST="${NEW_HOSTNAME}.local"
else
  echo "==> [4/6] Keeping the host name '$(hostname)'."
  PAGE_HOST="$(hostname).local"
fi

echo "==> [5/6] Setting up Python virtual environment..."
mkdir -p "${SERVER_DIR}/uploads"
python3 -m venv "${SERVER_DIR}/venv"
"${SERVER_DIR}/venv/bin/pip" install --upgrade pip
"${SERVER_DIR}/venv/bin/pip" install -r "${SERVER_DIR}/requirements.txt"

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
