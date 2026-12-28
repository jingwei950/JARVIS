"""Pictures in local mode, and opening any card on screen by voice.

The model is scripted, so these tests show what reaches it and what its call does, not what a real model picks."""

from __future__ import annotations

import base64
import json
import os
from types import SimpleNamespace
from typing import Any

import pytest
from test_local_engines import card, fake, providers, unused_port  # noqa: F401  - fixtures
from test_self_control import call, pc  # noqa: F401  - fixture
from test_tool_budget import talk  # noqa: F401  - fixture

from jarvis.engine import cards

JPEG = b"\xff\xd8\xff" + os.urandom(88_590)         # the size in the user's log; base64 makes 118,000 characters
TITLES = ["Meta opens a new store", "Quest 4 rumours", "Lighter VR glasses shown in Tokyo", "Apple's next step",
          "Headset prices fall"]
WEB = [{"id": f"web-{i}", "kind": "news", "n": i, "label": f"WEB // 0{i} · SITE{i}.COM", "title": t,
        "body": "Words.", "url": f"https://site{i}.com/story", "source": f"Site{i}.com"}
       for i, t in enumerate(TITLES, 1)]


def picture_in(message: dict[str, Any]) -> bool:
    return isinstance(message["content"], list) and any(p["type"] == "image_url" for p in message["content"])


@pytest.fixture
def seeing(pc, monkeypatch):  # noqa: F811
    """JARVIS with a model that sees, and an 88 KB picture from the screen and the camera."""
    import jarvis_live

    for name in ("_capture_screen", "_capture_camera"):
        monkeypatch.setattr(jarvis_live, name, lambda: (JPEG, "image/jpeg"))
    monkeypatch.setattr(pc.ui, "start_camera_stream", lambda *a: None)
    p = pc.make()
    p.j.__dict__.update(_vision_last_time=0.0, _vision_cam_active=False)
    p.j.__dict__.pop("_flush_pending_vision")       # the real one
    p.see = lambda: p.j._engine.caps.update(vision=True)
    return p


@pytest.mark.parametrize("angle", ["screen", "camera"])
def test_a_picture_reaches_the_model_with_the_whole_turn(seeing, angle) -> None:
    p = seeing

    async def story() -> None:
        p.see()
        await p.say("what do you see", [call("screen_process", angle=angle, text="What do you see?")], "A fan.")
        await p.say("and what colour is it", "White.")

    p.run(story)
    assert len(p.prompts) == 3                      # the picture is answered once, not twice
    _, looked, after = p.prompts
    assert [m["role"] for m in looked] == ["system", "user", "assistant", "tool", "user"]
    assert looked[1]["content"].startswith("what do you see") and picture_in(looked[-1])
    assert after[-1]["content"].startswith("and what colour is it") and picture_in(after[4])


def test_only_the_newest_picture_is_sent(seeing) -> None:
    p = seeing

    async def story() -> None:
        p.see()
        for words in ("look", "look again"):
            p.j._vision_last_time, p.j._vision_busy = 0.0, False
            await p.say(words, [call("screen_process", angle="screen", text=words)], "Seen.")

    p.run(story)
    last = p.prompts[-1]
    assert [picture_in(m) for m in last if m["role"] == "user"] == [False, False, False, True]
    assert "no longer attached" in last[4]["content"] and "SCREEN CAPTURE" in last[4]["content"]


def engine(llm: Any = None, **kw: Any) -> Any:
    from providers.engine_pipeline import PipelineEngine

    return PipelineEngine(llm or SimpleNamespace(caps={"vision": True, "tools": True}),
                          config={"system_instruction": "You are JARVIS."}, **kw)


def picture() -> dict[str, Any]:
    data = base64.b64encode(JPEG).decode()
    return {"role": "user", "content": [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}},
                                        {"type": "text", "text": "What is this?"}]}


