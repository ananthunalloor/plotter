"""Small helpers for the computer and the platform."""

import os
import platform
import shutil
import sys
from datetime import datetime, timedelta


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
