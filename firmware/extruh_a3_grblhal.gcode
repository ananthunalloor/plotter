; ExtruH A3 Pen Plotter - grblHAL RP2350 + 2x TMC2209 UART + SG90 Servo
; Microsteps: 256. Steps/mm = 200 steps x 256 / 40 mm per turn (20T GT2) = 1280.
; Change $150/$151 and $100/$101 together. $100/$101 must follow the microsteps.
$0=2            ; Step pulse (us). The default is too long for the step rate of 256 microsteps.
$100=1280.000   ; X steps/mm (1.8 deg, 1/256 microstep, 20T GT2)
$101=1280.000   ; Y steps/mm
$102=80.000     ; Z steps/mm (dummy for the servo pen. A pen lift stepper: extruh_pen_stepper.gcode)
$130=425.000    ; X max travel (mm)
$131=305.000    ; Y max travel (mm)
; The Pico must make up to (X rate + Y rate) / 60 x 1280 = 192 kHz steps at these rates (H-Bot).
; push_grbl_config.sh prints this number. Raise the rates only after a test of the real machine.
$110=4500.000   ; X max rate (mm/min)
$111=4500.000   ; Y max rate (mm/min)
$120=250.000    ; X accel (mm/sec^2)
$121=250.000    ; Y accel (mm/sec^2)
$1=255          ; Lock steppers when idle (multi-color registration). Keep 255.
                ; $1 cannot wait longer than 254 ms. The Pi server releases the motors with
                ; $SLP (Release motors button, or --idle-release). Only Ctrl-X wakes the board.
$62=1           ; Sleep mode on. Without it, $SLP does nothing (Release motors).
$338=3          ; Enable TMC2209 UART on X+Y
$339=3          ; Enable Sensorless Homing on X+Y
$140=800        ; X RMS current (mA)
$141=800        ; Y RMS current (mA)
$150=256        ; X microstepping (TMC2209 MRES 0 = native 256 microsteps)
$151=256        ; Y microstepping
$200=80         ; X StallGuard4 fast (seek) threshold. Tune with $HX. Higher = stops sooner.
$201=80         ; Y StallGuard4 fast (seek) threshold. Tune with $HY.
$210=50         ; X hold current (%)
$211=50         ; Y hold current (%)
$220=80         ; X StallGuard4 slow (feed) threshold. Start with the same value as $200.
$221=80         ; Y StallGuard4 slow (feed) threshold.
$22=1           ; Enable homing
; $5=3          ; Limit invert. DIAG goes HIGH on a stall. Try this if homing alarms at once or never stops.
$23=3           ; Homing dir mask (X-, Y-)
$24=600.000     ; Homing locate feed (mm/min)
$25=1800.000    ; Homing search seek (mm/min)
$27=3.000       ; Homing pull-off (mm)
$44=1           ; Homing cycle 1: X only
$45=2           ; Homing cycle 2: Y only (sequential for H-Bot)
$46=0           ; Homing cycle 3: disabled
$20=0           ; Soft limits OFF until homing is verified, then set $20=1
$30=255         ; Max servo S value
$31=0           ; Min servo S value
$32=0           ; Laser mode OFF
$33=50.0        ; 50 Hz RC servo PWM
$35=2.5         ; 0.5 ms min pulse (2.5% of 20ms)
$36=12.5        ; 2.5 ms max pulse (12.5% of 20ms)
