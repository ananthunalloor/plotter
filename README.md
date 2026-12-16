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
│   ├── app.py                      # Entry point: starts the Flask server on port 5000
│   ├── extruh_pi/                  # Server code and web page
│   │   ├── config.py               # Ports, pen commands, bed size
│   │   ├── grbl.py                 # Serial link to grblHAL (128-byte buffer streaming)
│   │   ├── macros.py               # Pen change, pen clean and trace-bounds commands
│   │   ├── gcode.py                # G-code reader: bounds and preview lines
│   │   ├── jobs.py                 # Uploaded files and the selected file
│   │   ├── routes.py               # HTTP routes (the desktop app uses the same ones)
│   │   ├── templates/              # Jinja templates (Tailwind classes)
│   │   └── static/                 # Built CSS and the page JavaScript
│   ├── assets/tailwind.css         # Tailwind source (colours of the desktop app theme)
│   ├── package.json                # Tailwind build. Only for development, the Pi needs no Node
│   ├── pyproject.toml              # uv project (flask, pyserial)
│   ├── requirements.txt            # Same packages, used by scripts/setup_pi.sh (pip)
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

## Pi Server Web Page
Open `http://extruh.local:5000` in a browser. The page uses the "Midnight Slate" colours of the desktop app. It has a toolpath view, a file list, job and pen buttons, a jog pad and a console. It also works on a phone. The **ABORT** button is always in view.

Run it on a computer without the Pico (the page shows "Pico not connected"):
```bash
cd pi-server
uv run app.py
```

The page is styled with Tailwind. The built file `pi-server/extruh_pi/static/css/app.css` is in the repo, so the Pi needs no Node. After you change a template, a script or `assets/tailwind.css`, build the CSS again:
```bash
cd pi-server
npm install
npm run build:css      # or: npm run watch:css
```
