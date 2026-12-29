"""Which Python packages JARVIS needs, and which of them this computer is missing.

Most of JARVIS-LVIII's tools import their packages inside a ``try`` at the point of use, so a
package that was never installed doesn't crash anything: the tool just quietly does less (web
search falls back, "what's on my screen" can't capture, PDFs read as empty). That is how a fresh
install could look fine and still be missing half its tools. This module makes it loud:

* ``check()`` runs at startup, logs every missing package with the feature it breaks and the one
  command that fixes it, and returns a card the HUD shows.
* ``REQUIRED`` mirrors requirements.txt; tests/test_dependencies.py fails when code imports a
  package that is neither here nor in ``OPTIONAL``, or when the two lists drift from the file.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("jarvis.deps")

WIN, MAC, LINUX = "win32", "darwin", "linux"


@dataclass(frozen=True)
class Dep:
    module: str  # what the code imports
    package: str  # what pip installs (as written in requirements.txt)
    feature: str  # what stops working without it
    platforms: tuple[str, ...] = ()  # empty = every platform

    def applies(self, platform: str = sys.platform) -> bool:
        return not self.platforms or any(platform.startswith(p) for p in self.platforms)


# Everything requirements.txt installs. Keep the two in step (the test checks).
REQUIRED: tuple[Dep, ...] = (
    Dep("fastapi", "fastapi", "the HUD's server"),
    Dep("uvicorn", "uvicorn", "the HUD's server"),
    Dep("webview", "pywebview", "the HUD window (without it the HUD opens in your browser)"),
    Dep("google.genai", "google-genai", "Gemini Live, the voice"),
    Dep("sounddevice", "sounddevice", "microphone and speaker"),
    Dep("numpy", "numpy", "audio, camera and screen"),
    Dep("psutil", "psutil", "system monitor and the HUD's meters"),
    Dep("certifi", "certifi", "HTTPS on Pythons without certificates"),
    Dep("httpx", "httpx", "local models (Ollama, LM Studio) and hosted providers"),
    Dep("AVFoundation", "pyobjc-framework-AVFoundation", "asking macOS for the camera", (MAC,)),
    Dep("ApplicationServices", "pyobjc-framework-ApplicationServices",
        "reading the screen's buttons and text on macOS", (MAC,)),
    Dep("Quartz", "pyobjc-framework-Quartz", "typing and listing windows on macOS", (MAC,)),
    Dep("pynput", "pynput", "global Ctrl+Space push-to-talk", (WIN,)),
    Dep("ddgs", "ddgs", "web search and news"),
    Dep("requests", "requests", "YouTube, weather, task research"),
    Dep("bs4", "beautifulsoup4", "reading web pages in tasks"),
    Dep("trafilatura", "trafilatura", "reading a news article's full text"),
    Dep("playwright", "playwright", "browser control"),
    Dep("yt_dlp", "yt-dlp", "TikTok and YouTube videos in the HUD"),
    Dep("youtube_transcript_api", "youtube-transcript-api", "YouTube summaries"),
    Dep("pyautogui", "pyautogui", "keyboard and mouse control"),
    Dep("pyperclip", "pyperclip", "the clipboard"),
    Dep("pygetwindow", "pygetwindow", "window positions (game updater)"),
    Dep("PIL", "pillow", "screen and camera pictures, images in files"),
    Dep("cv2", "opencv-python", "the camera"),
    Dep("mss", "mss", "\"what's on my screen\" (screen capture)"),
    Dep("send2trash", "send2trash", "deleting files to the Recycle Bin / Trash"),
    Dep("pdfplumber", "pdfplumber", "reading PDFs"),
    Dep("PyPDF2", "PyPDF2", "reading PDFs (fallback)"),
    Dep("docx", "python-docx", "reading Word files"),
    Dep("pptx", "python-pptx", "reading PowerPoint files"),
    Dep("openpyxl", "openpyxl", "reading Excel files"),
    Dep("yaml", "pyyaml", "code checks on YAML files"),
    Dep("cryptography", "cryptography", "the phone dashboard"),
    Dep("multipart", "python-multipart", "the phone dashboard"),
    Dep("qrcode", "qrcode", "the phone pairing QR code"),
    Dep("py3langid", "py3langid", "answering in the language you typed in"),
    Dep("babel", "babel", "language names"),
    Dep("tzfpy", "tzfpy", "weather in the place's own time zone"),
    Dep("pynvml", "nvidia-ml-py", "the NVIDIA GPU meter"),
    Dep("telethon", "telethon", "the Telegram plugin"),
    Dep("googleapiclient", "google-api-python-client", "Gmail and Calendar plugins"),
    Dep("google_auth_oauthlib", "google-auth-oauthlib", "Gmail and Calendar plugins"),
    Dep("tinytuya", "tinytuya", "Tuya / Smart Life lights"),
    Dep("paho", "paho-mqtt", "MQTT printers"),
    Dep("sgp4", "sgp4", "Planet Watch satellites"),
    Dep("av", "av", "video summaries and the ElevenLabs voice"),
    Dep("comtypes", "comtypes", "volume, cameras and screen reading on Windows", (WIN,)),
    Dep("pycaw", "pycaw", "volume on Windows", (WIN,)),
    Dep("win10toast", "win10toast", "notifications on Windows", (WIN,)),
    Dep("win32com", "pywin32", "clipboard and shell on Windows", (WIN,)),
    Dep("wmi", "wmi", "hardware readouts on Windows", (WIN,)),
    Dep("pywinauto", "pywinauto", "reading windows' buttons and text on Windows", (WIN,)),
)

# Imported somewhere, deliberately not installed by default (large, or an alternative engine).
# Missing ones are mentioned once at startup, never as an error.
OPTIONAL: tuple[Dep, ...] = (
    Dep("openwakeword", "openwakeword", "the \"Hey Jarvis\" wake word"),
    Dep("faster_whisper", "faster-whisper", "pipeline mode: hearing on this computer"),
    Dep("piper", "piper-tts", "pipeline mode: a local neural voice"),
    Dep("faster_qwen3_tts", "faster-qwen3-tts", "pipeline mode: the Qwen3-TTS voice (NVIDIA GPU, CUDA PyTorch)"),
    Dep("pandas", "pandas", "spreadsheet and CSV analysis"),
    Dep("pydub", "pydub", "audio file tools"),
    Dep("rapidocr_onnxruntime", "rapidocr-onnxruntime", "reading text in screenshots on this computer"),
)

# Imported by code that never runs in this app, or provided by another package. Not checked.
IGNORED: dict[str, str] = {
    "PyQt6": "the old Qt window; the HUD replaced it",
    "PySide6": "the old Qt window; the HUD replaced it",
    "shiboken6": "the old Qt window; the HUD replaced it",
    "ui": "the old Qt window module (ui.py); the HUD replaced it",
    "AppKit": "comes with pyobjc-framework-Quartz (pyobjc-framework-Cocoa)",
    "win32clipboard": "part of pywin32",
    "huggingface_hub": "comes with faster-qwen3-tts and faster-whisper, which are what needs it",
    "paddleocr": "an alternative OCR engine; rapidocr is the one suggested",
    "pyatspi": "Linux accessibility, from the system package manager",
    "Xlib": "Linux only, from the system package manager",
    "jeepney": "Linux keyring, comes with secretstorage",
    "secretstorage": "Linux keyring; the key store falls back without it",
    "edge_tts": "core/tts.py, an old engine nothing loads any more",
    "kokoro": "core/tts.py, an old engine nothing loads any more",
    "miniaudio": "core/tts.py, an old engine nothing loads any more",
    "torch": "comes with faster-qwen3-tts (needs the CUDA build); also old core/stt.py and core/tts.py",
    "vosk": "core/stt.py, an old engine nothing loads any more",
    "pytest": "tests only (requirements-dev.txt)",
    "duckduckgo_search": "the old name of ddgs; web_search tries it, then ddgs",
}


def installed(module: str) -> bool:
    """Importable, without importing it."""
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def missing(platform: str = sys.platform, optional: bool = False) -> list[Dep]:
    deps = OPTIONAL if optional else REQUIRED
    return [d for d in deps if d.applies(platform) and not installed(d.module)]


def playwright_browser_missing() -> bool:
    """Playwright is installed but its Chromium was never downloaded (browser_control then fails)."""
    if not installed("playwright"):
        return False
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
    if custom == "0":
        return False  # browsers live inside the package; can't tell cheaply, assume fine
    if custom:
        roots = [Path(custom)]
    elif sys.platform.startswith("win"):
        roots = [Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "ms-playwright"]
    elif sys.platform == "darwin":
        roots = [Path.home() / "Library" / "Caches" / "ms-playwright"]
    else:
        roots = [Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "ms-playwright"]
    return not any(root.is_dir() and any(root.glob("chromium*")) for root in roots)


def fix_command(deps: list[Dep]) -> str:
    """The pip command, run with this very Python so it lands in the right environment."""
    exe = sys.executable or "python"
    if " " in exe:
        exe = f'"{exe}"'
    return f"{exe} -m pip install " + " ".join(f'"{d.package}"' if "[" in d.package else d.package for d in deps)


def check() -> list[dict[str, str]]:
    """Log what's missing; return HUD cards for it (empty when everything is there)."""
    gone = missing()
    cards: list[dict[str, str]] = []
    if gone:
        for d in gone:
            log.warning("missing package %s: %s won't work", d.package, d.feature)
        cmd = fix_command(gone)
        log.warning("install everything JARVIS needs with:  %s   (or: pip install -r requirements.txt)", cmd)
        lines = "\n".join(f"• {d.package}: {d.feature}" for d in gone)
        cards.append({"kind": "text", "label": f"MISSING PACKAGES · {len(gone)}",
                      "body": f"These tools won't work until it's installed:\n{lines}\n\nRun:\n{cmd}"[:900]})
    if playwright_browser_missing():
        cmd = f"{sys.executable or 'python'} -m playwright install chromium"
        log.warning("browser control needs Playwright's Chromium:  %s", cmd)
        cards.append({"kind": "text", "label": "BROWSER CONTROL",
                      "body": "Playwright's browser isn't downloaded yet, so browser control can't open "
                              f"pages. Run:\n{cmd}"})
    extra = missing(optional=True)
    if extra:
        log.info("optional, not installed: %s", ", ".join(f"{d.package} ({d.feature})" for d in extra))
    if not cards:
        log.info("all %d required packages are installed", len([d for d in REQUIRED if d.applies()]))
    return cards
