"""Find the serial port of the driver board. Works on Linux, macOS and Windows.

The functions only use the data that the caller gives them. A test can use a made-up
list of ports. The server gives the list from serial.tools.list_ports.comports().
"""

import errno
import os
import re
import sys
from typing import NamedTuple

from .config import BOARD_VIDS


class PortChoice(NamedTuple):
    device: str | None  # The port to open. None: no board found.
    others: tuple  # Other ports of the same kind of board (the server uses the first)


def _natural_key(text: str) -> list:
    """Sort key for names with numbers: COM3 comes before COM10."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text)]


def _rank(vid: int) -> int:
    """0 = best board. A USB ID that is not in the list comes last."""
    for index, (known, _name) in enumerate(BOARD_VIDS):
        if vid == known:
            return index
    return len(BOARD_VIDS)


def usb_ports(ports) -> list:
    """The USB serial ports, the best board first.

    A port without a USB ID is not a board (Bluetooth, a built-in port): it is left out.
    A Mac gives each board two names, /dev/cu.NAME and /dev/tty.NAME. Only cu.NAME is
    used: tty.NAME waits for a modem signal that a board does not send.
    """
    ports = list(ports)
    names = {p.device for p in ports}
    found = []
    for p in ports:
        if p.vid is None:
            continue
        if p.device.startswith("/dev/tty.") and "/dev/cu." + p.device[9:] in names:
            continue
        found.append(p)
    return sorted(found, key=lambda p: (_rank(p.vid), _natural_key(p.device)))


def choose_port(
    ports, uart_fallback: str | None = None, uart_exists=os.path.exists
) -> PortChoice:
    """Choose the port of the driver board.

    1. A Raspberry Pi Pico. 2. Another known board (Arduino Nano, CH340, FTDI...).
    3. Any other USB serial port. 4. The UART of the Pi (/dev/serial0), if it exists.
    """
    candidates = usb_ports(ports)
    if candidates:
        best = candidates[0]
        same = [p.device for p in candidates if _rank(p.vid) == _rank(best.vid)]
        return PortChoice(best.device, tuple(same[1:]))
    if uart_fallback and uart_exists(uart_fallback):
        return PortChoice(uart_fallback, ())
    return PortChoice(None, ())


def board_name(vid: int | None) -> str:
    for known, name in BOARD_VIDS:
        if vid == known:
            return name
    return ""


def describe(p) -> str:
    """One line for a port: name, USB ID and the text of the system."""
    if p.vid is None:
        return f"{p.device}  (not USB)  {p.description}".rstrip()
    name = board_name(p.vid)
    usb = f"USB {p.vid:04X}:{(p.pid or 0):04X}"
    text = name or p.description or ""
    return f"{p.device}  {usb}  {text}".rstrip()


def no_board_hint(platform: str | None = None) -> str:
    """What to check when the system shows no serial port."""
    platform = platform or sys.platform
    if platform.startswith("linux"):
        return "Run 'dmesg | tail' to see if the system saw the board."
    if platform == "win32":
        return "Look in the Device Manager under 'Ports (COM & LPT)'. A CH340 board needs a driver."
    if platform == "darwin":
        return "A CH340 board needs a driver on an older macOS."
    return ""


def explain_serial_error(
    error: Exception, port: str, platform: str | None = None
) -> str:
    """A short hint for an error that happens when the port opens. Empty: no hint."""
    platform = platform or sys.platform
    text = str(error).lower()
    code = getattr(error, "errno", None)
    if (
        isinstance(error, PermissionError)
        or code in (errno.EACCES, errno.EPERM)
        or "permission denied" in text
        or "access is denied" in text
        or "permissionerror" in text
    ):
        if platform.startswith("linux"):
            return (
                f"No permission for {port}. Run: sudo usermod -aG dialout $USER "
                "Then log out and log in again."
            )
        if platform == "win32":
            return (
                f"Another program has {port} open (a serial monitor, the Arduino IDE, "
                "the motion tester). Close it."
            )
        return f"No permission for {port}, or another program has it open."
    if (
        code == errno.EBUSY
        or "busy" in text
        or "in use" in text
        or "exclusively" in text
    ):
        return (
            f"{port} is in use by another program (a serial monitor, the motion "
            "tester, a second server). Close it."
        )
    if (
        isinstance(error, FileNotFoundError)
        or code == errno.ENOENT
        or "no such file" in text
        or "cannot find" in text
        or "filenotfounderror" in text
    ):
        return (
            f"{port} does not exist. Unplug the board and plug it in again, "
            "or check the port name."
        )
    return ""
