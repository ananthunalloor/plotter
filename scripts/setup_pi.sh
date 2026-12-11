#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVER_DIR="${REPO_ROOT}/pi-server"
CURRENT_USER="$(whoami)"
SERVICE_NAME="extruh.service"

echo "==> [1/5] Updating OS and installing Python venv..."
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip

echo "==> [2/5] Enabling hardware UART (/dev/serial0) & disabling serial console..."
sudo raspi-config nonint do_serial_cons 1
sudo raspi-config nonint do_serial_hw 0

echo "==> [3/5] Adding '${CURRENT_USER}' to dialout group..."
sudo usermod -aG dialout "${CURRENT_USER}"

echo "==> [4/5] Setting up Python virtual environment..."
mkdir -p "${SERVER_DIR}/uploads"
python3 -m venv "${SERVER_DIR}/venv"
"${SERVER_DIR}/venv/bin/pip" install --upgrade pip
"${SERVER_DIR}/venv/bin/pip" install -r "${SERVER_DIR}/requirements.txt"

echo "==> [5/5] Installing systemd service (${SERVICE_NAME})..."
sudo tee "/etc/systemd/system/${SERVICE_NAME}" > /dev/null << EOF
[Unit]
Description=ExtruH A3 Pen Plotter G-Code Server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${CURRENT_USER}
WorkingDirectory=${SERVER_DIR}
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
echo "     Reboot now to apply UART and group permissions: sudo reboot"
echo "     After reboot, open: http://$(hostname -I | awk '{print $1}'):5000"