def test_the_conversation_is_never_empty_whatever_the_newest_message_weighs() -> None:
    for newest in (picture(), {"role": "user", "content": "x" * 200_000}):
        e = engine()
        e._history = [{"role": "user", "content": "old " * 4000}, {"role": "assistant", "content": "a " * 6000}, newest]
        assert e._trimmed() and e._trimmed()[-1] == newest and e._trimmed()[0]["role"] == "user"
        e._history += [{"role": "assistant", "content": "A cat."}, {"role": "user", "content": "And its name?"}]
        assert e._messages()[-1]["content"] == "And its name?"


def test_a_picture_does_not_push_the_conversation_out() -> None:
    e = engine()
    e._history = [{"role": "user", "content": "My cat is Miso."}, {"role": "assistant", "content": "Noted."}, picture()]
    assert e._trimmed() == e._history and len(json.dumps(e._history[-1])) > 100_000


def test_a_refused_picture_is_said_and_does_not_fail_the_next_question(seeing, monkeypatch) -> None:
    p = seeing

    async def story() -> None:
        p.see()
        real = p.j._engine._llm.chat

        async def chat(messages: Any, tools: Any = None, **kw: Any) -> Any:
            if any(picture_in(m) for m in messages if m["content"]):
                raise RuntimeError("400 this model has no projector")
            async for ev in real(messages, tools, **kw):
                yield ev

        monkeypatch.setattr(p.j._engine._llm, "chat", chat, raising=False)
        await p.say("look", [call("screen_process", angle="screen", text="look")])
        await p.say("never mind, hello", "Hello, sir.")

    p.run(story)
    said = [m["content"] for m in p.prompts[-1] if m["role"] == "user"]
    assert "could not read it" in said[1] and said[-1].startswith("never mind")
    assert "could not read the picture" in " ".join(p.j._session_log) or "could not read the picture" in str(p.heard())


# --- opening cards ------------------------------------------------------------------------------------

def test_open_the_one_with_the_vr_glasses(pc, monkeypatch) -> None:  # noqa: F811
    from jarvis.engine import lviii as L

    opened: list[str] = []
    monkeypatch.setattr(L, "open_in_browser", opened.append)
    p = pc.make()

    async def story() -> None:
        pc.bus.emit("hud.report", {"cards": WEB, "append": False})
        await p.say("open the one with the VR glasses", [call("news_widget", action="open", which="3")], "Open, sir.")

    p.run(story)
    asked = p.prompts[0][-1]["content"]
    for i, title in enumerate(TITLES, 1):
        assert f'article {i} "{title}" (Site{i}.com), no picture' in asked
    assert opened == ["https://site3.com/story"] and "status=done" in p.results()[0]


@pytest.mark.parametrize("which, card_id", [
    ("3", "web-3"), ("the third one", "web-3"), ("Quest 4 rumours", "web-2"), ("the one about prices", "web-5"),
    ("the one with the VR glasses", "web-3"), ("the one with visuals on the VR glasses", "img-1"),
    ("picture 2", "img-2"), ("the second picture", "img-2"), ("the tiktok", "tiktok")])
def test_every_card_with_a_link_can_be_named(pc, which, card_id) -> None:  # noqa: F811
    images = [{"image": "/m/1", "title": "VR glasses worn on a train", "url": "https://pics.com/1", "source": "Pics"},
              {"image": "/m/2", "title": "A headset on a desk", "url": "https://pics.com/2"}]
    made = cards.search_cards("vr", "", [], images, {"id": "9", "author": "ann", "url": "https://www.tiktok.com/9"})
    made = [c for c in made if c["kind"] != "text"]
    pc.bus.emit("hud.report", {"cards": made + WEB, "append": False})
    got = pc.ui.find_card(which)[0]
    assert got and got["id"] == card_id and got["url"].startswith("https://")


def test_a_lone_picture_opens_its_page(pc) -> None:  # noqa: F811
    pc.bus.emit("hud.report", {"cards": [{"id": "img-1", "kind": "image", "body": "VR glasses", "src": "/m/1",
                                          "url": "https://pics.com/1"}], "append": False})
    assert pc.ui.find_card("it")[0]["id"] == "img-1"
