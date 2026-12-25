; ExtruH A3 Pen Plotter - pen lift on a stepper motor (Z axis)
; Send it AFTER extruh_a3_grblhal.gcode:   scripts/push_grbl_config.sh --pen-stepper
; Z = 0 is "pen up". The pen goes down to a negative Z (the apps send G0 Z-3).
; The pen MUST be up when the Pico starts. grblHAL takes that position as Z = 0.
; Z steps/mm = 200 steps x microsteps / mm per turn. T8 lead screw (8 mm per turn), 16 microsteps: 400.
$102=400.000    ; Z steps/mm
$112=400.000    ; Z max rate (mm/min). The pen moves slowly, so it does not hit the paper.
$122=100.000    ; Z accel (mm/sec^2)
$132=10.000     ; Z max travel (mm)
; The next four lines are for a TMC2209 on Z (UART address 2). The settings file of X and Y
; has $338=3. Here the Z driver is on too. For an A4988 or DRV8825, delete these four lines.
$338=7          ; Enable TMC2209 UART on X+Y+Z
$142=400        ; Z RMS current (mA). Use the rating of the pen motor.
$152=16         ; Z microstepping
$212=50         ; Z hold current (%). The pen motor holds the pen down.
                ; All drivers share one enable pin (GP14). A motor release ($SLP) frees the
                ; pen motor too: the pen can fall. The Pi server lifts the pen first.
; $3=4          ; Direction invert mask. Use $3=4 if the pen goes down when it must go up.
