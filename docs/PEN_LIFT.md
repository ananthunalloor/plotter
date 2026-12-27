# Pen lift on a stepper motor

The pen goes up and down with an SG90 servo by default. You can use a stepper motor instead.
The stepper motor is the **Z axis**. **Z = 0 is pen up.** Pen down is a negative Z (for example -3 mm).

The G-code files do not change. They keep `M3 S120` (pen up) and `M3 S40` (pen down).

| Controller | Who changes `M3 S...` into a Z move |
| :--- | :--- |
| Arduino Nano | The Nano firmware. It also accepts `G0 Z...` and `$J=G91 Z...`. |
| Pico (grblHAL) | The Pi server and the motion tester. grblHAL has no `M3` for a stepper, so they send `G0 Z0` (up) and `G0 Z-3` (down). G-code that goes to the Pico by another program does not lift the pen. |

> **The pen must be UP when the controller starts.** The controller takes this position as Z = 0.
> After a power cut with the pen down: lift the pen (Z+ button in the motion tester), then click **Set Z0**.

## Pico: third TMC2209 on the Z axis

The pin map of the firmware already has the Z axis. Wire a third TMC2209 like the other two:

| Component | Pin | Connects To | Notes |
| :--- | :--- | :--- | :--- |
| **TMC2209 #3 (pen lift / Z)** | `STEP` | `GP4` (Pin 6) | 3.3V logic |
| | `DIR` | `GP7` (Pin 10) | 3.3V logic |
| | `EN` | `GP14` (Pin 19) | Shared with driver #1 and #2 |
| | `PDN / UART` | Shared UART bus (`GP9` + `GP8` via 1kΩ) | Same bus as driver #1 and #2 |
| | `MS1` / `MS2` | `GND` / `3V3(OUT)` | **UART Address `2`** (`0b10`) |
| | `DIAG` | Not connected | The pen lift has no limit switch |
| | `VIO` / `GND` | `3V3(OUT)` / `GND` | Logic power (3.3V) |
| | `VMOT` / `GND` | `12V–24V PSU (+)` / `PSU (-)` | Add **100µF 35V** cap across VMOT/GND |

1. Wire the driver and the motor. Take the SG90 servo off, or leave it unused.
2. Send the settings: `./scripts/push_grbl_config.sh --pen-stepper`
   (`firmware/extruh_pen_stepper.gcode`: `$102` steps/mm, `$112` rate, `$122` accel, `$132` travel,
   `$142` current, `$152` microsteps, `$212` hold current, `$338=7`).
   The firmware you have now already has the Z axis. You do not need to flash it again.
   A new build only changes the default current (`--pen-current MA`).
3. Pi server: `./scripts/setup_pi.sh --pen-lift stepper`. Or set `EXTRUH_PEN_LIFT=stepper` for the
   service. The pen-down depth is `EXTRUH_PEN_Z_DOWN` (mm, default `-3`).
4. Motion tester: **Pen lift** > **Stepper (Z axis)**.

Other drivers (A4988, DRV8825): wire STEP to `GP4`, DIR to `GP7`, EN to `GP14`. Delete the four TMC lines
in `firmware/extruh_pen_stepper.gcode` (`$338`, `$142`, `$152`, `$212`) and set the current on the driver.

## Arduino Nano

1. Put a driver (A4988) in the **Z** slot of the CNC shield. Use the same motor current rules as X and Y.
2. In `extruh_nano_test.ino` set `PEN_LIFT_STEPPER 1`, then check `PEN_MICROSTEPS` (the jumpers of the
   Z driver; on many shields they do not work, so it is 1), `PEN_MM_PER_TURN`, `PEN_DOWN_MM` and `PEN_DIR_INVERT`.
3. The pins are `D4` (STEP) and `D7` (DIR). With `SHIELD_STEP_DIR_SWAPPED 1` they swap, like X and Y: `D7` (STEP) and `D4` (DIR).
   The servo pin `D11` is not used.
4. The Nano limits Z to 0 down to `-PEN_MAX_MM`.

### 28BYJ-48 with a ULN2003 board

1. Set `PEN_LIFT_STEPPER 1` and `PEN_STEPPER_ULN2003 1`. The Z socket stays empty.
2. Connect the board as in [WIRING.md](WIRING.md#option-pen-lift-with-a-28byj-48-and-a-uln2003-board).
3. Pi server: `--pen-lift stepper`. Motion tester: **Stepper (Z / 28BYJ-48)**. The desktop app needs no change.
4. Set `ULN_MM_PER_TURN`. The Calibration Wizard (step "Pen lift") gives the factor: divide the value by it.
   `PEN_MM_PER_TURN` and `PEN_MICROSTEPS` have no effect with this motor.

## 28BYJ-48 on the Pico

1. Build: `./firmware/build_grblhal.sh --pen-28byj48`. Flash the file that ends in `_28byj48.uf2`.
2. Connect the ULN2003 board as in [WIRING.md](WIRING.md#option-28byj-48-on-the-pico). No TMC2209 #3.
3. Send the settings: `./scripts/push_grbl_config.sh --pen-28byj48`.
4. Pi server: `--pen-lift stepper`. Motion tester: **Stepper (Z / 28BYJ-48)**.
5. Measure the travel. The Calibration Wizard (step "Pen lift") corrects `$102`.
6. The pen moves the wrong way: `$3=4`.

The pen must be up at power-up. The coils are off when the pen does not move.

## Set the depth

1. Lift the pen with **Z+ 0.5** until it is clear of the paper. Click **Set Z0** (`G92 Z0`).
2. Click **Pen Down**. The pen must touch the paper with a little spring force, not hard.
   Change the **Pen-down Z** slider (motion tester) or `EXTRUH_PEN_Z_DOWN` (Pi server) until it is right.
3. Check the steps: send `G91 G0 Z10`. The pen must move 10 mm. If not, change `$102` (Pico) or
   `PEN_MM_PER_TURN` and `PEN_MICROSTEPS` (Nano). Steps per mm = 200 x microsteps / mm per turn.
4. The pen moves the wrong way: `$3=4` (Pico) or `PEN_DIR_INVERT 1` (Nano).

## Speed

Each stroke needs a lift. With 3 mm at 400 mm/min a lift takes about 0.5 s, more than a servo.
Use the smallest depth that works. Raise `$112` (Pico) or `PEN_FEED_MM` (Nano) only if the motor
does not lose steps.

## Not tested on the machine yet

The Nano code and the host code are tested with a mock Arduino and a fake board. Test the real
machine first with the pen out of the holder.
