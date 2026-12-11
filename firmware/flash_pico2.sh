#!/usr/bin/env bash
set -euo pipefail

UF2_FILE="${1:-}"
if [[ -z "${UF2_FILE}" || ! -f "${UF2_FILE}" ]]; then
  echo "Usage: $0 <path-to-grblhal-rp2350.uf2>"
  exit 1
fi

echo "==> Hold BOOTSEL on the Raspberry Pi Pico 2 and plug it in via USB..."
MOUNT_DIR=""
for _ in $(seq 1 30); do
  for base in "/media/${USER}" "/run/media/${USER}" "/Volumes" "/mnt"; do
    for label in "RP2350" "RPI-RP2"; do
      if [[ -d "${base}/${label}" ]]; then
        MOUNT_DIR="${base}/${label}"
        break 3
      fi
    done
  done
  sleep 1
done

if [[ -z "${MOUNT_DIR}" ]]; then
  echo "[ERROR] Timed out waiting for RP2350/RPI-RP2 BOOTSEL drive."
  exit 1
fi

echo "==> Found Pico 2 at ${MOUNT_DIR}. Flashing ${UF2_FILE}..."
cp "${UF2_FILE}" "${MOUNT_DIR}/"
sync
echo "[OK] Flash complete! The Pico 2 will reboot automatically."
