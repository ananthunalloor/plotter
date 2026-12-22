"""Small helpers with no dependency on the app state."""

import math
import os
import platform
import shutil
import subprocess
import sys
import threading
from datetime import datetime, timedelta


def format_duration(sec: float) -> str:
    s = int(round(sec))
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else f"{m}m {s:02d}s"


def format_finish(seconds_left: float, now: datetime | None = None) -> str:
    """The clock time when a job ends, from the time left. For example "15:42".

    A job that ends tomorrow gets "tomorrow 02:10". A later one gets the weekday.
    """
    now = now or datetime.now()
    end = now + timedelta(seconds=max(0.0, seconds_left))
    days = (end.date() - now.date()).days
    clock = end.strftime("%H:%M")
    if days <= 0:
        return clock
    if days == 1:
        return f"tomorrow {clock}"
    return f"{end.strftime('%a')} {clock}"


def wrap_angle(degrees: float) -> float:
    """Put an angle in the range -180 (not included) to 180."""
    if not math.isfinite(degrees):
        return 0.0
    return -((180.0 - degrees) % 360.0 - 180.0) + 0.0  # "+ 0.0" removes -0.0


def run_in_background(target, *args):
    threading.Thread(target=target, args=args, daemon=True).start()


def is_wsl() -> bool:
    return "microsoft" in platform.release().lower() or os.path.exists(
        "/proc/sys/fs/binfmt_misc/WSLInterop"
    )


def has_linux_pfd_backend() -> bool:
    if sys.platform != "linux":
        return True
    return any(
        shutil.which(cmd) for cmd in ("zenity", "kdialog", "matedialog", "qarma")
    )


def win_to_wsl_path(win_path: str) -> str:
    try:
        out = subprocess.check_output(
            ["wslpath", "-u", win_path], text=True, stderr=subprocess.DEVNULL
        ).strip()
        return out or win_path
    except Exception:
        return win_path
