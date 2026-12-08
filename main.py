"""Start JARVIS: the assistant, the local server and the HUD window.

    python main.py              # everything, HUD in its own window
    python main.py --no-window  # no window; open http://127.0.0.1:7400 yourself
"""

from __future__ import annotations

import argparse
import logging
import os
import ssl
import sys
import threading
import time
import urllib.request
import webbrowser


def _use_certifi_if_needed() -> None:
    """python.org's macOS Python has no CA certificates until "Install Certificates.command" is run,
    so every HTTPS fetch (news feeds, articles, pictures) fails verification. Use certifi's bundle then."""
    if os.environ.get("SSL_CERT_FILE"):
        return
    paths = ssl.get_default_verify_paths()
    if paths.cafile and os.path.exists(paths.cafile):
        return
    try:
        import certifi
    except ImportError:
        return
    os.environ["SSL_CERT_FILE"] = certifi.where()


_use_certifi_if_needed()

import uvicorn  # noqa: E402

from jarvis.core.assistant import Assistant  # noqa: E402
from jarvis.core.config import Settings  # noqa: E402
from jarvis.server.app import create_app  # noqa: E402


def wait_until_up(url: str, timeout: float = 15.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=1):
                return True
        except OSError:
            time.sleep(0.15)
    return False


SAFARI_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/18.5 Safari/605.1.15")


def open_window(url: str, title: str) -> bool:
    """Open the HUD in a native window. Returns False if pywebview isn't available."""
    try:
        import webview  # type: ignore[import-not-found]
    except ImportError:
        return False
    from jarvis.core import window as hud_window

    win = webview.create_window(title, url, width=1440, height=900, background_color="#05070B",
                                min_size=(960, 600))
    hud_window.attach(win)
    # WKWebView's default user agent has no "Safari/…" token, so TikTok's player treats the HUD as an
    # in-app browser and shows "Watch this video on TikTok" instead of the video. Present as Safari.
    try:
        webview.start(user_agent=SAFARI_UA)  # blocks until the window closes
    except TypeError:  # very old pywebview
        webview.start()
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Start JARVIS.")
    parser.add_argument("--no-window", action="store_true", help="don't open the HUD window")
    parser.add_argument("--browser", action="store_true", help="open the HUD in the default browser")
    parser.add_argument("--port", type=int, help="server port (default from settings, 7400)")
    parser.add_argument("--debug", action="store_true", help="verbose logs")
    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings()
    host = settings.get("host", "127.0.0.1")
    port = args.port or int(settings.get("port", 7400))
    url = f"http://{host}:{port}"

    assistant = Assistant(settings)
    app = create_app(assistant)
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))

    if args.no_window:
        print(f"JARVIS is running at {url}")
        server.run()
        return 0

    thread = threading.Thread(target=server.run, name="jarvis-server", daemon=True)
    thread.start()
    if not wait_until_up(url):
        print("The server didn't start; see the log above.", file=sys.stderr)
        return 1

    name = settings.get("assistant_name", "JARVIS")
    if args.browser or not open_window(url, name):
        if not args.browser:
            print("pywebview isn't installed, so the HUD opens in your browser instead.")
        webbrowser.open(url)
        try:
            while thread.is_alive():
                thread.join(0.5)
        except KeyboardInterrupt:
            pass

    server.should_exit = True
    thread.join(5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
