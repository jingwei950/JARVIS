"""JARVIS's control of itself with a local model: sleep, wake, and closing whatever is on the screen.

The microphone's words, the model, the voice and Chu Lai are made up. Everything between them is the real
thing: the pipeline engine, the tool list, the receive loop, the tools and the HUD's bridge."""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from test_local_engines import card, fake, providers, unused_port  # noqa: F401  - fixtures
from test_tool_budget import GEMMA, QWEN, talk  # noqa: F401  - fixture

from jarvis.core.assistant import Assistant
from jarvis.core.config import Settings
from jarvis.engine import lviii as L

NEWS = [{"id": f"news-{i}", "kind": "news", "label": f"NEWS // 0{i}", "title": t, "url": f"https://example.com/{i}"}
        for i, t in enumerate(("Storm hits coast", "Nvidia climbs", "Election results"), 1)]
FAN = {"id": "home-r-fan", "kind": "home", "device": "fan", "label": "CEILING FAN // MY ROOM", "name": "Ceiling fan"}
WEATHER = {"id": "weather", "kind": "weather", "label": "WEATHER // SINGAPORE", "title": "31°"}


def call(name: str, **args: Any) -> tuple[str, dict[str, Any]]:
    return name, args


class Wake:
    """openwakeword's detector, without a model."""

    def __init__(self, on_detect: Any, **_: Any) -> None:
        self.on_detect, self.ready, self.fed = on_detect, False, 0

    def start(self) -> bool:
        self.ready = True
        return True

    def reset(self) -> None:
        pass

    def feed(self, frame: Any) -> None:
        self.fed += 1


