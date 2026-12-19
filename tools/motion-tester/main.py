#!/usr/bin/env python3
"""
ExtruH Motion Tester: test the motors from a laptop. No Raspberry Pi is needed.

Connects over USB to the Arduino Nano test sketch or to the Pico (grblHAL).
Start it with:  uv run main.py        (or from the repo root:  make motion)

The code is in the extruh_motion package:
  constants.py  settings and limits    controller.py  serial link and machine state
  gcode.py      read G-code, preview   state.py       the shared machine and screen state
  files.py      load files             actions.py     jog, tests, plot
  gui/          the window panels
"""

from extruh_motion.app import main

if __name__ == "__main__":
    main()
