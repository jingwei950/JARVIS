"""OS helpers the old actions import as ``from config import ...``."""

import platform


def get_os() -> str:
    """'windows', 'mac' or 'linux'."""
    s = platform.system()
    return {"Windows": "windows", "Darwin": "mac"}.get(s, "linux")


def is_windows() -> bool:
    return get_os() == "windows"


def is_mac() -> bool:
    return get_os() == "mac"


def is_linux() -> bool:
    return get_os() == "linux"
