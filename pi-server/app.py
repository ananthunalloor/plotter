#!/usr/bin/env python3
"""
ExtruH A3 Pen Plotter - Flask + grblHAL server.

It runs on the Raspberry Pi (the machine) and on any other computer (Linux, macOS,
Windows). It finds the driver board on USB (Pico or Arduino Nano) by itself.

Start it with:        uv run app.py        (or: python app.py)
See the serial ports: uv run app.py --list-ports
Use one port:         uv run app.py --serial-port COM3
Other web port:       uv run app.py --web-port 5001
Release the motors    uv run app.py --idle-release 600   (after 10 min idle. Default: never)
For work on a laptop: uv run app.py --dev   (the Flask test server, with error pages)

The server uses waitress. Run it as ONE process: the state is in memory.
The code is in the extruh_pi package:
  config.py   settings          gcode.py    read G-code, find bounds
  grbl.py     serial link       macros.py   pen and bounds commands
  ports.py    find the board    jobs.py     uploaded files
  routes.py   HTTP routes and the page
"""

import argparse
import errno
import os
import socket
import sys

EPILOG = """\
Each option has an environment variable too:
  --serial-port EXTRUH_PORT      --web-port EXTRUH_WEB_PORT
  --host        EXTRUH_HOST      --pen-lift EXTRUH_PEN_LIFT
  --idle-release EXTRUH_IDLE_RELEASE
"""


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="ExtruH A3 pen plotter server.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--serial-port",
        metavar="PORT",
        help="serial port of the board, for example /dev/ttyUSB0, /dev/cu.usbmodem1101 "
        "or COM3 (default: the server finds the board)",
    )
    parser.add_argument(
        "--list-ports", action="store_true", help="show the serial ports and stop"
    )
    parser.add_argument(
        "--web-port",
        type=int,
        metavar="N",
        help="port of the web page (default: 5000)",
    )
    parser.add_argument(
        "--host",
        metavar="ADDRESS",
        help="who can open the page: 0.0.0.0 = every device in the network (default), "
        "127.0.0.1 = only this device",
    )
    parser.add_argument(
        "--pen-lift",
        choices=("servo", "stepper"),
        help="pen lift: servo (default) or stepper (Z axis, also a 28BYJ-48 on a Nano)",
    )
    parser.add_argument(
        "--idle-release",
        type=int,
        metavar="SECONDS",
        help="release the motors after this many seconds without a command or a move, "
        "so you can move the carriage by hand (default: 0 = never). "
        "The machine must home again then",
    )
    parser.add_argument(
        "--dev",
        action="store_true",
        help="use the Flask test server (error pages, for work on the code)",
    )
    args = parser.parse_args(argv)
    if args.web_port is not None and not 1 <= args.web_port <= 65535:
        parser.error("--web-port must be a number from 1 to 65535.")
    # The same limits as extruh_pi/config.py
    if args.idle_release is not None and not (
        args.idle_release == 0 or 30 <= args.idle_release <= 86400
    ):
        parser.error("--idle-release must be 0 (never) or from 30 to 86400 seconds.")
    return args


def apply_settings(args):
    """Put the options in the environment. config.py reads them when it loads."""
    if args.serial_port:
        os.environ["EXTRUH_PORT"] = args.serial_port
    if args.web_port is not None:
        os.environ["EXTRUH_WEB_PORT"] = str(args.web_port)
    if args.host:
        os.environ["EXTRUH_HOST"] = args.host
    if args.pen_lift:
        os.environ["EXTRUH_PEN_LIFT"] = args.pen_lift
    if args.idle_release is not None:
        os.environ["EXTRUH_IDLE_RELEASE"] = str(args.idle_release)


def lan_address():
    """The address of this device in the local network, or None."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))  # No data goes out. It only picks a route.
            return sock.getsockname()[0]
    except OSError:
        return None


def show_ports():
    """Print the serial ports and which one the server would use."""
    import serial.tools.list_ports

    from extruh_pi.config import PORT_OVERRIDE, UART_FALLBACK
    from extruh_pi.ports import choose_port, describe, no_board_hint, usb_ports

    ports = sorted(serial.tools.list_ports.comports(), key=lambda p: p.device)
    choice = choose_port(ports, UART_FALLBACK)
    chosen = PORT_OVERRIDE or choice.device
    print("Serial ports on this device:")
    if not ports:
        print("  (none)")
    for p in ports:
        mark = "   <-- the server uses this port" if p.device == chosen else ""
        print(f"  {describe(p)}{mark}")
    if chosen and chosen not in {p.device for p in ports}:
        print(f"  {chosen}   <-- the server uses this port")
    if PORT_OVERRIDE:
        print(f"\nYou chose the port {PORT_OVERRIDE}.")
    elif not usb_ports(ports) and choice.device is None:
        print("\nNo driver board found. Connect the board with a USB cable.")
        hint = no_board_hint()
        if hint:
            print(hint)
    elif len(usb_ports(ports)) > 1:
        print("\nTo use another port, start the server with --serial-port PORT.")
    return 0


def web_port_error(error, host, port):
    """A short text for an error when the web server starts."""
    text = str(error).lower()
    if error.errno in (errno.EADDRINUSE, 10048) or "in use" in text:
        hint = f"Another program uses port {port}."
        if sys.platform == "darwin":
            hint += " On a Mac, AirPlay Receiver uses port 5000."
        return f"{hint} Use another port, for example: --web-port {port + 1}"
    if error.errno in (errno.EACCES, 10013) or "permission" in text:
        return (
            f"No permission to use port {port}. Use a port above 1023, "
            f"for example: --web-port 5000"
        )
    return f"The web server could not start on {host}:{port}: {error}"


def print_addresses(host, port):
    print("ExtruH Pi server is running.", flush=True)
    print(f"  This device:  http://localhost:{port}", flush=True)
    if host in ("0.0.0.0", "::"):
        lan = lan_address()
        if lan:
            print(f"  Network:      http://{lan}:{port}", flush=True)
    elif host not in ("127.0.0.1", "localhost", "::1"):
        print(f"  Network:      http://{host}:{port}", flush=True)
    print("  Stop with Ctrl+C.", flush=True)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    apply_settings(args)
    if args.list_ports:
        return show_ports()

    # The package is loaded after the options are set: config.py reads them.
    from extruh_pi import create_app
    from extruh_pi.config import HOST, PORT, THREADS
    from extruh_pi.grbl import GrblController

    grbl = GrblController(echo=True)
    grbl.start()
    app = create_app(grbl)
    try:
        if args.dev:
            print_addresses(HOST, PORT)
            app.run(host=HOST, port=PORT, threaded=True)
        else:
            from waitress import create_server

            server = create_server(app, host=HOST, port=PORT, threads=THREADS)
            print_addresses(HOST, PORT)
            server.run()
    except OSError as error:
        print(f"[ERROR] {web_port_error(error, HOST, PORT)}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    print("\nStopped.", flush=True)  # waitress and Flask return after Ctrl+C
    return 0


if __name__ == "__main__":
    sys.exit(main())