@pytest.fixture
def pc(talk, tmp_path, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    """JARVIS on the local pipeline. `say(words, *rounds)`: the model answers each round with calls or text."""
    import jarvis_live
    from core import reply_sound
    from core.echo import EchoGuard
    from core.viseme import VisemeStream
    from providers.engine_pipeline import PipelineEngine

    installed = {"wake": True}
    monkeypatch.setattr(jarvis_live, "wake_is_ready", lambda: installed["wake"])
    monkeypatch.setattr(jarvis_live, "WakeWordDetector", Wake)
    monkeypatch.setattr(jarvis_live, "get_wake_word_enabled", lambda: False)
    monkeypatch.setattr(L.HudUI, "_camera_label", staticmethod(lambda: "test camera"))
    a = Assistant(Settings(tmp_path / "settings.json"))
    ui = L.HudUI(a)
    events: list[dict[str, Any]] = []
    a.bus.subscribe(events.append)

    def make(fact: dict[str, int] = QWEN, **chosen: str) -> SimpleNamespace:
        got = talk.config("m", fact, **chosen)
        j = got.jarvis
        j.__dict__.update(
            ui=ui, _asst_name="JARVIS", _wake_enabled=False, _awake=True, _wake_detector=None, _is_speaking=False,
            _speaking_lock=threading.Lock(), _tail_until=0.0, _out_latency=0.05, _out_level=0.0, _hush_until=0.0,
            _spoke_this_turn=False, _last_reply_audio_at=0.0, _last_user_speech=0.0, _interrupted=False,
            _last_out_logged="", _session_log=[], _dashboard=None, _vision_close_pending=False, _vision_busy=False,
            _play_cursor=0.0, _sound=reply_sound.ReplySound(24000), _visemes=VisemeStream(), _echo=EchoGuard(),
            _clear_stall=lambda: None, _pending_vision=None)

        async def nothing() -> None:
            pass

        j._flush_pending_vision = nothing
        ui.wake_get_state, ui.on_wake_manual, ui.on_text_command = j._wake_state, j._ui_wake_manual, j._on_text_command
        rounds: list[Any] = []
        prompts: list[list[dict[str, Any]]] = []
        offered: list[set[str]] = []
        from providers.base import FunctionCall

        class Model:
            caps = got.llm.caps

            async def chat(self, messages: Any, tools: Any = None, **kw: Any) -> Any:
                prompts.append([dict(m) for m in messages])
                offered.append({t["function"]["name"] for t in tools or []})
                step = rounds.pop(0) if rounds else "Very good, sir."
                if isinstance(step, str):
                    yield {"text": step}
                    return
                yield {"tool_calls": [FunctionCall(id=f"c{len(prompts)}-{i}", name=n, args=dict(args))
                                      for i, (n, args) in enumerate(step)]}

        class Ears:
            words = ""

            async def transcribe(self, pcm: bytes, rate: int = 16000) -> str:
                return self.words

        class Voice:
            async def speak(self, text: str) -> Any:
                yield b"\x01\x00" * 1200

        ears = Ears()
        spoken: list[str] = []

        async def go(story: Any) -> None:
            j._loop, j.audio_in_queue = asyncio.get_running_loop(), asyncio.Queue()
            j._turn_done_event = asyncio.Event()
            j._engine = j.session = PipelineEngine(Model(), ears, Voice(), config=got.cfg, on_screen=ui.on_screen,
                                                   log=ui.write_log)

            async def speaker() -> None:
                while True:
                    await j.audio_in_queue.get()
                    j.set_speaking(True)
                    await asyncio.sleep(0.02)
                    if j.audio_in_queue.empty():
                        j.set_speaking(False)

            tasks = [asyncio.create_task(speaker()), asyncio.create_task(j._receive_audio())]
            try:
                await asyncio.wait_for(story(), 30)
            finally:
                for t in [*tasks, *j.__dict__.get("_bg_tasks", ())]:
                    t.cancel()
                    with contextlib.suppress(BaseException):
                        await t

        async def hear(words: str) -> None:
            ears.words = words
            j._engine._mic = [b"\x00\x01" * 1600]
            await j._engine.flush_microphone()

        async def turn_over() -> None:
            await asyncio.wait_for(j._turn_done_event.wait(), 10)

        async def say(words: str, *steps: Any) -> None:
            rounds[:] = list(steps)
            j._turn_done_event.clear()
            await hear(words)
            await turn_over()

        async def until(what: Any, wait: float = 5) -> bool:
            end = time.monotonic() + wait
            while not what() and time.monotonic() < end:
                await asyncio.sleep(0.01)
            return bool(what())

        def run(story: Any) -> None:
            asyncio.run(go(story))

        def results() -> list[str]:
            return [str(m["content"]) for m in j._engine._history if m["role"] == "tool"]

        return SimpleNamespace(j=j, run=run, say=say, hear=hear, until=until, prompts=prompts, offered=offered,
                               results=results, names=got.names, cfg=got.cfg, prompt=got.prompt, rounds=rounds,
                               asleep=lambda: a.state == "sleeping" and not j._awake, spoken=spoken)

    def kinds(t: str) -> list[dict[str, Any]]:
        return [e for e in events if e["type"] == t]

    def logs() -> str:
        return "\n".join(e["text"] for e in kinds("log"))

    return SimpleNamespace(make=make, ui=ui, bus=a.bus, a=a, installed=installed, kinds=kinds, logs=logs,
                           events=events)


# --- the tools are there ---------------------------------------------------------------------------

@pytest.mark.parametrize("limits", [{}, {"max_tools": "20", "max_tool_chars": "16000"},
                                    {"max_tools": "1", "max_tool_chars": "100"}])
@pytest.mark.parametrize("fact", [QWEN, GEMMA])
def test_the_controls_are_offered_whatever_the_limits(talk, fact, limits) -> None:  # noqa: F811
    from providers.schema import CONTROL_TOOLS

    assert set(talk.config("m", fact, **limits).names) >= CONTROL_TOOLS


def test_the_prompt_never_names_a_tool_that_is_not_offered(talk) -> None:  # noqa: F811
    import jarvis_live
    from providers.schema import tool_name

    got = talk.config("m", GEMMA)
    j = got.jarvis
    every = {tool_name(d) for d in jarvis_live.TOOL_DECLARATIONS + j._action_registry.get_tool_declarations()
             + j._plugin_registry.get_tool_declarations()}
    text = got.prompt + " ".join(str(t.description) for t in got.tools)
    missing = {n for n in every - set(got.names) if "_" in n}
    assert "flight_finder" in missing and "camera_focus" in missing
    assert not [n for n in missing if n in text]
    assert "flight finder" in got.prompt.split("[WHAT YOU CANNOT DO]")[1]


def test_sleeping_and_quitting_read_differently(talk) -> None:  # noqa: F811
    said = {t.name: t.description for t in talk.config("m", QWEN).tools}
    assert "NOT for 'go to sleep'" in said["shutdown_jarvis"] and "keep running" in said["go_to_sleep"]


# --- closing what is on the screen -----------------------------------------------------------------

def _picture(ui: L.HudUI) -> None:
    ui.show_image("https://example.com/cat.png", "A cat")


SHOWS = {
    "news": lambda ui: ui._report([dict(c) for c in NEWS], False),
    "plugin": lambda ui: __import__("jarvis.sdk.context", fromlist=["HudApi"]).HudApi(ui.bus).card(
        kind="text", label="MY PLUGIN", body="hello"),
    "home": lambda ui: ui._report([dict(FAN)], True),
    "weather": lambda ui: ui._report([dict(WEATHER)], True),
    "picture": _picture,
    "camera": lambda ui: ui.start_camera_stream(),
}


@pytest.mark.parametrize("show", SHOWS)
@pytest.mark.parametrize(("words", "args"), [
    ("dismiss it", {"action": "dismiss"}), ("this means the widget", {"action": "dismiss", "which": "the widget"}),
    ("close the widget", {"action": "close"}), ("clear the screen", {"action": "clear"})])
def test_one_sentence_closes_whatever_is_up(pc, show, words, args) -> None:
    p = pc.make()

    async def story() -> None:
        SHOWS[show](pc.ui)
        assert len(pc.ui.on_screen()) == (3 if show == "news" else 1)
        pc.events.clear()
        await p.say(words, [call("news_widget", **args)], "Done, sir.")

    p.run(story)
    assert "news_widget" in p.offered[0]
    [result] = p.results()
    assert "status=done" in result and "closed=" in result and "nothing" not in result
    assert pc.ui.on_screen() == []
    if show == "camera":
        assert pc.kinds("hud.media")[-1]["open"] is False
    elif show == "picture":
        assert any(e.get("kind") == "player" and e.get("open") is False for e in pc.kinds("hud.media"))
    else:
        assert pc.kinds("hud.clear")


def test_nothing_open_is_said_and_not_claimed(pc) -> None:
    p = pc.make()

    async def story() -> None:
        await p.say("dismiss it", [call("news_widget", action="dismiss")], "Nothing is up, sir.")

    p.run(story)
    [result] = p.results()
    assert "nothing was on screen, so nothing was closed" in result and "dismissed=" not in result


def test_one_widget_of_several_closes_by_name(pc) -> None:
    ui = pc.ui
    ui._report([dict(c) for c in [*NEWS, FAN, WEATHER]], False)
    assert ui.dismiss("the weather")["closed"] == ["31°"]
    assert pc.kinds("hud.close")[-1]["ids"] == ["weather"] and len(ui._shown) == 4
    assert ui.dismiss("second")["closed"] == ["Nvidia climbs"]
    assert ui.dismiss("chu lai widget")["closed"] == ["CEILING FAN // MY ROOM"]
    out = ui.dismiss("the stock price")
    assert out["closed"] == [] and len(out["open"]) == 2      # and the result says what is up instead
    assert ui.dismiss("the news")["closed"] == ["Storm hits coast", "Election results"]
    assert pc.kinds("hud.clear") and ui.on_screen() == []


def test_closing_an_expanded_story_still_only_shrinks_it(pc, monkeypatch) -> None:
    import importlib

    from jarvis.engine import articles

    monkeypatch.setattr(articles, "read", lambda url: {"url": url, "title": "Storm", "paragraphs": ["Word. " * 60],
                                                       "source": "", "published": "", "image": "", "error": ""})
    tool = importlib.import_module("actions.news_widget").news_widget
    pc.ui._report([dict(c) for c in NEWS], False)
    pc.ui.expand_card(pc.ui.find_card("1")[0])
    assert "back on the board" in tool({"action": "close"}, player=pc.ui) and len(pc.ui.on_screen()) == 3
    assert "dismissed=3" in tool({"action": "close"}, player=pc.ui) and pc.ui.on_screen() == []


def test_a_closed_board_stays_closed_while_its_job_goes_on(pc) -> None:
    def step(n: int, approval: Any = None) -> None:
        pc.bus.emit("hud.board", {"kind": "hermes", "hermes": {"run": "hermes-1", "seconds": n, "approval": approval}})

    step(1)
    assert pc.ui.dismiss()["closed"] == ["Hermes's board"]
    assert pc.kinds("hud.board")[-1] == {**pc.kinds("hud.board")[-1], "kind": "", "closed": "hermes", "run": "hermes-1"}
    step(2)
    assert pc.ui.on_screen() == []
    step(3, {"command": "rm x", "why": ""})      # it needs an answer
    assert pc.ui.on_screen() == ["Hermes's board"]


def test_widgets_still_being_built_do_not_come_back(pc, monkeypatch) -> None:
    gate = threading.Event()
    monkeypatch.setattr(L, "_outside_temp", lambda: gate.wait(5) and None)
    monkeypatch.setattr(L.home_cards, "home_cards", lambda *a, **k: [dict(FAN)])
    pc.ui.show_home({}, "")
    pc.ui.dismiss()
    gate.set()
    for t in threading.enumerate():
        if t.name == "home-widgets":
            t.join(5)
    assert pc.ui.on_screen() == []


# --- what was heard, and what is on the screen -----------------------------------------------------

def test_the_model_is_told_what_is_on_screen_after_the_words(pc) -> None:
    p = pc.make()

    async def story() -> None:
        await p.say("hello", "Hello, sir.")
        SHOWS["home"](pc.ui)
        await p.say("this means the widget", [call("news_widget", action="dismiss")], "Done.")
        await p.say("thanks", "Sir.")

    p.run(story)
    first, second, after_tool, last = p.prompts
    assert "speech recognition" in first[0]["content"] and "clear words" in first[0]["content"]
    assert first[-1]["content"] == "hello"
    assert second[-1]["content"].startswith("this means the widget") and "CEILING FAN" in second[-1]["content"]
    assert last[-1]["content"] == "thanks"
    # Everything before the new words is the same text, so a local model need not read it again.
    assert second[:len(first)] == first and after_tool[:len(second)] == second and last[:len(after_tool)] == after_tool


# --- sleep -----------------------------------------------------------------------------------------

def test_go_to_sleep_then_hey_jarvis(pc) -> None:
    p = pc.make()

    async def story() -> None:
        await p.say("go to sleep", [call("go_to_sleep")], "Good night, sir.")
        assert await p.until(p.asleep)
        assert pc.kinds("state")[-1]["reason"] == "wake word"
        await asyncio.sleep(max(0.0, p.j._no_wake_until - time.monotonic()))
        p.j._wake_detector.on_detect()
        assert p.j._awake and pc.a.state != "sleeping"

    p.run(story)
    assert "Say 'Hey Jarvis'" in pc.logs()


def test_deaf_after_falling_asleep_only_for_its_own_echo(pc, capsys) -> None:
    p = pc.make()

    async def story() -> None:
        p.j._ensure_wake_detector()
        p.j._wake_enabled = True
        p.j.sleep("no speech")          # after a silence: it hears at once
        assert p.j._no_wake_until == 0.0
        p.j.wake("test")
        p.j.set_speaking(True)
        p.j.sleep("tapped")
        left = p.j._no_wake_until - time.monotonic()
        assert 0.1 < left < 0.5          # the speaker's delay and a margin; it was 2.5 s
        capsys.readouterr()
        p.j._on_wake_detected()
        assert not p.j._awake and "Heard 'Hey Jarvis' but ignored it" in capsys.readouterr().out
        await asyncio.sleep(left)
        p.j._on_wake_detected()
        assert p.j._awake

    p.run(story)


def test_hey_jarvis_during_the_change_counts(pc) -> None:
    p = pc.make()

    async def story() -> None:
        await p.say("go to sleep", [call("go_to_sleep")], "Good night, sir.")
        await p.hear("Hey Jarvis")           # the microphone was still open
        assert not await p.until(p.asleep, 1.0)
        assert "Staying awake" in pc.logs()
        await p.say("go to sleep", [call("go_to_sleep")], "Good night, sir.")
        assert await p.until(p.asleep)
        await p.hear("Hey, Jarvis.")         # said just before, recognised just after
        assert await p.until(lambda: p.j._awake)

    p.run(story)


def test_falling_asleep_waits_for_a_sentence_going_on(pc) -> None:
    p = pc.make()

    async def story() -> None:
        await p.say("go to sleep", [call("go_to_sleep")], "Good night, sir.")
        p.j._engine._vad_started = True
        assert not await p.until(p.asleep, 0.8)
        p.j._engine._reset_vad()
        assert await p.until(p.asleep)

    p.run(story)


@pytest.mark.parametrize("how", ["button", "typing"])
def test_waking_by_hand(pc, how) -> None:
    p = pc.make()

    async def story() -> None:
        await p.say("go to sleep", [call("go_to_sleep")], "Good night, sir.")
        assert await p.until(p.asleep)
        engine = L.LegacyEngine.__new__(L.LegacyEngine)
        engine.ui, engine.live, engine.bus = pc.ui, p.j, pc.bus
        p.j._turn_done_event.clear()
        await engine.handle({"type": "wake"} if how == "button" else {"type": "input.text", "text": "what time is it"})
        assert p.j._awake and p.j._wake_enabled is False        # the user's own setting is back
        if how == "typing":
            await asyncio.wait_for(p.j._turn_done_event.wait(), 5)
            assert p.prompts[-1][-1]["content"] == "what time is it"

    p.run(story)


def test_without_a_wake_word_it_says_so_before_going_quiet(pc) -> None:
    pc.installed["wake"] = False
    p = pc.make()

    async def story() -> None:
        await p.say("go to sleep", [call("go_to_sleep")], "The wake word isn't installed, sir. Install it?")
        assert not await p.until(p.asleep, 0.8)
        assert "NOT ASLEEP YET" in p.results()[0] and "ask which they want" in p.results()[0]
        await p.say("just sleep", [call("go_to_sleep", wake_word="skip")], "Type to wake me. Good night.")
        assert await p.until(p.asleep)

    p.run(story)
    assert "by typing or with the WAKE button" in p.results()[1]
    assert "Say 'Hey Jarvis'" not in pc.logs() and pc.kinds("state")[-1]["reason"] == "by hand"


@pytest.mark.parametrize("works", [True, False])
def test_the_wake_word_is_installed_on_request(pc, works) -> None:
    pc.installed["wake"] = False
    p = pc.make()

    def install() -> tuple[bool, str]:
        pc.installed["wake"] = works
        return works, "Wake word installed and ready." if works else "pip install failed: no network"

    async def story() -> None:
        p.j._ui_wake_install = install
        await p.say("go to sleep", [call("go_to_sleep")], "Install it?")
        await p.say("yes", [call("go_to_sleep", wake_word="install")], "Installing.", "Hey Jarvis wakes me. Night.")
        assert await p.until(p.asleep, 3) is works
        assert ("is installed and you are going" if works else "could not be installed (pip") in str(p.prompts[-1][-1])

    p.run(story)


def test_asking_for_sleep_never_quits(pc, monkeypatch) -> None:
    import jarvis_live

    quits: list[int] = []
    monkeypatch.setattr(jarvis_live, "_exit_process", quits.append)
    p = pc.make()

    async def done() -> None:
        pass

    p.j._wrap_up, p.j._stop_engines = done, lambda: None

    async def story() -> None:
        await p.say("go to sleep, Jarvis", [call("shutdown_jarvis")], "Good night.")
        assert await p.until(p.asleep) and not quits
        p.j.wake("test")
        await p.say("shut down", [call("shutdown_jarvis")], "Goodbye.")
        assert await p.until(lambda: quits, 8)

    p.run(story)


# --- two commands in one sentence ------------------------------------------------------------------

@pytest.mark.parametrize("steps", [
    [[call("news_widget", action="dismiss"), call("go_to_sleep")], "Good night."],
    [[call("go_to_sleep"), call("news_widget", action="dismiss")], "Good night."],
    [[call("news_widget", action="dismiss")], [call("go_to_sleep")], "Good night."]])
def test_dismiss_the_widget_and_go_to_sleep_does_both(pc, steps) -> None:
    p = pc.make()

    async def story() -> None:
        SHOWS["home"](pc.ui)
        pc.events.clear()
        await p.say("dismiss the widget and go to sleep", *steps)
        assert await p.until(p.asleep)

    p.run(story)
    order = [e["type"] if e["type"] == "hud.clear" else e["state"] for e in pc.events
             if e["type"] == "hud.clear" or e["type"] == "state"]
    assert order.index("hud.clear") < order.index("sleeping")
    assert any("CEILING FAN" in r and "dismissed=1" in r for r in p.results())


def test_half_of_a_double_command_is_not_learned_as_a_shortcut(pc, tmp_path) -> None:
    from providers.shortcuts import ShortcutBook

    p, book = pc.make(), ShortcutBook(tmp_path / "s.json")
    off = call("chu_lai", action="change", kind="fan", power=False)

    async def story() -> None:
        p.j._engine._shortcuts = book
        for _ in range(2):       # the same words must work twice before they become a shortcut
            await p.say("turn off the fan and dismiss the widget", [off],
                        [call("news_widget", action="dismiss")], "Done.")
            assert len(book) == 0
        await p.say("turn off the fan", [off], "The fan is off.")
        assert len(book) == 0
        await p.say("turn off the fan", [off], "The fan is off.")
        assert len(book) == 1

    p.run(story)


# --- all of them, one after the other --------------------------------------------------------------

def test_every_built_in_control_works_on_the_local_pipeline(pc, monkeypatch) -> None:
    import jarvis_live
    from core import cameras

    quits: list[int] = []
    monkeypatch.setattr(jarvis_live, "_exit_process", quits.append)
    cams = [{"index": 0, "name": "MacBook Camera"}, {"index": 1, "name": "iPhone Camera"}]
    monkeypatch.setattr(cameras, "names", lambda *a, **k: cams, raising=False)
    p = pc.make()

    async def done() -> None:
        pass

    async def look(*a: Any, **k: Any) -> None:
        pc.ui.start_camera_stream()

    p.j._wrap_up, p.j._stop_engines = done, lambda: None
    ui = pc.ui

    async def story() -> None:
        ui.start_camera_stream()
        await p.say("turn off the camera", [call("close_camera")], "Off.")
        assert ui.camera_open is False
        SHOWS["picture"](ui)
        await p.say("close the picture", [call("news_widget", action="dismiss", which="picture")], "Closed.")
        assert ui.on_screen() == []
        SHOWS["news"](ui)
        await p.say("close the second one", [call("news_widget", action="dismiss", which="second")], "Closed.")
        assert len(ui.on_screen()) == 2
        pc.bus.emit("hud.board", {"kind": "claude", "claude": {"run": "claude-1"}})
        await p.say("close the board", [call("news_widget", action="dismiss", which="board")], "Closed.")
        assert len(ui.on_screen()) == 2
        await p.say("clear the screen", [call("news_widget", action="clear")], "Cleared.")
        assert ui.on_screen() == []
        pc.a.set_muted(True)
        assert ui.muted
        pc.a.set_muted(False)
        p.j._interrupted = False
        p.j.set_speaking(True)
        p.j.interrupt()                                         # Esc and CLEAR
        assert not p.j._is_speaking
        p.j._interrupted = False
        await p.say("go to sleep", [call("go_to_sleep")], "Good night.")
        assert await p.until(p.asleep)
        p.j._no_wake_until = 0.0
        p.j._wake_detector.on_detect()
        assert await p.until(lambda: p.j._awake)
        await asyncio.sleep(0.3)
        await p.say("shut down", [call("shutdown_jarvis")], "Goodbye.")
        assert await p.until(lambda: quits, 8)

    p.run(story)
    assert set(p.offered[0]) >= {"go_to_sleep", "shutdown_jarvis", "news_widget", "screen_process", "close_camera",
                                 "switch_camera", "video_player", "background_tasks"}


# --- the old limits, typed in by hand --------------------------------------------------------------

def test_the_old_limits_typed_by_hand_become_automatic_once(card, providers, capsys) -> None:  # noqa: F811
    from jarvis.engines import local, magnitude

    def limits() -> tuple[str, str]:
        saved = providers.get_provider_config(local.SERVICE)
        return str(saved.get("max_tools") or ""), str(saved.get("max_tool_chars") or "")

    def typed(tools: str, chars: str) -> None:
        providers.save_providers(creds={local.SERVICE: {
            "base_url": magnitude.BASE_URL, "model": "quick", "max_tools": tools, "max_tool_chars": chars}})

    card.engines._save(own_tool_limits=True)        # an earlier version already looked once
    typed("20", "16000")
    card.engines._forget_old_tool_limits()          # what happens when JARVIS starts
    assert limits() == ("", "") and "automatic from now on" in capsys.readouterr().out
    typed("20", "16000")
    card.engines._forget_old_tool_limits()
    assert limits() == ("20", "16000")


def test_other_limits_are_left_alone(card, providers, capsys) -> None:  # noqa: F811
    from jarvis.engines import local, magnitude

    providers.save_providers(creds={local.SERVICE: {
        "base_url": magnitude.BASE_URL, "model": "quick", "max_tools": "40", "max_tool_chars": "60000"}})
    card.engines._forget_old_tool_limits()
    saved = providers.get_provider_config(local.SERVICE)
    assert (saved["max_tools"], saved["max_tool_chars"]) == ("40", "60000")
    assert "automatic" not in capsys.readouterr().out


@pytest.mark.parametrize(("scores", "wakes", "line"), [
    ([0.1, 0.3, 0.41, 0.1], 0, "score 0.41, needs 0.50"), ([0.1, 0.3, 0.9, 0.1], 1, ""), ([0.1, 0.05], 0, "")])
def test_a_near_miss_is_explained_on_the_console(scores, wakes, line) -> None:
    import numpy as np
    from core.wake_word import WakeWordDetector

    said: list[str] = []
    woke: list[int] = []
    d = WakeWordDetector(on_detect=lambda: woke.append(1), logger=said.append)
    left = list(scores)

    def predict(frame: Any) -> dict[str, float]:
        d._running = len(left) > 1
        return {"hey_jarvis_v0.1": left.pop(0)}

    d._model, d._running = SimpleNamespace(predict=predict, reset=lambda: None), True
    d._drain = lambda: None
    for _ in scores:
        d.feed(np.zeros((1024, 1), np.int16))
    d._loop()
    assert len(woke) == wakes and (line in " ".join(said) if line else not said)
