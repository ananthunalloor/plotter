#!/usr/bin/env python3
"""
ExtruH A3 Pen Plotter - Flask + grblHAL server for the Pi Zero W.

Start it with:        uv run app.py        (or: python app.py)
For work on a laptop: uv run app.py --dev   (the Flask test server, with error pages)

The server uses waitress. Run it as ONE process: the state is in memory.
The code is in the extruh_pi package:
  config.py   settings          gcode.py    read G-code, find bounds
  grbl.py     serial link       macros.py   pen and bounds commands
  jobs.py     uploaded files    routes.py   HTTP routes and the page
"""

import sys

from extruh_pi import create_app
from extruh_pi.config import HOST, PORT, THREADS

app = create_app()

if __name__ == "__main__":
    if "--dev" in sys.argv[1:]:
        app.run(host=HOST, port=PORT, threaded=True)
    else:
        from waitress import serve

        print(f"ExtruH Pi server: http://{HOST}:{PORT}  (Ctrl+C to stop)", flush=True)
        serve(app, host=HOST, port=PORT, threads=THREADS)
