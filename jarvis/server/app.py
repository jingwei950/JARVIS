"""The local server: one WebSocket for the HUD, a few REST routes, and the built HUD files."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from jarvis.core.assistant import Assistant
from jarvis.core.config import HUD_DIST

log = logging.getLogger("jarvis.server")

# Events sent so often that a slow client may drop old ones instead of queueing them.
LOSSY = {"audio.level", "visemes", "system"}
QUEUE_MAX = 512

NO_HUD = """<!doctype html><meta charset=utf-8><title>JARVIS</title>
<body style="background:#05070b;color:#eaf4ff;font:14px/1.6 'IBM Plex Mono',monospace;padding:48px">
<p>JARVIS is running, but the HUD hasn't been built.</p>
<p>Run <code>cd hud &amp;&amp; npm install &amp;&amp; npm run build</code>, then reload.</p>"""


def create_app(assistant: Assistant, hud_dist: Path = HUD_DIST, start: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if start:
            await assistant.start()
        try:
            yield
        finally:
            if start:
                await assistant.stop()

    app = FastAPI(title="JARVIS", lifespan=lifespan, docs_url=None, redoc_url=None)
    bus = assistant.bus

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "state": assistant.state, "tools": len(assistant.registry.tools)}

    @app.get("/api/plugins")
    async def plugins() -> dict[str, Any]:
        return {"plugins": assistant.registry.summary(),
                "errors": [{"source": e.source, "message": e.message} for e in assistant.registry.errors]}

    @app.get("/api/tools")
    async def tools() -> list[dict[str, Any]]:
        return assistant.registry.declarations()

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(QUEUE_MAX)

        def push(event: dict[str, Any]) -> None:
            def put() -> None:
                if queue.full():
                    if event["type"] in LOSSY:
                        return
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                queue.put_nowait(event)

            loop.call_soon_threadsafe(put)

        unsubscribe = bus.subscribe(push)

        async def sender() -> None:
            await socket.send_text(json.dumps(bus.snapshot(), default=str))
            notice = getattr(assistant, "startup_notice", None)
            if notice:  # missing packages: say so on the HUD, not only in the terminal
                await socket.send_text(json.dumps({"type": "hud.report", "cards": notice, "append": True}))
            while True:
                event = await queue.get()
                await socket.send_text(json.dumps(event, default=str))

        send_task = asyncio.create_task(sender())
        try:
            while True:
                raw = await socket.receive_text()
                try:
                    message = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(message, dict) or "type" not in message:
                    continue
                try:
                    handled = await bus.dispatch(message)
                except Exception:  # one bad command must not drop the HUD's connection
                    log.exception("command %s failed", message.get("type"))
                    continue
                if not handled:
                    log.debug("no handler for %s", message.get("type"))
        except WebSocketDisconnect:
            pass
        finally:
            unsubscribe()
            send_task.cancel()

    @app.get("/api/camera.mjpg", include_in_schema=False)
    async def camera_stream() -> Any:
        """The camera card's live picture (MJPEG), while the card shows it."""
        try:
            from core import camera_feed  # the LVIII engine's (lviii/ is on sys.path)
        except ImportError:
            return JSONResponse({"detail": "No camera here"}, status_code=404)

        async def frames() -> AsyncIterator[bytes]:
            token = camera_feed.acquire()
            try:
                last = 0.0
                # Ends when the camera is turned off, not only when the page hangs up: the HUD's web
                # view can keep a stream open after the picture is gone, which kept the camera running.
                while camera_feed.watching(token):
                    jpeg, stamp = camera_feed.frame()
                    if jpeg is None and camera_feed.error():
                        break  # blocked or gone: the card says so
                    if jpeg and stamp != last:
                        last = stamp
                        yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                               + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                    await asyncio.sleep(1 / 30)
            finally:
                camera_feed.release(token)

        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/api/camera/status", include_in_schema=False)
    async def camera_status() -> dict[str, Any]:
        try:
            from core import camera_feed
        except ImportError:
            return {"error": "There is no camera here."}
        return {"error": camera_feed.error()}

    @app.get("/api/cameras", include_in_schema=False)
    async def camera_list() -> dict[str, Any]:
        """The cameras this computer has, by name, and which one is in use (the camera card's list)."""
        try:
            from core import cameras
        except ImportError:
            return {"cameras": []}
        return {"cameras": await asyncio.to_thread(cameras.describe)}

    @app.get("/media/{token}/{name}", include_in_schema=False)
    async def media_file(token: str, name: str) -> Any:
        from jarvis.core import media

        found = media.lookup(token)
        if not found:
            return JSONResponse({"detail": "Not found"}, status_code=404)
        return FileResponse(found)

    index = hud_dist / "index.html"
    if (hud_dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=hud_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def hud(path: str) -> Any:
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        candidate = (hud_dist / path).resolve()
        if path and candidate.is_file() and hud_dist.resolve() in candidate.parents:
            return FileResponse(candidate)
        if index.exists():
            return FileResponse(index)
        return HTMLResponse(NO_HUD)

    return app
