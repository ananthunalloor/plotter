# ExtruH A3 Pen Plotter (Pi Zero W + Pico 2 + TMC2209 UART)

Complete end-to-end hardware, firmware, and software stack for an A3-sized **ExtruH H-Bot Pen Plotter** (`420 mm x 297 mm` usable travel; `425 mm x 305 mm` max travel).

## Hardware Stack
- **Host Controller (Wireless G-Code Server):** Raspberry Pi Zero W (Raspberry Pi OS Lite, 32-bit, headless)
- **Motion Controller:** Raspberry Pi Pico 2 (RP2350) running **grblHAL**
- **Stepper Drivers & Motors:** 2x TMC2209 (UART mode + StallGuard4 sensorless homing) + 2x NEMA 17 1.8° with 20T GT2 pulleys
- **Pen Lift:** 1x SG90 micro servo (50 Hz PWM)

## Repository Structure
```text
extruh-a3-plotter/
├── docs/WIRING.md                  # Pin-to-pin table & ASCII wiring diagram
├── firmware/
│   ├── extruh_a3_grblhal.gcode     # Tuned grblHAL $$ configuration
│   └── flash_pico2.sh              # Auto-detects RP2350 BOOTSEL drive & flashes .uf2
├── pi-server/
│   ├── app.py                      # Lightweight Flask + grblHAL server (128-byte buffer)
│   ├── requirements.txt
│   └── uploads/.gitkeep
├── desktop-app/
│   ├── pyproject.toml              # uv dependencies (imgui-bundle, vpype, vpype-gcode, vpype-occult)
│   ├── main.py                     # Starts the desktop SVG-to-GCode generator
│   └── extruh/                     # App code: G-code, vpype pipeline, Pi client, GUI windows
└── scripts/
    ├── setup_pi.sh                 # Pi Zero W OS, UART, venv & systemd setup
    ├── push_grbl_config.sh         # Streams firmware/extruh_a3_grblhal.gcode to Pico 2
    └── setup_desktop.sh            # Installs uv & initializes desktop-app
```

## Quick Start
1. **Wire Hardware:** Follow `docs/WIRING.md`.
2. **Flash Pico 2:**
   ```bash
   ./firmware/flash_pico2.sh ~/Downloads/grblHAL_RP2350.uf2
   ```
3. **Setup Pi Zero W:**
   ```bash
   ./scripts/setup_pi.sh
   sudo reboot
   ```
4. **Push grblHAL Config:**
   ```bash
   ./scripts/push_grbl_config.sh /dev/ttyACM0
   ```
5. **Setup Desktop `vpype` App:**
   ```bash
   ./scripts/setup_desktop.sh
   cd desktop-app && uv run main.py
   ```
