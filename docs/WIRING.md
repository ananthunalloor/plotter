# ExtruH A3 Hardware & Wiring Guide

Two boards can run the plotter. Use one of them.

| Board | Use | Section |
| :--- | :--- | :--- |
| Raspberry Pi Pico / Pico 2 with grblHAL and TMC2209 drivers | The main machine (sensorless homing, 256 microsteps) | [Pico](#pico-with-tmc2209-main-machine) |
| Arduino Nano with a CNC Shield V4.0 and A4988 drivers | Test setup (no homing, soft limits) | [Arduino Nano](#arduino-nano-with-a-cnc-shield-test-setup) |

The pen goes up and down with an SG90 servo (default) or with a stepper motor. See [PEN_LIFT.md](PEN_LIFT.md) for the stepper.

## Pico with TMC2209 (main machine)

*Note: Pin assignments follow the standard grblHAL RP2040/RP2350 layout (`UART0` for host fallback, `UART1` for the shared TMC2209 bus). Run `$pins` in the grblHAL console after flashing to verify your exact compiled pin map.*

### Pin-to-Pin Wiring Table

| Component | Pin | Connects To (Pico 2 / Power) | Notes |
| :--- | :--- | :--- | :--- |
| **TMC2209 #1 (Motor A / X)** | `STEP` | `GP2` (Pin 4) | 3.3V logic |
| | `DIR` | `GP5` (Pin 7) | 3.3V logic |
| | `EN` | `GP14` (Pin 19) | Shared active-low Enable |
| | `PDN / UART` | `GP9` (Pin 12, RX) + `GP8` (Pin 11, TX via **1kΩ**) | Shared single-wire UART bus |
| | `MS1` / `MS2` | `GND` / `GND` | **UART Address `0`** (`0b00`). Only the address. Not the microsteps. |
| | `DIAG` | `GP16` (Pin 21) + **10kΩ pull-down** to `GND` | X Sensorless Homing trigger |
| | `VIO` / `GND` | `3V3(OUT)` (Pin 36) / `GND` (Pin 38) | Logic power (3.3V) |
| | `VMOT` / `GND` | `12V–24V PSU (+)` / `PSU (-)` | Add **100µF 35V** cap across VMOT/GND |
| **TMC2209 #2 (Motor B / Y)** | `STEP` | `GP3` (Pin 5) | 3.3V logic |
| | `DIR` | `GP6` (Pin 9) | 3.3V logic |
| | `EN` | `GP14` (Pin 19) | Shared with Driver #1 |
| | `PDN / UART` | Shared UART bus (`GP9` + `GP8` via 1kΩ) | Same bus as Driver #1 |
| | `MS1` / `MS2` | `3V3(OUT)` / `GND` | **UART Address `1`** (`0b01`). Only the address. Not the microsteps. |
| | `DIAG` | `GP17` (Pin 22) + **10kΩ pull-down** to `GND` | Y Sensorless Homing trigger |
| | `VIO` / `GND` | `3V3(OUT)` / `GND` | Logic power (3.3V) |
| | `VMOT` / `GND` | `12V–24V PSU (+)` / `PSU (-)` | Add **100µF 35V** cap across VMOT/GND |
| **TMC2209 #3 (Pen lift / Z)**, option | `STEP` | `GP4` (Pin 6) | 3.3V logic. Only with a pen-lift stepper. |
| | `DIR` | `GP7` (Pin 10) | 3.3V logic |
| | `EN` | `GP14` (Pin 19) | Shared with Driver #1 and #2 |
| | `PDN / UART` | Shared UART bus (`GP9` + `GP8` via 1kΩ) | Same bus as Driver #1 and #2 |
| | `MS1` / `MS2` | `GND` / `3V3(OUT)` | **UART Address `2`** (`0b10`) |
| | `DIAG` | Not connected | The pen lift has no limit switch |
| | `VIO` / `GND` | `3V3(OUT)` / `GND` | Logic power (3.3V) |
| | `VMOT` / `GND` | `12V–24V PSU (+)` / `PSU (-)` | Add **100µF 35V** cap across VMOT/GND |
| **SG90 Pen Servo** (default pen lift) | `Signal` (Orange) | `GP15` (Pin 20) | 50 Hz Spindle/Servo PWM |
| | `VCC` (Red) | External **5V BEC / Buck** (from 12–24V PSU) | *Avoid Pico 3V3; VBUS only if PSU ≥ 2A* |
| | `GND` (Brown) | Common `GND` (Pico 2 + 5V BEC + PSU) | Shared ground required |
| **Pi Zero W (Primary)** | Micro-USB **Data** Port | Pico 2 Micro-USB Port (OTG cable) | Enumerates as `/dev/ttyACM0` |
| **Pi Zero W (UART Fallback)** | `GPIO 14` (TX, Pin 8) | Pico 2 `GP1` (UART0 RX, Pin 2) | 3.3V logic |
| | `GPIO 15` (RX, Pin 10) | Pico 2 `GP0` (UART0 TX, Pin 1) | 3.3V logic |
| | `GND` (Pin 6) | Pico 2 `GND` (Pin 3) | Common ground |

### Option: 28BYJ-48 on the Pico

Needs the firmware from `build_grblhal.sh --pen-28byj48`. It replaces TMC2209 #3 and the servo.

| ULN2003 board | Connects To | Notes |
| :--- | :--- | :--- |
| `IN1` / `IN2` / `IN3` / `IN4` | `GP10` (Pin 14) / `GP11` (Pin 15) / `GP12` (Pin 16) / `GP13` (Pin 17) | 3.3V logic |
| `+` (5V) | 5V BEC | Not a Pico pin. The motor takes about 0.2 A. |
| `-` (GND) | Common `GND` | |
| Motor socket | 28BYJ-48 (5 V type) plug | |

Use the servo **or** TMC2209 #3. Do not wire both to the pen. The firmware also names `GP18` (Z limit) and `GP19` (spindle enable). Nothing is wired to them.

### Circuit Diagram
![Pico driver circuit: Pi Zero W, Pico, two TMC2209 drivers, an optional third driver for the pen lift, motors, pen servo and power](pico-driver-circuit.svg)

The same label means the same wire. All grounds are joined. Dashed parts are the pen-lift stepper option. The table above lists every pin.

### Microsteps

The X and Y TMC2209 drivers run at **256 microsteps**. The Pico sets this over the UART line with `$150/$151=256` (`firmware/extruh_a3_grblhal.gcode`). The `MS1` and `MS2` pins only set the UART address (0, 1 and 2). They do not set the microsteps, so no wire is needed for 256.

- Steps per mm: `$100/$101=1280` (200 steps x 256 / 40 mm per turn). If you change the microsteps, change `$100/$101` too.
- Step rate: up to about 190 kHz when both axes run at their max rate (`$110/$111`=4500 mm/min). A diagonal move at F4500 needs about 140 kHz. Keep the `STEP` wires short.
- `scripts/push_grbl_config.sh` prints the step rate and warns if it is too high.
- The pen-lift driver (option) runs at 16 microsteps (`$152=16`, `$102=400`). It is set in `firmware/extruh_pen_stepper.gcode`. Its step rate is low.

### ASCII Wiring Diagram

```text
  +-------------------+        USB OTG Data (/dev/ttyACM0)       +------------------------+
  |  Pi Zero W        |==========================================|  Raspberry Pi Pico 2   |
  |                   |                                          |  (RP2350 - 3.3V Logic) |
  | GPIO14 (TX, P8) --+----[UART Fallback /dev/serial0]--------->| GP1 (UART0 RX, P2)     |
  | GPIO15 (RX, P10)<-+------------------------------------------| GP0 (UART0 TX, P1)     |
  | GND (P6)        --+------------------------------------------| GND (P3)               |
  +-------------------+                                          |                        |
                                                                 | GP2  (X_STEP) ---------+--> TMC #1 STEP
  +-------------------+                                          | GP5  (X_DIR)  ---------+--> TMC #1 DIR
  | 12V-24V DC PSU    |                                          | GP3  (Y_STEP) ---------+--> TMC #2 STEP
  |  (+) -------+-----+---> TMC #1 VMOT (+ 100uF cap to GND)     | GP6  (Y_DIR)  ---------+--> TMC #2 DIR
  |             +-----+---> TMC #2 VMOT (+ 100uF cap to GND)     | GP4  (Z_STEP) - - - - -+--> TMC #3 STEP (option)
  |             +-----+---> TMC #3 VMOT (option, + 100uF cap)    | GP7  (Z_DIR)  - - - - -+--> TMC #3 DIR  (option)
  |             +-----+---> [5V Buck/BEC] ---> SG90 VCC (Red)    | GP14 (EN)     ---------+--> TMC #1, #2 (& #3) EN
  |  (-) -------------+---> Common GND (All Boards + Caps)       |                        |
  +-------------------+                                          | GP8  (UART1 TX)--[1kR]-+--+
                                                                 | GP9  (UART1 RX)--------+--+--> TMC #1, #2 (& #3) PDN/UART (one wire)
  SG90 Pen Servo (default pen lift):                             |                        |
   Signal (Orange) <---------------------------------------------+ GP15 (PWM)             |
   GND    (Brown)  ------> Common GND                            | GP16 (X_LIM)  <--------+--- TMC #1 DIAG (10k to GND)
                                                                 | GP17 (Y_LIM)  <--------+--- TMC #2 DIAG (10k to GND)
  TMC2209 Address Strapping:                                     | 3V3(OUT)      ---------+--> TMC #1, #2 (& #3) VIO
   TMC #1 (Addr 0): MS1 = GND, MS2 = GND                         +------------------------+
   TMC #2 (Addr 1): MS1 = 3V3, MS2 = GND
   TMC #3 (Addr 2): MS1 = GND, MS2 = 3V3  (option: pen-lift stepper)
   (MS1/MS2 do not set the microsteps. UART sets them: $150/$151.)
```

## Arduino Nano with a CNC Shield (test setup)

The Nano sits on a CNC Shield V4.0. Three A4988 drivers plug into the shield (X, Y and Z). The sketch is `firmware/extruh_nano_test/extruh_nano_test.ino`. It has no homing. The Nano takes the head position at power-up as X0 Y0.

### Pin-to-Pin Wiring Table

| Component | Pin | Connects To (Nano / shield) | Notes |
| :--- | :--- | :--- | :--- |
| **Pi Zero W** | Micro-USB **Data** Port | Nano USB port (OTG adapter + USB cable) | `/dev/ttyUSB0` (CH340) or `/dev/ttyACM0`. The Pi also powers the Nano. |
| **A4988 X (Motor A)** | `STEP` / `DIR` | `D5` / `D2` | Default (`SHIELD_STEP_DIR_SWAPPED 1`). With `0`: `D2` / `D5`. |
| **A4988 Y (Motor B)** | `STEP` / `DIR` | `D6` / `D3` | With `0`: `D3` / `D6`. |
| **A4988 Z (Pen lift)**, option | `STEP` / `DIR` | `D7` / `D4` | With `0`: `D4` / `D7`. Needs `PEN_LIFT_STEPPER 1`. |
| **All A4988** | `EN` | `D8` | Shared active-low Enable |
| | `MS1` / `MS2` / `MS3` | Jumpers on the shield | 1/8 step (`MICROSTEPS 8`): jumpers on `MS1` and `MS2`. Many clones ignore them. |
| | `VMOT` / `GND` | Shield power terminal, `12V–24V PSU (+)` / `PSU (-)` | Add a **100µF 35V** cap across VMOT/GND |
| | `VDD` | Shield 5V (from the Nano) | Logic power |
| **SG90 Pen Servo** (default pen lift) | `Signal` (Orange) | `D11` | Not used with `PEN_LIFT_STEPPER 1` |
| | `VCC` (Red) | External **5V BEC / Buck** (from 12–24V PSU) | *Avoid the Nano 5V pin* |
| | `GND` (Brown) | Common `GND` (shield + 5V BEC + PSU) | Shared ground required |
| **Limit switches** | None | None | Put the head in the corner (X0 Y0) before you connect |

Do not wire the Nano `TX` / `RX` (5V) to the Pi GPIO (3.3V). Use the USB cable.

### Circuit Diagram
### Option: pen lift with a 28BYJ-48 and a ULN2003 board

In the sketch, set `PEN_LIFT_STEPPER 1` and `PEN_STEPPER_ULN2003 1`. The Z socket stays empty. In the Pi server, set `EXTRUH_PEN_LIFT=stepper`.

| ULN2003 board | Connects To | Notes |
| :--- | :--- | :--- |
| `IN1` / `IN2` / `IN3` / `IN4` | Nano `A0` / `A1` / `A2` / `A3` | If your shield has no pins for these, use other free pins and change `ULN_IN1` to `ULN_IN4`. |
| `+` (5V) | 5V BEC | Not the Nano 5V pin: the motor takes about 0.2 A. |
| `-` (GND) | Common `GND` | |
| Motor socket | 28BYJ-48 (5 V type) plug | |

- The pen must be up when the Nano starts.
- Set `ULN_MM_PER_TURN` to your pen mechanism. Send `G0 Z-3`, measure the travel. New value = old value x travel / 3.
- Wrong direction: set `PEN_DIR_INVERT 1`.

![Arduino Nano circuit: Pi Zero W, Nano on a CNC shield, three A4988 drivers, motors, pen servo or ULN2003 board with 28BYJ-48, and power](nano-cnc-shield-circuit.svg)

The same label means the same wire. All grounds are joined. Dashed parts are the pen-lift stepper option.

### Connect to the Pi server

- The Nano restarts each time the port opens. It then takes the head position as X0 Y0. Put the head in the corner first.
- With more than one USB serial device, set the port: `./scripts/setup_pi.sh --port /dev/ttyUSB0`.
- With a stepper pen lift, set `PEN_LIFT_STEPPER 1` in the sketch and `EXTRUH_PEN_LIFT=stepper` in the Pi server together.
- Microsteps and the pen stepper are explained in [PEN_LIFT.md](PEN_LIFT.md#arduino-nano).

### ASCII Wiring Diagram

```text
  +-------------------+      USB cable + OTG adapter         +---------------------------+
  |  Pi Zero W        |======================================|  Arduino Nano             |
  |  (micro-USB DATA) |   /dev/ttyUSB0 or /dev/ttyACM0       |  on CNC Shield V4.0       |
  +-------------------+   (the Pi also powers the Nano)      |  (ATmega328P - 5V Logic)  |
                                                             |                           |
  +-------------------+                                      | D5  (X_STEP) -------------+--> A4988 X STEP
  | 12V-24V DC PSU    |                                      | D2  (X_DIR)  -------------+--> A4988 X DIR
  |  (+) -------------+---> Shield VMOT (+ 100uF cap to GND) | D6  (Y_STEP) -------------+--> A4988 Y STEP
  |  (-) -------------+---> Shield GND                       | D3  (Y_DIR)  -------------+--> A4988 Y DIR
  +-------------------+   (+ [5V Buck/BEC] for the servo)    | D7  (Z_STEP) - - - - - - -+--> A4988 Z STEP (option)
                                                             | D4  (Z_DIR)  - - - - - - -+--> A4988 Z DIR  (option)
  SG90 Pen Servo (default pen lift):                         | D8  (EN)     -------------+--> A4988 X, Y (& Z) EN
   Signal (Orange) <-----------------------------------------+ D11 (PWM)                 |
   GND    (Brown)  ------> Common GND (BEC + Shield)         +---------------------------+
   VCC    (Red)    ------> 5V BEC

  Default pins: SHIELD_STEP_DIR_SWAPPED 1.
  With 0: STEP = D2 / D3 / D4 and DIR = D5 / D6 / D7.
```
