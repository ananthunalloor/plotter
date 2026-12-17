# ExtruH A3 Hardware & Wiring Guide

*Note: Pin assignments follow the standard grblHAL RP2040/RP2350 layout (`UART0` for host fallback, `UART1` for the shared TMC2209 bus). Run `$pins` in the grblHAL console after flashing to verify your exact compiled pin map.*

## Pin-to-Pin Wiring Table

| Component | Pin | Connects To (Pico 2 / Power) | Notes |
| :--- | :--- | :--- | :--- |
| **TMC2209 #1 (Motor A / X)** | `STEP` | `GP2` (Pin 4) | 3.3V logic |
| | `DIR` | `GP5` (Pin 7) | 3.3V logic |
| | `EN` | `GP14` (Pin 19) | Shared active-low Enable |
| | `PDN / UART` | `GP9` (Pin 12, RX) + `GP8` (Pin 11, TX via **1kΩ**) | Shared single-wire UART bus |
| | `MS1` / `MS2` | `GND` / `GND` | **UART Address `0`** (`0b00`) |
| | `DIAG` | `GP16` (Pin 21) + **10kΩ pull-down** to `GND` | X Sensorless Homing trigger |
| | `VIO` / `GND` | `3V3(OUT)` (Pin 36) / `GND` (Pin 38) | Logic power (3.3V) |
| | `VMOT` / `GND` | `12V–24V PSU (+)` / `PSU (-)` | Add **100µF 35V** cap across VMOT/GND |
| **TMC2209 #2 (Motor B / Y)** | `STEP` | `GP3` (Pin 5) | 3.3V logic |
| | `DIR` | `GP6` (Pin 9) | 3.3V logic |
| | `EN` | `GP14` (Pin 19) | Shared with Driver #1 |
| | `PDN / UART` | Shared UART bus (`GP9` + `GP8` via 1kΩ) | Same bus as Driver #1 |
| | `MS1` / `MS2` | `3V3(OUT)` / `GND` | **UART Address `1`** (`0b01`) |
| | `DIAG` | `GP17` (Pin 22) + **10kΩ pull-down** to `GND` | Y Sensorless Homing trigger |
| | `VIO` / `GND` | `3V3(OUT)` / `GND` | Logic power (3.3V) |
| | `VMOT` / `GND` | `12V–24V PSU (+)` / `PSU (-)` | Add **100µF 35V** cap across VMOT/GND |
| **SG90 Pen Servo** | `Signal` (Orange) | `GP15` (Pin 20) | 50 Hz Spindle/Servo PWM |
| | `VCC` (Red) | External **5V BEC / Buck** (from 12–24V PSU) | *Avoid Pico 3V3; VBUS only if PSU ≥ 2A* |
| | `GND` (Brown) | Common `GND` (Pico 2 + 5V BEC + PSU) | Shared ground required |
| **Pi Zero W (Primary)** | Micro-USB **Data** Port | Pico 2 Micro-USB Port (OTG cable) | Enumerates as `/dev/ttyACM0` |
| **Pi Zero W (UART Fallback)** | `GPIO 14` (TX, Pin 8) | Pico 2 `GP1` (UART0 RX, Pin 2) | 3.3V logic |
| | `GPIO 15` (RX, Pin 10) | Pico 2 `GP0` (UART0 TX, Pin 1) | 3.3V logic |
| | `GND` (Pin 6) | Pico 2 `GND` (Pin 3) | Common ground |

## Circuit Diagram
![Pico driver circuit: Pi Zero W, Pico, two TMC2209 drivers, two motors, pen servo and power](pico-driver-circuit.svg)

The same label means the same wire. All grounds are joined. The table above lists every pin.

## ASCII Wiring Diagram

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
  |             +-----+---> TMC #2 VMOT (+ 100uF cap to GND)     | GP14 (EN)     ---------+--> TMC #1 & #2 EN
  |             +-----+---> [5V Buck/BEC] ---> SG90 VCC (Red)    |                        |
  |  (-) -------------+---> Common GND (All Boards + Caps)       | GP8  (UART1 TX)--[1kR]-+--> TMC #1 PDN/UART
  +-------------------+                                          | GP9  (UART1 RX)--------+--> TMC #2 PDN/UART
                                                                 |                        |
  SG90 Pen Servo:                                                | GP16 (X_LIM)  <--------+--- TMC #1 DIAG (10k to GND)
   Signal (Orange) <---------------------------------------------+ GP15 (PWM)             |
   GND    (Brown)  ------> Common GND                            | GP17 (Y_LIM)  <--------+--- TMC #2 DIAG (10k to GND)
                                                                 | 3V3(OUT)      ---------+--> TMC #1 & #2 VIO
  TMC2209 Address Strapping:                                     +------------------------+
   TMC #1 (Addr 0): MS1 = GND, MS2 = GND
   TMC #2 (Addr 1): MS1 = 3V3, MS2 = GND
```
