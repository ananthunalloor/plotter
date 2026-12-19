"""Small helpers for the computer and the platform."""

import os
import platform
import shutil
import sys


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
