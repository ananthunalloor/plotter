; ExtruH A3 Pen Plotter - pen lift on a 28BYJ-48 motor with a ULN2003 board
; Needs the firmware from:  firmware/build_grblhal.sh --pen-28byj48
; Send it AFTER extruh_a3_grblhal.gcode:   scripts/push_grbl_config.sh --pen-28byj48
; Z = 0 is "pen up". The pen goes down to a negative Z (the apps send G0 Z-3).
; The pen MUST be up when the Pico starts. grblHAL takes that position as Z = 0.
;
; Z steps/mm = 4096 half steps / mm of pen travel for one turn of the motor.
; 136.533 = 30 mm for one turn. It is a start value, so that a wrong value moves the
; pen too little, not too far. Measure: send "G0 Z-3". New $102 = old $102 x 3 / travel.
$102=136.533    ; Z steps/mm
$112=350.000    ; Z max rate (mm/min). About 800 half steps/s. More: the motor only hums.
$122=30.000     ; Z accel (mm/sec^2)
$132=10.000     ; Z max travel (mm)
$338=3          ; TMC2209 UART on X and Y only. The pen motor has no TMC2209.
; If you change $102, keep $112 at 800 x 60 / $102 or less.
; $3=4          ; Direction invert mask. Use $3=4 if the pen goes down when it must go up.
