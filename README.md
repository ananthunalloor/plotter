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
├── .github/workflows/              # CI: lint and CSS check (ci.yml), firmware build (firmware.yml)
├── docs/
│   ├── WIRING.md                   # Pin-to-pin tables & ASCII wiring diagrams (Pico and Arduino Nano)
│   ├── PEN_LIFT.md                 # Pen lift on a stepper motor: wiring, settings, depth
│   ├── pico-driver-circuit.svg     # Circuit diagram of the Pico driver (Pico, 2-3x TMC2209, servo, power)
│   └── nano-cnc-shield-circuit.svg # Circuit diagram of the Arduino Nano (CNC shield, 2-3x A4988, servo, power)
├── firmware/
│   ├── build_grblhal.sh            # Builds grblHAL (TMC2209, sensorless homing) for Pico / Pico 2 W
│   ├── extruh_a3_grblhal.gcode     # Tuned grblHAL $$ configuration
│   ├── extruh_pen_stepper.gcode    # Extra settings for a pen lift on a stepper motor (Z axis)
│   └── flash_pico2.sh              # Auto-detects RP2350 BOOTSEL drive & flashes .uf2
├── pi-server/
│   ├── app.py                      # Entry point: starts the server (options: --serial-port, --web-port, --list-ports)
│   ├── extruh_pi/                  # Server code and web page
│   │   ├── config.py               # Ports, pen commands, bed size
│   │   ├── ports.py                # Finds the driver board on Linux, macOS and Windows
│   │   ├── grbl.py                 # Serial link to grblHAL (128-byte buffer streaming)
│   │   ├── macros.py               # Pen change, pen clean and trace-bounds commands
│   │   ├── pen.py                  # Pen lift mode: M3 S... as a servo, or as Z moves for a stepper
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
├── tools/
│   └── motion-tester/              # Motor test app for a laptop (USB to the Nano or Pico, no Pi)
│       ├── main.py                 # Starts the motion tester (make motion)
│       ├── pyproject.toml          # uv project (imgui-bundle, pyserial)
│       └── extruh_motion/          # App code: serial link, G-code, jog and tests, GUI panels
├── scripts/
│   ├── setup_pi.sh                 # Pi Zero W OS, UART, venv & systemd setup
│   ├── push_grbl_config.sh         # Streams firmware/extruh_a3_grblhal.gcode to Pico 2
│   ├── setup_desktop.sh            # Installs uv & initializes desktop-app
│   └── sync_requirements.sh        # Makes pi-server/requirements.txt from pyproject.toml
├── Makefile                        # Short commands: make help
├── ruff.toml                       # Lint and format rules for Python
├── .editorconfig                   # Editor settings (indent, line ends)
└── .pre-commit-config.yaml         # Checks that run before each commit
```

## Quick Start
1. **Wire Hardware:** Follow `docs/WIRING.md`.
2. **Build and flash the Pico firmware:**
   ```bash
   ./firmware/build_grblhal.sh                    # makes firmware/dist/extruh_grblhal_*.uf2
   ./firmware/flash_pico2.sh firmware/dist/extruh_grblhal_pico2_w.uf2
   ```
   See [Build the Pico Firmware](#build-the-pico-firmware) for the options.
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

## Build the Pico Firmware
`firmware/build_grblhal.sh` builds [grblHAL](https://github.com/grblHAL/RP2040) with the TMC2209 UART driver and sensorless homing. It makes one `.uf2` file for each board in `firmware/dist/`. The default boards are `pico` and `pico2_w`.

```bash
./firmware/build_grblhal.sh                       # pico and pico2_w
./firmware/build_grblhal.sh -b pico2_w            # one board only
./firmware/build_grblhal.sh --current 1000 --no-corexy
./firmware/build_grblhal.sh --help                # all options
```

- The script needs `git`, `cmake`, `python3`, `arm-none-eabi-gcc` and `ninja`. For the Pico 2 it also needs `libusb`. It tells you what is missing.
- It downloads the Pico SDK and grblHAL into `firmware/.grblhal-build/`. The first build takes a few minutes.
- The pins are the ones in `docs/WIRING.md`. They are variables at the top of the script.
- CoreXY and StealthChop are on by default. StallGuard4 of the TMC2209 needs StealthChop.
- The StallGuard thresholds are settings, not build options. Set them with `$200`/`$201` (fast) and `$220`/`$221` (slow), and turn sensorless homing on with `$339=3`.

## Pi Server Web Page
Open `http://extruh.local:5000` in a browser. The page uses the "Midnight Slate" colours of the desktop app. It has a toolpath view, a file list, job and pen buttons, a jog pad and a console. It also works on a phone. The **ABORT** button is always in view.

### Run it on any device

The server runs on the Pi (the machine) and on any Linux, macOS or Windows computer. It finds the driver board on USB by itself (Pico, or Arduino Nano with a CH340 or FTDI chip). Without a board, the page shows "Disconnected" and the log says what to check.

```bash
cd pi-server
uv run app.py                         # or: python app.py (after: pip install -r requirements.txt)
```

The terminal shows the page address, for example `http://192.168.1.20:5000`, and the same log as the page. Stop it with Ctrl+C.

| Option | What it does |
| :--- | :--- |
| `--list-ports` | Shows the serial ports and the one the server would use. Then it stops. |
| `--serial-port PORT` | Uses this port: `/dev/ttyACM0` (Linux), `/dev/cu.usbmodem1101` (Mac), `COM3` (Windows). |
| `--web-port N` | Page port (default 5000). A Mac uses port 5000 for AirPlay: use `--web-port 5001`. |
| `--host 127.0.0.1` | Only this device can open the page (default: all devices in the network). |
| `--pen-lift stepper` | The pen goes up and down with a stepper motor (default: servo). |
| `--dev` | The Flask test server with error pages, for work on the code. |

Each option has an environment variable too: `EXTRUH_PORT`, `EXTRUH_WEB_PORT`, `EXTRUH_HOST`, `EXTRUH_PEN_LIFT`.

If the port does not open: on Linux add your user to the `dialout` group (`sudo usermod -aG dialout $USER`, then log in again). On Windows close every program that has the port open (serial monitor, Arduino IDE, the motion tester). Only one program can use the board at a time.

On the Pi, `scripts/setup_pi.sh` installs the server as a service that starts at power-up. The script also works on other Debian or Ubuntu devices: it skips the steps that only Raspberry Pi OS has.

The page is styled with Tailwind. The built file `pi-server/extruh_pi/static/css/app.css` is in the repo, so the Pi needs no Node. After you change a template, a script or `assets/tailwind.css`, build the CSS again:
```bash
cd pi-server
npm install
npm run build:css      # or: npm run watch:css
```
