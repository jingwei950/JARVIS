from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jarvis.core.assistant import Assistant
from jarvis.core.config import Settings
from jarvis.server.app import create_app


@pytest.fixture()
def assistant(tmp_path: Path) -> Assistant:
    return Assistant(Settings(tmp_path / "settings.json"))


def test_health_and_tools(assistant: Assistant, tmp_path: Path) -> None:
    app = create_app(assistant, hud_dist=tmp_path / "dist", start=False)
    with TestClient(app) as client:
        assert client.get("/api/health").json()["ok"] is True
        names = [t["name"] for t in client.get("/api/tools").json()]
        assert "system_status" in names
        assert "hasn't been built" in client.get("/").text


def test_ws_snapshot_and_commands(assistant: Assistant, tmp_path: Path) -> None:
    app = create_app(assistant, hud_dist=tmp_path / "dist", start=False)
    assistant.set_state("standby")
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        assert snap["sticky"]["state"]["state"] == "standby"
        ws.send_json({"type": "mic.mute"})
        seen = [ws.receive_json() for _ in range(2)]
        assert {"type": "mic", "muted": True}.items() <= seen[0].items()
        assert seen[1]["state"] == "muted"
        ws.send_json({"type": "settings.update", "patch": {"hud": {"look": "galaxy"}, "engine": "evil"}})
        ev = ws.receive_json()
        assert ev["settings"]["hud"]["look"] == "galaxy"
        assert ev["settings"]["engine"] == "auto"  # "evil" was refused


def test_settings_file_is_atomic_and_recovers(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{not json")
    s = Settings(path)
    assert s.get("port") == 7400
    assert list(tmp_path.glob("settings.broken-*.json"))
    s.update({"user_name": "Sir"})
    assert Settings(path).get("user_name") == "Sir"
    assert "plugin_config" not in s.public()


async def test_confirm_round_trip(assistant: Assistant) -> None:
    import asyncio

    events: list[dict] = []
    assistant.bus.subscribe(events.append)
    task = asyncio.create_task(assistant.confirm("Restart the computer?", timeout=2))
    await asyncio.sleep(0.01)
    req = next(e for e in events if e["type"] == "confirm.request")
    await assistant.bus.dispatch({"type": "confirm.answer", "id": req["id"], "yes": True})
    assert await task is True


async def test_demo_engine_runs_a_turn(assistant: Assistant, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from jarvis.engine import demo

    monkeypatch.setattr(demo, "DUR", {k: 0.01 for k in demo.DUR})
    events: list[dict] = []
    assistant.bus.subscribe(events.append)
    engine = demo.DemoEngine(assistant)
    assistant.engine = engine
    monkeypatch.setattr(asyncio, "sleep", _fast_sleep(asyncio.sleep))
    await asyncio.wait_for(engine._turn(), 5)
    states = [e["state"] for e in events if e["type"] == "state"]
    assert states[:4] == ["listening", "thinking", "speaking", "working"]
    assert any(e["type"] == "hud.report" and len(e["cards"]) == 8 for e in events)
    assert any(e["type"] == "tool.end" and e["name"] == "system_status" and e["status"] == "done" for e in events)


def _fast_sleep(real):
    async def sleep(_s: float, *a, **k):
        await real(0)

    return sleep


def test_ws_shows_missing_packages_on_connect(assistant: Assistant, tmp_path: Path) -> None:
    app = create_app(assistant, hud_dist=tmp_path / "dist", start=False)
    assistant.startup_notice = [{"kind": "text", "label": "MISSING PACKAGES · 1", "body": "• mss"}]
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "snapshot"
        report = ws.receive_json()
        assert report["type"] == "hud.report" and report["cards"][0]["label"] == "MISSING PACKAGES · 1"
