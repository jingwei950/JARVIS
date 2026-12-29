"""Start JARVIS: the assistant, the local server and the HUD window.

    python main.py              # everything, HUD in its own window
    python main.py --no-window  # no window; open http://127.0.0.1:7400 yourself
    python main.py --no-app     # macOS: run in this process, not as JARVIS.app (the camera
                                #        then needs this terminal to have camera access)
"""

from __future__ import annotations

import argparse
import atexit
import contextlib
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

# macOS: run as JARVIS.app, so the camera and microphone can be allowed for JARVIS itself
# (see jarvis/core/macapp.py). Before the imports below, which this process won't need.
if (__name__ == "__main__" and sys.platform == "darwin" and not os.environ.get("JARVIS_IN_APP")
        and not {"--no-app", "-h", "--help"} & set(sys.argv[1:])):
    from jarvis.core import macapp

    _code = macapp.run_as_app(sys.argv[1:])
    if _code is not None:
        sys.exit(_code)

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


# Closing JARVIS: the session's summary, the voice, the tools and the model servers it started each have
# their own limit, and all together stay under this.
QUIT_S = 60.0
# Then Python waits for worker threads still inside a request. No longer than this.
LAST_THREADS_S = 5.0


def leave_soon(code: int = 0) -> int:
    """End the process by itself, and within LAST_THREADS_S whatever a worker thread is still waiting for."""
    def end() -> None:
        with contextlib.suppress(Exception):
            atexit._run_exitfuncs()
        with contextlib.suppress(Exception):
            sys.stdout.flush()
            sys.stderr.flush()
        os._exit(code)

    timer = threading.Timer(LAST_THREADS_S, end)
    timer.daemon = True
    timer.start()
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description="Start JARVIS.")
    parser.add_argument("--no-window", action="store_true", help="don't open the HUD window")
    parser.add_argument("--browser", action="store_true", help="open the HUD in the default browser")
    parser.add_argument("--port", type=int, help="server port (default from settings, 7400)")
    parser.add_argument("--debug", action="store_true", help="verbose logs")
    parser.add_argument("--no-app", action="store_true", help="macOS: don't run as JARVIS.app")
    args = parser.parse_args()
    if os.environ.get("JARVIS_IN_APP"):
        from jarvis.core import macapp

        macapp.note_pid()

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
        # asyncio waits minutes for a stuck worker thread before run() returns.
        threading.Thread(target=lambda: assistant.stopped.wait() and leave_soon(), daemon=True).start()
        server.run()
        return leave_soon()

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

    # Python closes every thread pool as soon as this function returns, so it must not return while the
    # server's thread still needs one to stop Magnitude and Hermes.
    server.should_exit = True
    end = time.monotonic() + QUIT_S
    while thread.is_alive() and not assistant.stopped.wait(0.2) and time.monotonic() < end:
        pass
    if thread.is_alive() and not assistant.stopped.is_set():
        print("Closing took too long; stopping the model servers and leaving.", file=sys.stderr)
        assistant.engines.shutdown()
    return leave_soon()


if __name__ == "__main__":
    sys.exit(main())
