#!/usr/bin/env python3
"""
ExtruH A3 Pen Plotter - Flask + grblHAL server for the Pi Zero W.

Start it with:  python app.py
The code is in the extruh_pi package:
  config.py   settings          gcode.py    read G-code, find bounds
  grbl.py     serial link       macros.py   pen and bounds commands
  jobs.py     uploaded files    routes.py   HTTP routes and the page
"""

from extruh_pi import create_app
from extruh_pi.config import HOST, PORT

app = create_app()

if __name__ == "__main__":
    app.run(host=HOST, port=PORT, threaded=True)
