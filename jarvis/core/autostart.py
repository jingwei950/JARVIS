"""Start JARVIS when you log in: a LaunchAgent on macOS, a Run key on Windows, an autostart entry on Linux."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "main.py"
NAME = "com.jarvis.assistant"


def _mac() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{NAME}.plist"


def _linux() -> Path:
    return Path.home() / ".config" / "autostart" / "jarvis.desktop"


def enabled() -> bool:
    system = platform.system()
    if system == "Darwin":
        return _mac().exists()
    if system == "Windows":
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
                winreg.QueryValueEx(k, "JARVIS_AI")
            return True
        except OSError:
            return False
    return _linux().exists()


def set_enabled(on: bool) -> bool:
    """Turn auto-start on or off; returns the new state."""
    system, py = platform.system(), sys.executable
    if system == "Darwin":
        p = _mac()
        if on:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                '<plist version="1.0"><dict>\n'
                f"  <key>Label</key><string>{NAME}</string>\n"
                f"  <key>ProgramArguments</key><array><string>{py}</string><string>{SCRIPT}</string></array>\n"
                f"  <key>WorkingDirectory</key><string>{ROOT}</string>\n"
                "  <key>RunAtLoad</key><true/>\n"
                "</dict></plist>\n")
        else:
            p.unlink(missing_ok=True)
    elif system == "Windows":
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                            winreg.KEY_ALL_ACCESS) as k:
            if on:
                pythonw = Path(py).parent / "pythonw.exe"
                exe = pythonw if pythonw.exists() else Path(py)
                winreg.SetValueEx(k, "JARVIS_AI", 0, winreg.REG_SZ, f'"{exe}" "{SCRIPT}"')
            else:
                try:
                    winreg.DeleteValue(k, "JARVIS_AI")
                except OSError:
                    pass
    else:
        p = _linux()
        if on:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"[Desktop Entry]\nName=JARVIS\nExec={py} {SCRIPT}\nPath={ROOT}\nType=Application\n"
                         "Terminal=false\nX-GNOME-Autostart-enabled=true\n")
        else:
            p.unlink(missing_ok=True)
    return enabled()
