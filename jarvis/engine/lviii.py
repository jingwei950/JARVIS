"""The JARVIS-LVIII voice loop, run as it always was, with the new HUD as its window.

``lviii/jarvis_live.py`` is the old app's ``main.py``: the Live session, every built-in
tool, the plugins, memory, the routines (morning briefing, check-in, news watch), the
phone dashboard and pipeline mode. It talks to its window through about thirty calls on
a ``ui`` object. ``HudUI`` answers those calls with HUD events, and HUD commands go back
through the callbacks the old loop registers on it. Nothing in the old loop changes.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import sys
import threading
import time
import types
from typing import Any

from jarvis.sdk.context import named

from . import cards, home_cards
from .base import Engine

log = logging.getLogger("jarvis.engine.lviii")

# The old window's states, as the HUD names them.
STATES = {"LISTENING": "standby", "SPEAKING": "speaking", "THINKING": "thinking",
          "SLEEPING": "sleeping", "PROCESSING": "thinking", "MUTED": "muted"}

VOICE_OVER_FLOOR = 0.12   # mic level above the room's floor that counts as a voice
VOICE_HANG = 0.8          # s of quiet before the HUD stops showing listening


class _Win:
    """The old loop waits on ``ui._win._ready`` after a refused key: ready once the key changes."""

    def __init__(self) -> None:
        self.refused_key: str | None = None

    @property
    def _ready(self) -> bool:
        from jarvis import compat

        return self.refused_key is None or compat.legacy_setting("gemini_api_key") != self.refused_key


class HudUI:
    """The ``ui`` object the old loop expects, backed by the HUD's event bus."""

    def __init__(self, assistant: Any) -> None:
        self._a = assistant
        self.bus = assistant.bus
        self._win = _Win()
        self.current_file: str | None = None
        self._media: dict[str, Any] = {}
        self._quiz: dict[str, Any] = {}
        self._media_seq = 0
        self.camera_open = False
        self._state = "LISTENING"
        self._floor = 0.05
        self._last_voice = 0.0
        self._showing_listening = False
        # Callbacks the old loop assigns (defaults so a HUD command before startup is harmless).
        noop = lambda *a, **k: None  # noqa: E731
        self.on_push_to_talk = self.ptt_hold = self.on_text_command = self.on_remote_clicked = noop
        self.on_interrupt = self.on_voice_change = self.on_audio_device_change = noop
        self.on_wake_toggle = self.on_wake_manual = self.on_wake_install = noop
        self.get_plugins = lambda: []
        self.get_plugin_settings = lambda: []
        self.request_say = noop
        self.tool_catalog = lambda: []
        self.run_tool = noop
        self.wake_is_ready = lambda: False
        self.wake_get_state = lambda: {}
        # The widgets on screen, so voice can point at one ("the second one", "open it").
        self._wlock = threading.Lock()
        self._shown: list[dict[str, Any]] = []
        self._last: list[dict[str, Any]] = []
        self._last_at = 0.0
        self._report_at = 0.0
        self._focus = ""      # id of the widget last talked about
        self._expanded = ""   # id of the widget opened up, if any
        self._plain: dict[str, dict[str, Any]] = {}  # the expanded widget as it was before
        self._others = 0      # cards on the HUD that came past this mirror (the startup notices)
        self._board: dict[str, str] = {}        # what the board on the left shows: kind and run
        self._closed_runs: set[str] = set()     # jobs whose board was closed: their next step doesn't reopen it
        self._dismissals = 0  # a report still being built when the widgets were dismissed is dropped
        self.bus.subscribe(self._track)

    # --- state ---------------------------------------------------------------------

    @property
    def muted(self) -> bool:
        return bool(self._a.muted)

    def set_state(self, state: str) -> None:
        was = getattr(self, "_state", "")
        state = str(state).upper()
        # Asleep stays asleep: the old loop says LISTENING whenever a reply's audio ends (the
        # goodnight line's last chunks too), which put the HUD back to STANDBY while sleeping.
        if state == "LISTENING" and self._asleep():
            state = "SLEEPING"
        self._state = state
        self._showing_listening = False
        self._a.set_state(STATES.get(self._state, "standby"), self._wakes_by())
        if self._state == "SLEEPING" and was != "SLEEPING":
            self._rest()
        elif self._state == "SPEAKING" and was != "SPEAKING":
            self._speaking_started()

    def _wakes_by(self) -> str:
        """Asleep, the HUD says how to wake it, and "Hey Jarvis" only when something listens for that."""
        if self._state != "SLEEPING":
            return ""
        try:
            return "wake word" if (self.wake_get_state() or {}).get("listening") else "by hand"
        except Exception:  # noqa: BLE001
            return "by hand"

    def _asleep(self) -> bool:
        try:
            st = self.wake_get_state() or {}
        except Exception:  # noqa: BLE001
            return False
        return bool(st.get("enabled")) and st.get("awake") is False

    def _rest(self) -> None:
        """Asleep: back to the resting HUD. The HUD drops its widgets on the sleeping state; here a
        search still loading is ended (no progress card or late TikTok comes back) and a video stops."""
        s = self.__dict__.get("_search")
        if s:
            s["shown"] = True
            s["id"] = -1
        self.bus.emit("hud.task", {"title": "", "progress": 1, "done": True})
        if self.__dict__.get("_media"):
            self.stop_video()

    def set_audio_level(self, level: float) -> None:
        """The old loop sends the mic level while listening and the voice level while speaking."""
        level = max(0.0, min(1.0, float(level or 0.0)))
        if self._state == "SPEAKING":
            self.bus.emit("audio.level", {"in": 0.0, "out": round(level, 3), "db": round(-48 + 36 * level)})
            return
        self.bus.emit("audio.level", {"in": round(level, 3), "out": 0.0, "db": round(-48 + 36 * level)})
        self._voice(level, time.monotonic())

    def _voice(self, level: float, now: float) -> None:
        # Show listening while the user talks: the old window was always "listening" when idle.
        if self._state != "LISTENING" or self._a.muted:
            return
        if level < self._floor + 0.05:
            self._floor = 0.97 * self._floor + 0.03 * level
        if level > self._floor + VOICE_OVER_FLOOR:
            self._last_voice = now
            if not self._showing_listening:
                self._showing_listening = True
                self._a.set_state("listening")
        elif self._showing_listening and now - self._last_voice > VOICE_HANG:
            self._showing_listening = False
            self._a.set_state("standby")

    def push_visemes(self, frames: Any, hop: Any = 20, at: Any = None) -> None:
        self.bus.emit("visemes", {"frames": frames, "hop": hop, "at": at or time.time()})

    # --- text ----------------------------------------------------------------------

    def write_log(self, text: Any, *args: Any, **kwargs: Any) -> None:
        text = str(text)
        name = (self._a.settings.get("assistant_name") or "JARVIS").lower()
        head, sep, rest = text.partition(":")
        who = head.strip().lower()
        if sep and who == "you":
            self.bus.emit("transcript", {"role": "user", "text": rest.strip(), "final": True})
        elif sep and who in (name, "jarvis"):
            self.bus.emit("transcript", {"role": "jarvis", "text": rest.strip(), "final": True})
        else:
            self.bus.emit("log", {"text": text, "level": "error" if who == "err" else "info"})
        log.info("%s", text)

    # The briefing's widgets close after a minute; other widgets keep the HUD's default (two).
    BRIEF_CLOSE_MS = 60_000
    BRIEF_WINDOW_S = 150.0

    def mark_briefing(self) -> None:
        """The opening briefing has started: its news and weather widgets close sooner."""
        self._brief_until = time.monotonic() + self.BRIEF_WINDOW_S

    def _briefing(self) -> bool:
        return time.monotonic() < self.__dict__.get("_brief_until", 0.0)  # __getattr__ answers no-ops

    def _report(self, cards_: list[dict], append: bool, brief: bool = False) -> None:
        event: dict[str, Any] = {"cards": named(cards_), "append": append}
        if brief:
            event["close_after"] = self.BRIEF_CLOSE_MS
        self.bus.emit("hud.report", event)

    def stop_engines(self) -> None:
        """Before the voice loop ends the process itself (the shutdown_jarvis tool)."""
        self._a.engines.shutdown()

    def show_content(self, label: Any, text: Any, *args: Any, **kwargs: Any) -> None:
        label, body = str(label or ""), str(text or "")
        if label.upper().startswith("NEWS"):
            news = cards.news_cards(label, body)
            if news:
                self._report(news, False, brief=self._briefing())
                return
        self._report([{"kind": "text", "label": label[:48], "body": body[:900]}], False)

    # --- web search: one progress widget for all of a reply's searches, then all the widgets at once ---
    #
    # The model often searches several times in a row for one question. Every search of that run
    # joins one batch: one progress card shows them all, and the widgets go up together, once,
    # when JARVIS starts answering (or the searching has gone quiet), built from every source.

    FLUSH_QUIET_S = 2.5   # no new search for this long after the last result: show the widgets

    def _batch(self) -> dict[str, Any] | None:
        b = self.__dict__.get("_search")
        return b if b and not b.get("shown") else None

    def search_started(self, mode: Any, query: Any) -> None:
        """A web search has begun: join (or start) the batch, and start fetching its media now."""
        mode, query = str(mode or "search").lower(), str(query or "").strip()
        jobs: dict[str, Any] = {}
        if mode != "news" and query:
            try:
                from .web_media import start
                jobs = start(query)
            except Exception as e:  # noqa: BLE001 — the search itself still runs
                log.info("search prefetch: %s", e)
        item = {"mode": mode, "query": query, "jobs": jobs, "text": None}
        with self._search_lock():
            b = self._batch()
            if b is not None:
                self._cancel_flush(b)
                b["items"].append(item)
                return
            sid = self.__dict__.get("_search_seq", 0) + 1
            self._search_seq = sid
            b = {"id": sid, "items": [item], "t0": time.monotonic(), "shown": False, "timer": None}
            self._search = b
        title = "NEWS SEARCH" if mode == "news" else "WEB SEARCH"
        threading.Thread(target=self._search_progress, args=(b, title), name="search-progress", daemon=True).start()

    def _search_lock(self) -> threading.Lock:
        lock = self.__dict__.get("_slock")
        if lock is None:
            lock = self._slock = threading.Lock()
        return lock

    def _cancel_flush(self, b: dict[str, Any]) -> None:
        t = b.get("timer")
        if t is not None:
            t.cancel()
            b["timer"] = None

    def _search_progress(self, b: dict[str, Any], title: str) -> None:
        t0 = time.monotonic()
        while not b.get("shown") and self.__dict__.get("_search") is b:
            el = time.monotonic() - t0
            if el > 45:
                self._flush_search(b)
                return
            items = list(b["items"])
            jobs = [j for it in items for j in it["jobs"].values()]
            done = sum(1 for j in jobs if j.done())
            pages = 0
            for it in items:
                f = it["jobs"].get("pages")
                if f is not None and f.done() and not f.exception():
                    pages += len(f.result() or [])
            answered = sum(1 for it in items if it["text"] is not None)
            q = items[-1]["query"] or title.title()
            if answered < len(items):
                step = f"Searching: {q[:40]}" if len(items) == 1 else f"Search {len(items)}: {q[:36]}"
            elif jobs and done < len(jobs):
                step = "Collecting pictures and a TikTok"
            else:
                step = "Putting it together"
            part = (answered + (done / len(jobs) if jobs else 0)) / (len(items) * (2 if jobs else 1))
            prog = min(0.95, 0.06 + 0.84 * part + min(0.05, el / 200))
            self.bus.emit("hud.task", {"title": title, "step": step, "progress": prog,
                                       "sources": max(1, pages or len(items)),
                                       "source": " · ".join(it["query"] for it in items if it["query"]).upper()[:28],
                                       "elapsed": int(el)})
            time.sleep(0.35)

    def search_finished(self, sid: int | None = None) -> None:
        """Clear the progress widget (the widgets are showing, or the search failed)."""
        s = self.__dict__.get("_search") or {}
        if sid is not None and s.get("id") != sid:
            return
        if s:
            s["shown"] = True
            self._cancel_flush(s)
        self.bus.emit("hud.task", {"title": "", "progress": 1, "done": True})

    def search_failed(self, query: Any = "") -> None:
        """One search of the batch found nothing: drop it; the others still show."""
        q = str(query or "").strip()
        with self._search_lock():
            b = self._batch()
            if b is None:
                return
            b["items"] = [it for it in b["items"] if not (it["query"] == q and it["text"] is None)]
        if not b["items"]:
            self.search_finished(b["id"])
        else:
            self._schedule_flush(b)

    def show_search(self, mode: Any, query: Any, text: Any) -> None:
        """A search's answer is in: keep it in the batch; the widgets show when JARVIS starts to
        answer, or once no further search has started for a moment."""
        mode, query, text = str(mode or "search").lower(), str(query or "").strip(), str(text or "")
        b = self._batch()
        if b is None:  # a result without a start (an older caller): a batch of one
            self.search_started(mode, query)
            b = self._batch()
            if b is None:
                return
        with self._search_lock():
            item = next((it for it in b["items"] if it["query"] == query and it["text"] is None), None)
            if item is None:
                item = {"mode": mode, "query": query, "jobs": {}, "text": None}
                b["items"].append(item)
            item["text"] = text
        self._schedule_flush(b)

    def _schedule_flush(self, b: dict[str, Any]) -> None:
        with self._search_lock():
            if b.get("shown"):
                return
            self._cancel_flush(b)
            t = threading.Timer(self.FLUSH_QUIET_S, self._flush_search, args=(b,))
            t.daemon = True
            b["timer"] = t
            t.start()

    def _speaking_started(self) -> None:
        """JARVIS has started answering: the batch's widgets go up now."""
        b = self._batch()
        if b is not None and any(it["text"] is not None for it in b["items"]):
            self._flush_search(b)

    def _flush_search(self, b: dict[str, Any]) -> None:
        with self._search_lock():
            if b.get("shown") or self.__dict__.get("_search") is not b:
                return
            b["shown"] = True
            self._cancel_flush(b)
            items = [it for it in b["items"] if it["text"] is not None]
        threading.Thread(target=self._build_search_cards, args=(b["id"], items), name="search-widgets",
                         daemon=True).start()

    def _build_search_cards(self, sid: int, items: list[dict[str, Any]]) -> None:
        from concurrent.futures import wait

        from jarvis.core import media

        from .web_media import result

        asked = self._dismissals
        all_jobs = [j for it in items for j in it["jobs"].values()]
        try:
            wait([it["jobs"]["pages"] for it in items if "pages" in it["jobs"]], timeout=2.5)
            wait(all_jobs, timeout=1.0)
        except Exception as e:  # noqa: BLE001
            log.info("search widgets: %s", e)

        def pictures(only_late: bool = False) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for it in items:
                if only_late and it.get("_ims_used"):
                    continue
                f = it["jobs"].get("images")
                if f is None or not f.done():
                    continue
                it["_ims_used"] = True
                for im in result(it["jobs"], "images", []):
                    if im.get("file"):
                        im["image"] = media.share(im["file"])
                    out.append(im)
            return out

        built: list[dict[str, Any]] = []
        searches = [it for it in items if it["mode"] != "news" and it["query"]]
        for it in items:
            if it not in searches:
                label = f"{it['mode'].upper()} — {it['query'][:38]}" if it["query"] else it["mode"].upper()
                built += cards.news_cards(label, it["text"]) or [
                    {"id": f"text-{len(built)}", "kind": "text", "label": label[:48], "body": it["text"][:900]}]
        video = None
        if searches:
            pages: list[dict[str, Any]] = []
            for it in searches:
                pages += result(it["jobs"], "pages", [])
            video = next((v for v in (result(it["jobs"], "video") for it in searches) if v), None)
            label = searches[0]["query"] if len(searches) == 1 else " / ".join(it["query"] for it in searches)
            answer = "\n\n".join(it["text"] for it in searches if it["text"])
            built += cards.search_cards(label[:60], answer, pages, pictures(), video)
        built = built[: cards.MAX_CARDS]
        seen_ids: set[str] = set()
        for c in built:  # two news searches both number their stories from news-1
            cid = base = str(c.get("id") or "")
            k = 2
            while cid in seen_ids:
                cid, k = f"{base}-{k}", k + 1
            if cid:
                c["id"] = cid
                seen_ids.add(cid)
        self.search_finished(sid)
        if not built or self._dismissals != asked:
            return
        self.bus.emit("hud.report", {"cards": built, "append": False})
        if video:
            self._play_tiktok_file(searches[0]["query"], video, sid)
        late = [j for j in all_jobs if not j.done()]
        if not late or not searches:
            return
        wait(late, timeout=12)
        if self.__dict__.get("_search", {}).get("id") != sid:
            return
        late_ims = pictures(only_late=True)
        v = None if video else next((x for x in (result(it["jobs"], "video") for it in searches) if x), None)
        if not late_ims and not v:
            return
        have = sum(1 for c in built if c.get("kind") == "image")
        more = [c for c in cards.search_cards(searches[0]["query"], "", [], late_ims[: max(0, 2 - have)], v)
                if c.get("kind") in ("image", "video")]
        for c in more:
            if c.get("kind") == "image":
                c["id"] = f"img-late-{c['id']}"
        if more:
            self.bus.emit("hud.report", {"cards": more, "append": True, "if_showing": built[0].get("id")})
        if v:
            self._play_tiktok_file(searches[0]["query"], v, sid)

    def _play_tiktok_file(self, query: str, video: dict[str, str], sid: int | None = None) -> None:
        """Swap the TikTok embed (which won't play in an app window) for the video file itself."""
        try:
            from jarvis.core import media

            from .web_media import download_tiktok
            path = download_tiktok(video)
        except Exception as e:  # noqa: BLE001 — the embed card stays
            log.info("tiktok file: %s", e)
            return
        if not path:
            return
        if sid is not None and (self.__dict__.get("_search") or {}).get("id") != sid:
            return  # a newer search has taken over the widgets
        card = dict(cards.tiktok_card(query, video), src=media.share(path), file=True)
        # replace_only: if the widgets were closed meanwhile, don't bring the video back on its own.
        self.bus.emit("hud.report", {"cards": [card], "append": True, "replace_only": True})

    # --- widgets voice can point at: expand a news story, open it in the browser ---------
    #
    # Every report the HUD is sent is mirrored here (the same append and replace rules as the
    # HUD's store); the HUD says which widgets are still up when it closes them on its own.

    RECENT_S = 15 * 60  # closed widgets can still be named this long ("open the second one")

    def _track(self, e: dict[str, Any]) -> None:
        t = e.get("type")
        if t == "hud.report":
            new = [dict(c) for c in e.get("cards") or [] if isinstance(c, dict)]
            with self._wlock:
                ids = {c.get("id") for c in self._shown}
                if e.get("if_showing") and e["if_showing"] not in ids:
                    return
                if e.get("replace_only") and not all(c.get("id") in ids for c in new):
                    return
                if not e.get("append") or not self._shown:
                    if self._shown:
                        self._last, self._last_at = self._shown, time.monotonic()
                    self._shown, self._focus, self._expanded, self._plain = new, "", "", {}
                else:
                    by_id = {c.get("id"): c for c in new if c.get("id")}
                    merged = [by_id.pop(c.get("id"), c) if c.get("id") else c for c in self._shown]
                    self._shown = merged + [c for c in new if not c.get("id") or c.get("id") in by_id]
                self._report_at = time.monotonic()
        elif t == "hud.clear" or (t == "state" and e.get("state") == "sleeping"):
            self._forget_shown()
        elif t == "hud.close":
            gone = set(e.get("ids") or [])
            with self._wlock:
                self._shown = [c for c in self._shown if c.get("id") not in gone]
        elif t == "hud.board":
            kind = str(e.get("kind") or "")
            job = e.get(kind) or {}
            run = str(job.get("run") or "")
            if not kind:
                if not e.get("closed") or e["closed"] == self._board.get("kind"):
                    self._board = {}
            elif run not in self._closed_runs or job.get("approval"):
                self._closed_runs.discard(run)
                self._board = {"kind": kind, "run": run}

    def _forget_shown(self) -> None:
        with self._wlock:
            if self._shown:
                self._last, self._last_at = self._shown, time.monotonic()
            self._shown, self._expanded, self._plain, self._others = [], "", {}, 0

    def clear_cards(self) -> int:
        """Take every widget off the HUD now ("dismiss the widgets"), the same way going to sleep
        does. Returns how many were up."""
        with self._wlock:
            n = len(self._shown)
            self._dismissals += 1
        self.bus.emit("hud.clear", {})
        return n

    # --- "dismiss it", "close the widget", "clear the screen": whatever kind is on show ---------

    _BOARDS = {"code": "the coding agent's board", "quiz": "the quiz", "review": "the document review",
               "claude": "Claude's board", "hermes": "Hermes's board"}
    _ANY = {"widget", "widgets", "card", "cards", "them", "these", "those", "both", "panel", "window", "popup",
            "one", "ones", "thing", "up", "current", "open", "shown", "showing", "displayed", "please", "none"}
    _WHOLE = {"all", "everything", "screen", "every", "hud", "display"}

    @staticmethod
    def _card_name(c: dict[str, Any]) -> str:
        label = str(c.get("label") or "")
        name = label if c.get("kind") == "home" else (c.get("title") or label or c.get("name") or c.get("kind"))
        return " ".join(str(name or "a widget").split())[:80]

    def _open_now(self) -> dict[str, Any]:
        with self._wlock:
            return {"cards": list(self._shown), "others": self._others, "board": dict(self._board),
                    "media": str(self._media.get("kind") or ""), "camera": bool(self.camera_open)}

    def _listed(self, cards_: list[dict[str, Any]]) -> list[str]:
        """Every widget in words, with the number find_card() takes for a story or a picture."""
        out, stories, pictures = [], 0, 0
        for c in cards_:
            source = f" ({c['source']})" if c.get("source") else ""
            if self._story(c):
                stories += 1
                pic = "with a picture" if c.get("src") or c.get("image") else "no picture"
                out.append(f'article {c.get("n") or stories} "{self._card_name(c)}"{source}, {pic}')
            elif c.get("kind") == "image":
                pictures += 1
                out.append(f'picture {pictures} "{" ".join(str(c.get("body") or self._card_name(c)).split())[:80]}"'
                           f"{source}")
            else:
                out.append(f'widget "{self._card_name(c)}"')
        return out

    def on_screen(self) -> list[str]:
        """What the user is looking at, in words."""
        up = self._open_now()
        names = self._listed(up["cards"]) + ["a notice"] * bool(up["others"])
        if up["media"]:
            names.append("a video" if up["media"] == "video" else "a picture")
        if up["board"]:
            names.append(self._BOARDS.get(up["board"]["kind"], "a board"))
        return names + ["the live camera view"] * up["camera"]

    def dismiss(self, which: Any = "", everything: bool = False) -> dict[str, list[str]]:
        """Close what is on show and say truthfully what that was: {"closed": [...], "open": [...]}.

        With nothing named, the widgets and the player go; the board only when none of those is up, and the
        camera only when it is all there is (it fills the screen). Naming one closes that one."""
        up = self._open_now()
        filler = (self._STOP - {"news"}) | self._ANY
        words = [w for w in re.findall(r"[\w']+", str(which or "").lower()) if w not in filler]
        everything = everything or bool(set(words) & self._WHOLE)
        words = [w for w in words if w not in self._WHOLE]
        closed: list[str] = []
        if words and not everything:
            said = set(words)
            if said & {"camera", "webcam"} and up["camera"]:
                self.stop_camera_stream()
                closed.append("the live camera view")
            elif said & {"video", "picture", "image", "photo", "player"} and up["media"]:
                self.stop_video()
                closed.append("the video" if up["media"] == "video" else "the picture")
            elif said & {"board", "quiz", "review", "job", "claude", "hermes", "code"} and up["board"]:
                closed.append(self._close_board(up["board"]))
            else:
                ids = self._named_cards(words, up["cards"])
                if ids:
                    closed = [self._card_name(c) for c in up["cards"] if c.get("id") in ids]
                    if len(ids) == len(up["cards"]) and not up["others"]:
                        self.clear_cards()
                    else:
                        self.bus.emit("hud.close", {"ids": sorted(ids)})
            return {"closed": closed, "open": self.on_screen()}
        if up["cards"] or up["others"]:
            self.clear_cards()
            closed += [self._card_name(c) for c in up["cards"]] + ["a notice"] * bool(up["others"])
        else:
            self.bus.emit("hud.clear", {})      # in case the HUD shows one this side has lost track of
        if up["media"]:
            self.stop_video()
            closed.append("the video" if up["media"] == "video" else "the picture")
        if up["board"] and (everything or not closed):
            closed.append(self._close_board(up["board"]))
        if up["camera"] and (everything or not closed):
            self.stop_camera_stream()
            closed.append("the live camera view")
        return {"closed": closed, "open": self.on_screen()}

    def _named_cards(self, words: list[str], cards_: list[dict[str, Any]]) -> set[str]:
        """The widgets the words fit best: a number or ordinal, a kind ("the weather"), or words on the card."""
        at = next((int(w) if w.isdigit() else self._ORD[w] for w in words if w.isdigit() or w in self._ORD), 0)
        if "last" in words:
            at = len(cards_)
        if at:
            stories = [c for c in cards_ if self._story(c)] or cards_
            return {str(stories[at - 1].get("id"))} if at <= len(stories) else set()
        fits: dict[str, int] = {}
        for c in cards_:
            text = " ".join(str(c.get(k) or "") for k in ("kind", "device", "label", "title", "name", "room", "body"))
            if c.get("kind") == "home":
                text += " chu lai home house device"
            if c.get("kind") == "news":
                text += " article web result search"
            have = set(re.findall(r"[\w']+", text.lower()))
            n = sum(1 for w in set(words) if w in have or w.rstrip("s") in have)
            if n:
                fits[str(c.get("id"))] = n
        best = max(fits.values(), default=0)
        return {i for i, n in fits.items() if n == best}

    def _close_board(self, board: dict[str, str]) -> str:
        if board["kind"] == "quiz" and self._quiz:
            self.quiz_command({"type": "quiz.close"})       # hands back what was answered, like its own ✕
        else:
            self.board_closed(board)
        return self._BOARDS.get(board["kind"], "the board")

    def board_closed(self, m: dict[str, Any]) -> None:
        """The board was closed, by voice or with its ✕. The job goes on; its next step doesn't open it again."""
        run = str(m.get("run") or "")
        if run:
            self._closed_runs.add(run)
        self.bus.emit("hud.board", {"kind": "", "closed": str(m.get("kind") or ""), "run": run})

    def hud_shown(self, m: dict[str, Any]) -> None:
        """The HUD's own list of the widgets still up (it closes them itself after two minutes)."""
        self._others = int(m.get("more") or 0)
        if time.monotonic() - self._report_at < 1.5:
            return  # this list may predate the report just sent
        ids = {str(i) for i in m.get("ids") or []}
        if not ids:
            self._forget_shown()
            return
        with self._wlock:
            self._shown = [c for c in self._shown if str(c.get("id")) in ids]

    def screen_cards(self) -> list[dict[str, Any]]:
        """The stories on screen that have an address, in the order they're numbered; when none
        are up, the ones that closed in the last few minutes."""
        with self._wlock:
            pool = self._shown
            if not any(self._story(c) for c in pool) and time.monotonic() - self._last_at < self.RECENT_S:
                pool = self._last
            return [c for c in pool if self._story(c)]

    @staticmethod
    def _story(c: dict[str, Any]) -> bool:
        """A news or web-result widget with a page behind it (not the TikTok, a picture or the summary)."""
        return c.get("kind") == "news" and str(c.get("url") or "").startswith("http")

    _PICTURE = {"picture", "pictures", "image", "images", "photo", "photos", "visual", "visuals"}

    def _linked_media(self) -> list[dict[str, Any]]:
        """The pictures and videos on screen that come from a page, which can be opened like a story."""
        with self._wlock:
            return [c for c in self._shown if c.get("kind") in ("image", "video")
                    and str(c.get("url") or "").startswith("http")]

    _ORD = {"first": 1, "top": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
            "eighth": 8, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}
    _VAGUE = {"", "it", "this", "that", "this one", "that one", "the one", "the article", "the story",
              "the news", "the link", "the page"}
    _STOP = {"the", "a", "an", "of", "on", "about", "one", "story", "article", "news", "in", "to", "and",
             "for", "with", "that", "this", "it", "more", "tell", "me", "open", "card", "widget", "is", "has", "have"}

    def find_card(self, which: Any) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """(the card meant, every card that could be meant) for "2", "the second one", "last",
        "the one about Nvidia", or nothing at all (the one just talked about, or the only one)."""
        import re

        cards_ = self.screen_cards()
        with self._wlock:
            up = [f"{c.get('id')}:{c.get('kind')}" for c in self._shown]
        log.info("news_widget which=%r up=%s stories=%s", which, up, [c.get("id") for c in cards_])
        w = re.sub(r"[^\w\s]", " ", str(which or "").lower()).strip()
        w = re.sub(r"\s+", " ", w)
        linked = self._linked_media()
        if not cards_ and not linked:
            return None, []
        words = {x for x in w.split() if x not in self._STOP and len(x) > 1}
        if linked and (words & self._PICTURE or not cards_):
            # "picture 2", "the one with visuals": a picture's own page, unless the words fit a story better.
            pictures = [c for c in linked if c.get("kind") == "image"] or linked
            words -= self._PICTURE
            at = next((int(x) if x.isdigit() else self._ORD[x] for x in w.split()
                       if x.isdigit() or x in self._ORD), 0)
            if at:
                return (pictures[at - 1] if at <= len(pictures) else None), cards_ + linked
            if not words:
                return (pictures[0] if len(pictures) == 1 else None), cards_ + linked
            cards_ = pictures + cards_
        elif linked and words:
            cards_ = cards_ + linked
        if w in self._VAGUE or not words and not re.search(r"\d", w) and not any(
                re.search(rf"\b{k}\b", w) for k in (*self._ORD, "last", "bottom", "final")):
            hit = next((c for c in cards_ if c.get("id") == (self._expanded or self._focus)), None)
            if hit is None and len(cards_) == 1:
                hit = cards_[0]
            return hit, cards_
        if re.search(r"\b(last|bottom|final)\b", w):
            return cards_[-1], cards_
        full = [c for c in cards_ if len(words) > 1 and words <= set(
            re.findall(r"\w+", f"{c.get('title')} {c.get('body')}".lower()))]
        if len(full) == 1:
            return full[0], cards_          # "Quest 4 rumours" is a headline, not the fourth story
        m = re.search(r"\b(\d+)(?:st|nd|rd|th)?\b", w)
        n = int(m.group(1)) if m else next((v for k, v in self._ORD.items() if re.search(rf"\b{k}\b", w)), 0)
        if n:
            # The number on the widget ("WEB // 01") first, then its place among the stories.
            same = [c for c in cards_ if c.get("n") == n]
            if len(same) == 1:
                return same[0], cards_
            return (cards_[n - 1] if 0 < n <= len(cards_) else None), cards_
        best, score = None, 0
        for c in cards_:
            text = " ".join(str(c.get(k) or "") for k in ("title", "source", "label", "body")).lower()
            have = set(re.findall(r"\w+", text))
            sc = sum(2 if x in have else (1 if x in text else 0) for x in words)
            if sc > score:
                best, score = c, sc
        return best, cards_

    def expand_card(self, card: dict[str, Any]) -> dict[str, Any]:
        """Open a story's widget up into the whole article. Returns what was read."""
        from . import articles

        cid = str(card.get("id") or "")
        with self._wlock:
            back = []
            if self._expanded and self._expanded != cid and self._expanded in self._plain:
                back.append(self._plain.pop(self._expanded))
            plain = self._plain.get(cid) or {k: v for k, v in card.items()
                                             if k not in ("expanded", "article", "loading")}
        # (An append to an empty HUD starts a new report, which resets what's tracked: set it after.)
        self.bus.emit("hud.report", {"cards": back + [dict(plain, expanded=True, loading=True)], "append": True})
        with self._wlock:
            self._plain[cid] = plain
            self._expanded = self._focus = cid
        art = articles.read_story(str(plain.get("url") or ""), str(plain.get("title") or ""),
                                  str(plain.get("source") or ""), search=self.other_coverage)
        if not art.get("via"):
            art["source"] = art.get("source") or plain.get("source") or ""
        with self._wlock:
            still = self._expanded == cid
        if still:
            self.bus.emit("hud.report", {"cards": [dict(plain, expanded=True, article=art)], "append": True})
        return art

    @staticmethod
    def other_coverage(headline: str) -> list[dict[str, Any]]:
        """Other outlets' pages on a story, for one whose own page can't be read: Google News
        first (its links are decoded to the publisher's own), then DuckDuckGo news."""
        from .web_media import _ws

        ws = _ws()
        rows: list[dict[str, Any]] = []
        try:
            rows = ws._google_news(headline, max_results=10)
        except Exception as e:  # noqa: BLE001
            log.info("other coverage (google news): %s", e)
        if len(rows) < 3:
            try:
                rows += ws._ddg_news(headline, max_results=8)
            except Exception as e:  # noqa: BLE001
                log.info("other coverage (ddg news): %s", e)
        return rows

    def expanded_card(self) -> dict[str, Any] | None:
        with self._wlock:
            return next((c for c in self._shown if self._expanded and c.get("id") == self._expanded), None)

    def collapse_card(self, card: dict[str, Any] | None = None) -> bool:
        with self._wlock:
            cid = str((card or {}).get("id") or self._expanded)
            plain = self._plain.pop(cid, None)
            if self._expanded == cid:
                self._expanded = ""
        if plain is None:
            return False
        self.bus.emit("hud.report", {"cards": [plain], "append": True, "replace_only": True})
        return True

    def open_card(self, card: dict[str, Any]) -> str:
        """Open a story in the default web browser. Returns the address opened."""
        url = str(card.get("url") or "")
        art = card.get("article") or {}
        if isinstance(art, dict) and str(art.get("url") or "").startswith("http"):
            url = art["url"]  # the publisher's own address, already worked out
        if not url.startswith(("http://", "https://")):
            return ""
        self._focus = str(card.get("id") or "")
        open_in_browser(url)
        return url

    def hud_open(self, m: dict[str, Any]) -> None:
        """The OPEN button on an expanded widget."""
        cid = str(m.get("id") or "")
        with self._wlock:
            card = next((c for c in self._shown if str(c.get("id")) == cid), None)
        if card:
            self.open_card(card)

    def show_weather(self, text: Any) -> None:
        """A weather card beside whatever is showing (the briefing reads news and weather together)."""
        card = cards.weather_card(str(text or ""))
        if card:
            self._report([card], True, brief=self._briefing())

    def show_home(self, data: Any, room: str = "", kind: str = "", device: str = "",
                  same: Any = None, whole: bool = False) -> None:
        """Smart home widgets from the Chu Lai plugin. A whole-home read is a new report with the
        outside temperature beside the rooms; anything narrower updates or adds every device's card,
        the ones asked about first, so the rest of Chu Lai shows beside them."""
        data = dict(data or {})

        asked = self._dismissals

        def build() -> None:
            outside = _outside_temp() if whole else None
            built = home_cards.home_cards(data, room, kind, device, outside=outside, same=same)
            if built and self._dismissals == asked:
                self.bus.emit("hud.report", {"cards": built, "append": not whole})

        if whole:
            threading.Thread(target=build, name="home-widgets", daemon=True).start()
        else:
            build()

    # --- the board: the coding agent's job, a quiz, a document review ---------------

    def show_code_job(self, job: Any) -> None:
        job = dict(job or {})
        if not job:
            return
        files = job.get("files") or {}
        self.bus.emit("hud.board", {"kind": "code", "code": {
            "title": f"CODE AGENT — {job.get('folder', '')} · {job.get('model', '')}"[:60],
            "run": f"code-{job.get('started') or ''}", "status": str(job.get("status", "")),
            "phases": list(job.get("phases") or ("reading", "planning", "writing", "checking", "testing")),
            "finished": bool(job.get("finished")),
            "seconds": round(float((job.get("finished") or time.time()) - float(job.get("started") or time.time()))),
            "request": str(job.get("request", "")), "summary": str(job.get("summary") or ""),
            "files": [{"path": str(path), "state": str(f.get("state", "")), "new": f.get("action") == "create",
                       "what": str(f.get("what", ""))[:110]} for path, f in files.items()],
            "steps": [{"t": round(float(t), 1), "msg": str(msg)}
                      for t, msg in list(job.get("steps") or [])[-14:]][::-1],
        }})

    def show_review(self, title: Any, summary: Any, findings: Any, unclear: Any = None) -> None:
        order = {"serious": 0, "caution": 1, "note": 2}
        items = sorted((dict(f) for f in (findings or [])), key=lambda f: order.get(str(f.get("severity")), 3))
        self.bus.emit("hud.board", {"kind": "review", "review": {
            "title": str(title or ""), "summary": str(summary or ""),
            "findings": [{k: str(f.get(k) or "") for k in ("heading", "detail", "severity", "quote", "suggestion")}
                         for f in items],
            "unclear": [str(u) for u in (unclear or [])]}})

    def show_quiz(self, topic: Any, questions: Any, grade: Any = None) -> None:
        qs = [dict(q) for q in (questions or [])]
        if not qs:
            return
        self._quiz = {"topic": str(topic or ""), "questions": qs, "grade": grade, "i": 0, "results": []}
        self._quiz_show()

    def _quiz_show(self, result: dict[str, Any] | None = None) -> None:
        q = self._quiz["questions"][self._quiz["i"]]
        self.bus.emit("hud.board", {"kind": "quiz", "quiz": {
            "topic": self._quiz["topic"], "i": self._quiz["i"], "total": len(self._quiz["questions"]),
            "question": str(q.get("question", "")), "options": [str(o) for o in (q.get("options") or [])],
            "result": result}})

    def hide_quiz(self) -> None:
        if self._quiz:
            self._quiz = {}
            self.bus.emit("hud.board", {"kind": "", "closed": "quiz"})

    def quiz_command(self, m: dict[str, Any]) -> None:
        """quiz.answer {given} marks the current question; quiz.next moves on or hands the result back."""
        if not self._quiz:
            return
        if m.get("type") == "quiz.answer":
            if len(self._quiz["results"]) > self._quiz["i"]:
                return  # already answered
            q = self._quiz["questions"][self._quiz["i"]]
            given = str(m.get("given") or "").strip()
            verdict = None
            if callable(self._quiz.get("grade")):
                try:
                    verdict = self._quiz["grade"](q, given)
                except Exception:  # noqa: BLE001
                    verdict = None
            self._quiz["results"].append({"question": q.get("question", ""), "type": q.get("type", ""),
                                          "given": given, "answer": q.get("answer", ""), "correct": verdict})
            self._quiz_show({"correct": verdict, "answer": str(q.get("answer", "")), "note": str(q.get("note") or ""),
                             "given": given})
            return
        if m.get("type") == "quiz.close":
            if self._quiz["results"]:
                self._quiz_finish()
            else:
                self.hide_quiz()
            return
        if m.get("type") == "quiz.next" and len(self._quiz["results"]) > self._quiz["i"]:
            if self._quiz["i"] < len(self._quiz["questions"]) - 1:
                self._quiz["i"] += 1
                self._quiz_show()
            else:
                self._quiz_finish()

    def _quiz_finish(self) -> None:
        topic, results = self._quiz["topic"], self._quiz["results"]
        self.hide_quiz()
        right = sum(1 for r in results if r["correct"] is True)
        unsure = sum(1 for r in results if r["correct"] is None)
        total = len(results)
        self.write_log(f"SYS: QUIZ: {topic or 'quiz'} — {right}/{total} correct")
        lines = [f"[QUIZ_DONE] topic={topic or 'general'} | auto-marked {right}/{total} correct"
                 + (f", {unsure} still need your marking" if unsure else "")]
        for i, r in enumerate(results, 1):
            state = "correct" if r["correct"] is True else "wrong" if r["correct"] is False else "NEEDS MARKING"
            lines.append(f"{i}. [{r['type']}] {r['question']} | they answered: {r['given'] or '(blank)'} | "
                         f"expected: {r['answer']} | {state}")
        lines.append(
            "Mark every question flagged NEEDS MARKING yourself — accept an answer that means the same thing. "
            "Then tell them how they did in their own language: the score, what they got wrong and why, in a "
            "couple of sentences. Offer another round only if it fits. Remember something only if it would still "
            "matter next week — that they are working through a subject, or keep missing the same thing. A score "
            "from one session is not worth a memory, and a memory per quiz would bury the things that are.")
        threading.Thread(target=self.on_text_command, args=("\n".join(lines),), daemon=True).start()

    # --- a file or folder handed to JARVIS (the old window's drop box) ---------------

    _SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "venv", ".venv", "env", "__pycache__", ".mypy_cache",
                  ".pytest_cache", "dist", "build", ".idea", ".vscode", ".next", "target", ".jarvis_backup"}

    @staticmethod
    def _size(n: int) -> str:
        for unit, step in (("B", 1), ("KB", 1024), ("MB", 1024**2), ("GB", 1024**3)):
            if n < step * 1024 or unit == "GB":
                return f"{n} B" if unit == "B" else f"{n / step:.1f} {unit}"
        return f"{n} B"

    def load_file(self, path: str) -> None:
        """What the old drop box did: remember the path and tell the model it arrived."""
        import os
        from pathlib import Path

        p = Path(path).expanduser()
        if not p.exists():
            return
        self.current_file = str(p)
        name = (self._a.settings.get("assistant_name") or "JARVIS")
        if p.is_dir():
            n = 0
            for _root, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if d not in self._SKIP_DIRS]
                n += len(files)
                if n > 20000:
                    break
            self.bus.emit("file", {"name": p.name, "kind": "folder", "detail": f"{n} files",
                                   "hint": f"Tell {name} what to change in it"})
            msg = (f"[FOLDER_UPLOADED] path={p} | name={p.name} | files={n} | "
                   f"Briefly tell the user the project folder '{p.name}' is loaded "
                   "and that you can improve, fix or extend it with the coding "
                   "model — ask what they want changed. When they say, call "
                   "dev_agent with mode='improve' and their request as the description.")
        else:
            size = self._size(p.stat().st_size)
            self.bus.emit("file", {"name": p.name, "kind": "file", "detail": size,
                                   "hint": f"Tell {name} what to do with it"})
            msg = (f"[FILE_UPLOADED] path={p} | name={p.name} | type={p.suffix.lstrip('.')} | size={size} | "
                   f"Briefly tell the user you can see the file '{p.name}' ({size}) has been uploaded "
                   "and ask what they'd like to do with it.")
        self.write_log(f"SYS: {'FOLDER' if p.is_dir() else 'FILE'}: {p.name} loaded")
        threading.Thread(target=self.on_text_command, args=(msg,), daemon=True).start()

    def clear_file(self) -> None:
        self.current_file = None
        self.bus.emit("file", {"name": "", "kind": "", "detail": "", "hint": ""})

    # --- video and pictures on the display ------------------------------------------

    def _player(self, **event: Any) -> None:
        self.bus.emit("hud.media", {"kind": "player", **event})

    def show_video(self, source: Any, title: Any = "", muted: bool = True, audio_source: Any = "",
                   *args: Any, **kwargs: Any) -> None:
        from jarvis.core.media import source_url

        self._media_seq += 1
        self._media = {"kind": "video", "position": 0.0, "duration": 0.0, "paused": False}
        self._player(open=True, media="video", src=source_url(str(source)),
                     audio=source_url(str(audio_source)) if audio_source else "",
                     title=str(title or ""), muted=bool(muted), seq=self._media_seq)

    def show_image(self, path: Any, title: Any = "", *args: Any, **kwargs: Any) -> None:
        from jarvis.core.media import source_url

        self._media_seq += 1
        self._media = {"kind": "image", "position": 0.0, "duration": 0.0, "paused": False}
        self._player(open=True, media="image", src=source_url(str(path)), title=str(title or ""),
                     seq=self._media_seq)

    def stop_video(self) -> None:
        self._media = {}
        self._player(open=False)

    def set_video_muted(self, muted: bool) -> None:
        self._player(cmd="mute", muted=bool(muted))

    def seek_video(self, seconds: float, relative: bool = True) -> None:
        self._player(cmd="seek", seconds=float(seconds), relative=bool(relative))

    def pause_video(self, paused: bool = True) -> None:
        self._player(cmd="pause", paused=bool(paused))

    def video_is_playing(self) -> bool:
        return bool(self._media.get("kind"))

    def video_state(self) -> dict[str, Any]:
        return dict(self._media)

    def media_report(self, m: dict[str, Any]) -> None:
        """The HUD's player says where it is (media.state) or that it was closed (media.closed)."""
        if m.get("type") == "media.closed":
            self._media = {}
            return
        if not self._media or int(m.get("seq") or 0) != self._media_seq:
            return
        for k in ("position", "duration"):
            try:
                self._media[k] = float(m.get(k) or 0)
            except (TypeError, ValueError):
                pass
        self._media["paused"] = bool(m.get("paused"))

    # --- confirmation, camera, misc ------------------------------------------------

    def show_confirm(self, title: Any, detail: Any = "") -> None:
        q = f"{title}. {detail}".strip(". ") if detail else str(title)
        self.bus.emit("confirm.request", {"id": "lviii", "question": q})

    def hide_confirm(self) -> None:
        self.bus.emit("confirm.closed", {"id": "lviii"})

    def start_camera_stream(self, *args: Any, **kwargs: Any) -> None:
        self.camera_open = True
        self.bus.emit("hud.media", {"kind": "camera", "open": True, "source": self._camera_label()})

    @staticmethod
    def _camera_label() -> str:
        try:
            from core import cameras

            return cameras.label(cameras.current())
        except Exception:
            return ""

    def select_camera(self, said: str) -> dict[str, Any] | None:
        """Switch to the camera the words name ("iphone", "macbook", a device's name);
        the live view moves to it if it is open. None: no camera of that name."""
        from core import cameras

        cam = cameras.find(said)
        if cam is None:
            return None
        cameras.use(cam)
        if self.camera_open:
            self.bus.emit("hud.media", {"kind": "camera", "open": True, "source": cameras.label(cam)})
        return cam

    def stop_camera_stream(self, *args: Any, **kwargs: Any) -> None:
        self.camera_open = False
        self.bus.emit("hud.media", {"kind": "camera", "open": False})
        try:  # let the camera go now, even if the HUD's stream of it is still connected
            from core import camera_feed

            camera_feed.close()
        except ImportError:
            pass

    def notify_phone_connected(self) -> None:
        self.bus.emit("phone.connected", {})
        self.bus.emit("log", {"text": "Phone connected."})

    def prompt_reconfig(self) -> None:
        from jarvis import compat

        self._win.refused_key = compat.legacy_setting("gemini_api_key")
        self._a.set_state("error", "Your Gemini API key was refused. Update it in config/api_keys.json.")

    def wait_for_api_key(self) -> None:
        return None

    def __getattr__(self, name: str) -> Any:
        # Any other window call (overlays, video, quiz...): accept it rather than crash the loop.
        if name.startswith("__"):
            raise AttributeError(name)

        def noop(*args: Any, **kwargs: Any) -> None:
            # Said once per name, at warning level: a window call with no HUD equivalent is a
            # feature from the old app that silently does nothing here.
            seen = self.__dict__.setdefault("_unported", set())
            if name not in seen:
                seen.add(name)
                log.warning("ui.%s called, but the HUD has no equivalent; it did nothing", name)

        return noop


def open_in_browser(url: str) -> None:
    """The user's default browser (macOS: `open`, which never reuses the HUD's own window)."""
    import subprocess
    import webbrowser

    if sys.platform == "darwin":
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(url, new=2)


def _outside_temp() -> float | None:
    """The temperature outside now, for the home widgets: the user's city, else Singapore."""
    try:
        from actions.weather_report import _remembered_city
        from core import cloud

        return float(cloud.forecast_days(_remembered_city() or "Singapore")["now"]["temp_c"])
    except Exception as exc:  # noqa: BLE001 — the rooms still show
        log.info("outside temperature: %s", exc)
        return None


def _install_ui_module() -> None:
    """The old main.py does ``from ui import JarvisUI`` (Qt). Give it the HUD one instead."""
    mod = types.ModuleType("ui")
    mod.JarvisUI = HudUI  # type: ignore[attr-defined]
    sys.modules["ui"] = mod


def _secret(field: dict[str, Any]) -> bool:
    return str(field.get("type", "")).lower() == "password"


class Panels:
    """Backs the HUD's ROUTINES and PLUGINS panels with the old routine engine and plugins."""

    def __init__(self, bus: Any, live: Any) -> None:
        self.bus, self.live = bus, live

    # --- the SETTINGS tab: wake word, push-to-talk, auto-start, proactive audio, brief ---

    def publish_prefs(self, note: str = "") -> None:
        from jarvis.core import autostart, window

        ui = getattr(self.live, "ui", None)
        prefs: dict[str, Any] = {"note": note, "window": window.WINDOW is not None}
        try:
            st = ui.wake_get_state() if ui is not None else {}
            prefs["wake"] = {"ready": bool(st.get("ready")), "enabled": bool(st.get("enabled")),
                             "awake": bool(st.get("awake", True))}
        except Exception:  # noqa: BLE001
            prefs["wake"] = {"ready": False, "enabled": False, "awake": True}
        try:
            from core.hotkey import chord_label
            from memory import config_manager as cm

            prefs["ptt"] = bool(cm.get_push_to_talk_enabled())
            prefs["ptt_key"] = chord_label()
            prefs["proactive"] = bool(cm.get_proactive_audio_enabled())
            prefs["brief"] = bool(cm.get_brief_enabled())
        except Exception as e:  # noqa: BLE001
            prefs["note"] = note or f"Settings could not be read: {e}"
        try:
            prefs["autostart"] = autostart.enabled()
        except Exception:  # noqa: BLE001
            prefs["autostart"] = False
        self.bus.emit("prefs", prefs)

    def pref(self, m: dict[str, Any]) -> None:
        from jarvis.core import autostart, window

        key, on = str(m.get("key") or ""), bool(m.get("value"))
        ui = getattr(self.live, "ui", None)
        note = ""
        try:
            if key == "wake" and ui is not None:
                st = ui.wake_get_state()
                if on and not st.get("ready"):
                    self.publish_prefs("Downloading the wake word model (one time)…")
                    ok, msg = ui.on_wake_install() if callable(ui.on_wake_install) else (False, "not available")
                    note = "Wake word downloaded and on." if ok else f"Download failed: {msg}"
                    if ok:
                        ui.on_wake_toggle(True)
                else:
                    ui.on_wake_toggle(on)
            elif key == "awake" and ui is not None:
                if bool(ui.wake_get_state().get("awake", True)) != on:
                    ui.on_wake_manual()
            elif key == "ptt" and ui is not None:
                from memory import config_manager as cm

                cm.save_push_to_talk_enabled(on)
                scope = ui.on_push_to_talk(on)
                note = f"Push-to-talk: {scope}." if on and scope else ""
            elif key == "proactive":
                from memory import config_manager as cm

                cm.save_proactive_audio_enabled(on)
                note = "Takes effect on the next connection."
            elif key == "brief":
                from core.routines import desktop as routines
                from memory import config_manager as cm

                cm.save_brief_enabled(on)
                routines.set_builtin_enabled("briefing", on)
            elif key == "autostart":
                autostart.set_enabled(on)
            elif key == "fullscreen":
                if not window.toggle_fullscreen():
                    note = "Full screen needs the JARVIS window (not a browser tab)."
        except Exception as e:  # noqa: BLE001
            note = f"Not changed: {e}"
        self.publish_prefs(note)

    # --- the VOICE tab: names, voice, microphone and speaker ------------------------

    def publish_voice(self, note: str = "", test: dict[str, Any] | None = None, refresh: bool = False) -> None:
        from core import audio_devices as ad
        from memory import config_manager as cm

        try:
            inputs, outputs = ad.list_devices("input", refresh=refresh), ad.list_devices("output", refresh=refresh)
        except Exception as e:  # noqa: BLE001
            inputs, outputs, note = [], [], note or f"Devices could not be listed: {e}"
        try:  # the old panel's OUTPUT VOLUME slider; None where the system won't say
            volume = ad.get_output_volume(cm.get_output_device())
        except Exception:  # noqa: BLE001
            volume = None
        self.bus.emit("voice", {
            "assistant_name": cm.get_assistant_name(), "user_name": cm.get_user_name(),
            "voice": cm.get_voice(), "voices": list(cm.AVAILABLE_VOICES),
            "language": cm.get_language(),
            "languages": [{"id": k, "label": v} for k, v in cm.LANGUAGES.items()],
            "input": cm.get_input_device(), "output": cm.get_output_device(),
            "inputs": [str(d) for d in inputs], "outputs": [str(d) for d in outputs],
            "volume": volume, "note": note, "test": test or None})

    def voice(self, m: dict[str, Any]) -> None:
        from core import audio_devices as ad
        from memory import config_manager as cm

        kind = m.get("type")
        ui = getattr(self.live, "ui", None)
        if kind == "voice.set":
            note, changed_voice, changed_dev = "Saved.", False, False
            if "assistant_name" in m or "user_name" in m:
                cm.save_assistant_config(str(m.get("assistant_name", cm.get_assistant_name())),
                                         str(m.get("user_name", cm.get_user_name())))
            if m.get("voice") and m["voice"] != cm.get_voice():
                cm.save_voice(str(m["voice"]))
                changed_voice = True
            if m.get("language") and m["language"] != cm.get_language():
                cm.save_language(str(m["language"]))
                changed_voice = True  # the language rule is baked into the session too
            if "input" in m and str(m["input"]) != cm.get_input_device():
                cm.save_input_device(str(m["input"]))
                changed_dev = True
            if "output" in m and str(m["output"]) != cm.get_output_device():
                cm.save_output_device(str(m["output"]))
                changed_dev = True
            if ui is not None and changed_voice:
                ui.on_voice_change()
                note = "Saved. Reconnecting with the new voice and language…"
            elif ui is not None and changed_dev:
                ui.on_audio_device_change()
                note = "Saved. Reopening the microphone and speaker…"
            self.publish_voice(note)
        elif kind == "voice.volume":
            try:
                value = max(0, min(100, int(m.get("value", 0))))
            except (TypeError, ValueError):
                value = None
            ok = value is not None and ad.set_output_volume(value, str(m.get("device") or cm.get_output_device()))
            self.publish_voice(f"Volume {value}%." if ok else "This computer didn't take the volume change.")
        elif kind == "voice.test":
            if m.get("what") == "output":
                device = str(m.get("device") if m.get("device") is not None else cm.get_output_device())
                play = getattr(self.live, "test_speaker", None)     # the replies' own way out
                where = play() if play and device == cm.get_output_device() else ""
                r = ({"ok": True, "verdict": f"Tone sent to {where}. Did you hear it?"} if where
                     else ad.play_tone(device))
                r.setdefault("verdict", "Did you hear a tone?")
                self.publish_voice(test={"what": "output", **r})
            else:
                self.publish_voice("Listening for 3 seconds — say something…")
                r = ad.measure_input(str(m.get("device") or cm.get_input_device()), 3.0)
                self.publish_voice(test={"what": "input", **r})
        else:
            self.publish_voice(refresh=bool(m.get("refresh")))

    # --- the ENGINE tab: Gemini Live or your own speech/model/voice stack ------------

    _SLOTS = (("stt", "stt"), ("llm", "llm"), ("tts", "tts"))

    def _services(self, kind: str) -> list[dict[str, Any]]:
        from memory import config_manager as cm
        from providers import registry
        from providers.base import Field

        out = []
        for decl in registry.discover(kind):
            entries = decl.get("catalog") or ({"id": decl["id"], "label": decl["label"],
                                               "note": decl.get("hint", ""), "local": None, "values": {}},)
            for e in entries:
                sid = f"{decl['id']}@{e['id']}" if decl.get("catalog") else decl["id"]
                stored = dict(registry.defaults(sid))
                stored.update(e.get("values") or {})
                stored.update(cm.get_provider_config(sid))
                fields = []
                for f in decl.get("needs", ()):
                    if not isinstance(f, Field):
                        continue
                    value = stored.get(f.key, f.default)
                    item = {"key": f.key, "label": f.label, "kind": f.kind, "choices": list(f.choices or ()),
                            "labels": list(f.labels or ()),
                            "required": bool(f.required), "hint": f.hint, "advanced": bool(f.advanced)}
                    if f.kind == "secret":
                        item["set"] = bool(str(value or "").strip())
                    else:
                        item["value"] = "" if value is None else str(value)
                    fields.append(item)
                out.append({"sid": sid, "label": str(e.get("label") or decl["label"]), "note": str(e.get("note") or ""),
                            "local": e.get("local"), "available": bool(decl.get("_available", True)),
                            "requires": list(decl.get("requires", ())), "install": str(decl.get("install") or ""),
                            "fields": fields})
        return out

    def publish_engine(self, note: str = "", test: dict[str, Any] | None = None) -> None:
        from memory import config_manager as cm

        try:
            services = {kind: self._services(kind) for kind, _ in self._SLOTS}
        except Exception as e:  # noqa: BLE001
            services, note = {"stt": [], "llm": [], "tts": []}, note or f"Providers could not be listed: {e}"
        self.bus.emit("engine", {
            "mode": cm.get_provider_mode(), "gemini_key": bool(cm.get_gemini_key()),
            "pipeline": dict(cm.get_pipeline()), "sidecar": cm.get_sidecar_provider(),
            "sidecar_first": cm.get_sidecar_first(), "sidecar_policy": cm.get_sidecar_policy(),
            "coding": cm.get_coding_provider(),
            "services": services, "note": note, "test": test})

    def _creds(self, given: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """The form's values per service; an empty secret keeps the stored one."""
        from memory import config_manager as cm
        from providers import registry
        from providers.base import Field

        out: dict[str, dict[str, Any]] = {}
        for sid, values in (given or {}).items():
            decl = registry.get_declaration(sid) or {}
            secrets = {f.key for f in decl.get("needs", ()) if isinstance(f, Field) and f.kind == "secret"}
            stored = cm.get_provider_config(sid)
            clean = {}
            for k, v in dict(values or {}).items():
                if k in secrets and not str(v or "").strip():
                    if stored.get(k):
                        continue
                clean[str(k)] = v
            entry = sid.partition("@")[2]
            if entry:
                clean.setdefault("catalog", entry)
            out[str(sid)] = clean
        return out

    def _fingerprint(self) -> str:
        import json

        from memory import config_manager as cm

        mode, pipe = cm.get_provider_mode(), dict(cm.get_pipeline())
        used = {sid: cm.get_provider_config(sid) for sid in pipe.values() if sid} if mode == "pipeline" else {}
        return json.dumps([mode, pipe, used, bool(cm.get_gemini_key())], sort_keys=True, default=str)

    def engine(self, m: dict[str, Any]) -> None:
        from memory import config_manager as cm
        from providers import registry

        from jarvis.engines import local

        kind = m.get("type")
        if kind == "engine.save":
            before = self._fingerprint()
            key = str(m.get("gemini_key") or "").strip()
            if key:
                cm.save_api_keys(key)
            cm.save_providers(mode=m.get("mode"), pipeline=m.get("pipeline"),
                              creds=self._creds(m.get("creds") or {}), sidecar=m.get("sidecar"),
                              sidecar_first=m.get("sidecar_first"), coding=m.get("coding"),
                              sidecar_policy=m.get("sidecar_policy"))
            try:
                registry.reset()
            except Exception:  # noqa: BLE001
                pass
            if local.current is not None:
                local.current.voice_moved()     # before the reconnect: the new model needs the old one's memory
            note = "Saved."
            ui = getattr(self.live, "ui", None)
            if self._fingerprint() != before and ui is not None:
                ui.on_audio_device_change()  # the old panel's way to rebuild the session
                note = "Saved. Reconnecting with the new engine…"
            self.publish_engine(note)
        elif kind == "engine.test":
            sid = str(m.get("sid") or "")
            values = dict(cm.get_provider_config(sid))
            values.update(self._creds({sid: m.get("values") or {}}).get(sid, {}))
            try:
                inst = registry.build(sid, values)
                if m.get("what") == "list":
                    if hasattr(inst, "models"):
                        items = [str(x) for x in inst.models()]
                    elif hasattr(inst, "voices"):
                        items = [str(v[0] if isinstance(v, (list, tuple)) else v) for v in inst.voices()]
                    else:
                        items = []
                    res = {"sid": sid, "ok": bool(items), "msg": f"{len(items)} available." if items else "None found.",
                           "items": items[:200]}
                else:
                    probe = getattr(inst, "probe", None)
                    ok, msg = probe() if probe else (True, "Nothing to check for this one.")
                    res = {"sid": sid, "ok": bool(ok), "msg": str(msg)}
            except Exception as e:  # noqa: BLE001
                res = {"sid": sid, "ok": False, "msg": f"{type(e).__name__}: {str(e)[:150]}"}
            self.publish_engine(test=res)
        elif kind == "engine.install":
            import subprocess
            import sys

            decl = registry.get_declaration(str(m.get("sid") or "")) or {}
            pkg = decl.get("install")
            if pkg:
                self.publish_engine(f"Installing {pkg}. This can take a minute…")
                r = subprocess.run([sys.executable, "-m", "pip", "install", pkg], capture_output=True, timeout=900)
                tail = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
                self.publish_engine(f"Installed {pkg}. Restart JARVIS to use it." if r.returncode == 0
                                    else f"Install failed: {tail[-1][:150] if tail else 'pip failed'}")
        else:
            self.publish_engine()

    # --- the PHONE tab: pair a phone with the dashboard (the old REMOTE CONTROL) ------

    def phone(self, m: dict[str, Any]) -> None:
        ui = getattr(self.live, "ui", None)
        if m.get("type") != "phone.pair":
            return
        got = ui.on_remote_clicked() if ui is not None and callable(ui.on_remote_clicked) else None
        if not got:
            self.bus.emit("phone", {"ready": False, "note": "The phone dashboard isn't running on this computer."})
            return
        url, key = str(got[0]), str(got[1])
        auto = str(got[2]) if len(got) > 2 and got[2] else ""
        manual = str(got[3]) if len(got) > 3 and got[3] else url
        bind_error = str(got[4]) if len(got) > 4 and got[4] else ""
        qr = ""
        try:
            import io

            import qrcode  # type: ignore[import-not-found]
            import qrcode.image.svg  # type: ignore[import-not-found]

            buf = io.BytesIO()
            qrcode.make(auto or url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2).save(buf)
            qr = buf.getvalue().decode("utf-8")
        except Exception as e:  # noqa: BLE001
            log.info("QR code unavailable: %s", e)
        self.bus.emit("phone", {"ready": True, "url": manual, "key": key, "qr": qr, "expires": time.time() + 600,
                                "note": bind_error, "connected": False})

    # --- memory (what JARVIS remembers) ---------------------------------------------

    def publish_memory(self, note: str = "") -> None:
        try:
            from memory.memory_manager import all_entries_for_ui

            rows = all_entries_for_ui()
        except Exception as e:  # noqa: BLE001
            rows, note = [], note or f"Memory could not be read: {e}"
        try:
            from memory.memory_sync import sync_dir

            shared = str(sync_dir() or "")
        except Exception:  # noqa: BLE001
            shared = ""
        self.bus.emit("memory", {"items": [{k: str(r.get(k) or "") for k in ("category", "key", "value", "updated")}
                                           for r in rows], "shared": shared, "note": note})

    def memory(self, m: dict[str, Any]) -> None:
        note = ""
        if m.get("type") == "memory.forget":
            from memory.memory_manager import forget

            note = forget(str(m.get("key") or ""), str(m.get("category") or "notes"))
        self.publish_memory(note)

    # --- background tasks (the TASKS tab) ------------------------------------------

    _ACTIVE = ("running", "waiting_quota", "queued", "scheduled")

    def publish_tasks(self, open_id: str = "") -> None:
        try:
            from core.tasks import desktop

            eng = desktop.engine()
            tasks = eng.list(12) if eng else []
        except Exception:  # noqa: BLE001
            eng, tasks = None, []
        active = [t for t in tasks if t.get("status") in self._ACTIVE]
        shown = active + [t for t in tasks if t not in active]
        items = []
        for t in shown:
            used, budget = t.get("used") or {}, t.get("budget") or {}
            item = {"id": t["id"], "title": str(t.get("title") or ""), "status": str(t.get("status") or ""),
                    "agent": str(t.get("agent") or ""), "created": float(t.get("created") or 0),
                    "minutes": round(float(used.get("seconds") or 0) / 60, 1),
                    "budget": int(budget.get("minutes") or 0),
                    "rounds": int(used.get("rounds") or 0), "active": t.get("status") in self._ACTIVE}
            if t["id"] == open_id:
                item["result"] = str(t.get("result") or "")[:4000]
                item["report"] = str(t.get("report") or "")
                item["error"] = str(t.get("error") or "")
                item["events"] = [str(e.get("text") or "") for e in (t.get("events") or [])[-14:]
                                  if e.get("kind") in ("progress", "tool", "note", "state", "finding")]
            items.append(item)
        self.bus.emit("tasks", {"ready": eng is not None, "items": items, "open": open_id})

    def task(self, m: dict[str, Any]) -> None:
        kind, tid = m.get("type"), str(m.get("id") or "")
        if kind == "task.cancel" and tid:
            try:
                from core.tasks import desktop

                eng = desktop.engine()
                if eng:
                    eng.cancel(tid)
            except Exception as e:  # noqa: BLE001
                log.info("task cancel failed: %s", e)
        self.publish_tasks(tid if kind == "task.open" else "")

    # --- routines --------------------------------------------------------------------

    def _routines(self) -> Any:
        from core.routines import desktop

        return desktop.engine()

    def publish_routines(self, note: str = "") -> None:
        eng = self._routines()
        if eng is None:
            self.bus.emit("routines", {"ready": False, "items": [], "quiet": "", "note": note})
            return
        items = []
        for r in eng.list():
            items.append({
                "id": r["id"], "name": r.get("name") or r.get("builtin") or "Routine",
                "enabled": bool(r.get("enabled")),
                "when": eng.describe(r), "kind": r.get("kind", ""), "system": bool(r.get("system")),
                "text": r.get("text", ""), "last_run": float(r.get("last_run") or 0), "runs": int(r.get("runs") or 0),
                "next": float(r.get("next_ts") or 0), "last_result": str(r.get("last_result") or "")[:200],
            })
        self.bus.emit("routines", {"ready": True, "items": items, "quiet": eng.quiet_hours(), "note": note})

    def routine(self, m: dict[str, Any]) -> None:
        eng = self._routines()
        kind, rid, note = m.get("type"), str(m.get("id", "")), ""
        try:
            if eng is None:
                note = "Routines start once JARVIS is connected."
            elif kind == "routine.toggle":
                eng.update(rid, enabled=bool(m.get("enabled")))
                if (eng.get(rid) or {}).get("builtin") == "briefing":
                    from core.routines import desktop

                    desktop.mirror_brief_switch(bool(m.get("enabled")))
            elif kind == "routine.run":
                note = str(eng.run_now(rid) or "Started.")
            elif kind == "routine.remove":
                eng.remove(rid)
            elif kind == "routines.quiet":
                note = str(eng.set_quiet_hours(str(m.get("between", "")).strip() or "off"))
        except Exception as exc:  # noqa: BLE001
            note = str(exc)
        self.publish_routines(note)

    # --- plugins ---------------------------------------------------------------------

    def _registry(self) -> Any:
        return getattr(self.live, "_plugin_registry", None)

    def publish_plugins(self, note: str = "", note_for: str = "") -> None:
        reg = self._registry()
        if reg is None:
            self.bus.emit("plugins", {"plugins": [], "errors": [], "ready": False})
            return
        from memory.config_manager import get_plugin_config, get_plugin_enabled

        forms: dict[str, dict[str, Any]] = {}
        for rec in reg._plugins.values():  # every valid plugin, enabled or not
            spec = rec.settings
            if not spec:
                continue
            ns = spec.get("namespace") or rec.name
            values = get_plugin_config(ns)
            fields = []
            for f in spec.get("fields", []):
                key = f.get("key")
                f2 = {k: v for k, v in f.items() if k in ("key", "label", "type", "placeholder", "default", "help")}
                if _secret(f):
                    f2["set"] = bool(values.get(key))  # never send a secret to the HUD
                else:
                    f2["value"] = values.get(key, f.get("default", ""))
                fields.append(f2)
            action = spec.get("action") or {}
            forms[rec.name] = {"namespace": ns, "title": spec.get("title") or rec.name, "fields": fields,
                               "action": action.get("label") if callable(action.get("run")) else None}
        out = []
        for item in reg.list_for_ui():
            name = item["name"]
            out.append({"id": name, "title": (forms.get(name) or {}).get("title") or name.replace("_", " ").title(),
                        "description": item.get("description", ""), "valid": item.get("valid", False),
                        "error": item.get("error", ""),
                        "enabled": bool(get_plugin_enabled(name)) if item.get("valid") else False,
                        "settings": forms.get(name), "note": note if note_for == name else ""})
        self.bus.emit("plugins", {"plugins": out, "errors": [], "ready": True})

    def _form(self, namespace: str) -> tuple[Any, dict[str, Any]] | tuple[None, None]:
        reg = self._registry()
        for rec in (reg._plugins.values() if reg else []):
            if rec.settings and (rec.settings.get("namespace") or rec.name) == namespace:
                return rec, rec.settings
        return None, None

    def _values(self, spec: dict[str, Any], namespace: str, given: dict[str, Any]) -> dict[str, Any]:
        """The form's values, keeping a stored secret when its field was left empty."""
        from memory.config_manager import get_plugin_config

        stored = get_plugin_config(namespace)
        out = dict(stored)
        for f in spec.get("fields", []):
            key = f.get("key")
            if key not in given:
                continue
            value = given[key]
            if _secret(f) and not str(value or "").strip():
                continue
            out[key] = value
        return out

    def plugin(self, m: dict[str, Any]) -> None:
        kind, note, who = m.get("type"), "", str(m.get("id", ""))
        try:
            from memory.config_manager import save_plugin_config, save_plugin_enabled

            if kind == "plugin.enable":
                save_plugin_enabled(who, bool(m.get("enabled", True)))
                note = "Saved. Takes effect from the next conversation."
            elif kind in ("plugin.config", "plugin.test"):
                ns = str(m.get("namespace", ""))
                rec, spec = self._form(ns)
                if spec is None:
                    raise ValueError("no settings form for that plugin")
                who = rec.name
                values = self._values(spec, ns, dict(m.get("values") or {}))
                if kind == "plugin.config":
                    save_plugin_config(ns, values)
                    note = "Saved."
                else:
                    note = str((spec.get("action") or {}).get("run")(values) or "Done.")
        except Exception as exc:  # noqa: BLE001
            note = f"Failed: {exc}"
        self.publish_plugins(note, who)


class LegacyEngine(Engine):
    """Runs the old voice loop on its own thread and event loop."""

    owns_plugins = True

    def __init__(self, assistant: Any) -> None:
        super().__init__(assistant)
        self.ui = HudUI(assistant)
        self.live: Any = None
        self._thread: threading.Thread | None = None
        self._done = asyncio.Event()
        self._clip = ""
        assistant.bus.on("confirm.answer", self._confirm)

    async def run(self) -> None:
        from jarvis import compat

        if not compat.activate():
            self.a.set_state("error", "The lviii/ folder is missing.")
            return
        if not compat.legacy_setting("gemini_api_key"):
            # First run: wait for a key from SETUP > ENGINE (or the file) instead of giving up.
            self.a.set_state("error", "Add your Gemini key in SETUP › ENGINE to start.")
            while not compat.legacy_setting("gemini_api_key"):
                await asyncio.sleep(2)
        _install_ui_module()
        loop = asyncio.get_running_loop()
        from jarvis.core import window

        window.on_file = self.ui.load_file  # a file dropped on the HUD window

        def runner() -> None:
            try:
                import jarvis_live  # the old main.py

                self.live = jarvis_live.JarvisLive(self.ui)
                asyncio.run(self.live.run())
            except Exception as exc:  # noqa: BLE001
                log.exception("the LVIII voice loop stopped")
                loop.call_soon_threadsafe(self.a.set_state, "error", f"Voice loop stopped: {exc}")
            finally:
                with contextlib.suppress(RuntimeError):     # JARVIS has closed meanwhile
                    loop.call_soon_threadsafe(self._done.set)

        self.a.set_state("initialising")
        self._thread = threading.Thread(target=runner, name="lviii-live", daemon=True)
        self._thread.start()
        if self.a.settings.get("clipboard_actions", True):
            threading.Thread(target=self._watch_clipboard, name="clipboard", daemon=True).start()
        await self._done.wait()

    # --- clipboard: offer quick actions when text is copied (the old CLIPBOARD panel) ---

    CLIP_ACTIONS = {"translate": "Translate this text to English: {text}", "summarise": "Summarise this: {text}",
                    "explain": "Explain this: {text}", "fix": "Fix grammar and spelling: {text}"}

    def _watch_clipboard(self) -> None:
        try:
            import pyperclip  # type: ignore[import-not-found]
        except Exception:  # noqa: BLE001
            return
        last = None
        while not self._done.is_set():
            try:
                text = (pyperclip.paste() or "").strip()
            except Exception:  # noqa: BLE001
                return
            if last is None:
                last = text  # what was already on the clipboard at start is not news
            elif text != last:
                last = text
                if len(text) >= 10:
                    self._clip = text
                    self.bus.emit("clipboard", {"preview": " ".join(text.split())[:160], "chars": len(text)})
            time.sleep(1.0)

    def _clipboard_action(self, m: dict[str, Any]) -> None:
        fmt = self.CLIP_ACTIONS.get(str(m.get("action") or ""))
        if fmt and self._clip:
            text = self._clip[:8000]
            threading.Thread(target=self.ui.on_text_command, args=(fmt.format(text=text),), daemon=True).start()
        self.bus.emit("clipboard", {"preview": "", "chars": 0})

    def _confirm(self, m: dict[str, Any]) -> None:
        if str(m.get("id")) != "lviii":
            return
        try:
            from core import confirm

            threading.Thread(target=confirm.resolve, args=(bool(m.get("yes")),), daemon=True).start()
        except Exception as exc:  # noqa: BLE001
            log.warning("confirm failed: %s", exc)

    def say(self, text: str) -> None:
        self.ui.request_say(text)

    def _home_change(self, m: dict[str, Any]) -> None:
        """A tap on a home widget's control: the same change the voice tool makes."""
        reg = getattr(self.live, "_plugin_registry", None)
        if reg is None or not reg.has("chu_lai"):
            return
        args: dict[str, Any] = {"action": "change"}
        for k in ("room", "kind", "device"):
            if m.get(k):
                args[k] = str(m[k])
        if isinstance(m.get("power"), bool):
            args["power"] = m["power"]
        if isinstance(m.get("target"), (int, float)) and not isinstance(m.get("target"), bool):
            args["target"] = m["target"]
        if len(args) == 1 + sum(1 for k in ("room", "kind", "device") if k in args):
            return
        try:
            reg.run("chu_lai", args, player=self.ui, session_memory=None)
        except Exception as exc:  # noqa: BLE001
            log.warning("home change failed: %s", exc)

    async def handle(self, m: dict[str, Any]) -> None:
        kind = str(m.get("type", ""))
        ui = self.ui
        panels = Panels(self.bus, self.live)
        if kind == "routines.refresh":
            await asyncio.to_thread(panels.publish_routines)
            return
        if kind.startswith("routine"):
            await asyncio.to_thread(panels.routine, m)
            return
        if kind in ("engine.refresh", "engine.save", "engine.test", "engine.install"):
            await asyncio.to_thread(panels.engine, m)
            return
        if kind == "clipboard.action":
            self._clipboard_action(m)
            return
        if kind == "phone.pair":
            await asyncio.to_thread(panels.phone, m)
            return
        if kind in ("voice.refresh", "voice.set", "voice.test", "voice.volume"):
            await asyncio.to_thread(panels.voice, m)
            return
        if kind in ("prefs.refresh", "pref.set"):
            if kind == "pref.set":
                await asyncio.to_thread(panels.pref, m)
            else:
                await asyncio.to_thread(panels.publish_prefs)
            return
        if kind in ("memory.refresh", "memory.forget"):
            await asyncio.to_thread(panels.memory, m)
            return
        if kind in ("tasks.refresh", "task.open", "task.cancel"):
            await asyncio.to_thread(panels.task, m)
            return
        if kind == "plugins.refresh":
            await asyncio.to_thread(panels.publish_plugins)
            return
        if kind in ("plugin.enable", "plugin.config", "plugin.test"):
            await asyncio.to_thread(panels.plugin, m)
            return
        if kind in ("quiz.answer", "quiz.next", "quiz.close"):
            await asyncio.to_thread(ui.quiz_command, m)
            return
        if kind == "claude.cancel":
            mod = sys.modules.get("actions.ask_claude")
            if mod is not None:
                await asyncio.to_thread(mod.cancel)
            return
        if kind in ("hermes.cancel", "hermes.approve"):
            mod = sys.modules.get("actions.ask_hermes")
            if mod is not None and kind == "hermes.cancel":
                await asyncio.to_thread(mod.cancel)
            elif mod is not None:
                await asyncio.to_thread(mod.answer, m.get("yes") is True)
            return
        if kind == "file.pick":
            from jarvis.core import window

            path = await asyncio.to_thread(window.pick, bool(m.get("folder")))
            if path:
                ui.load_file(path)
            elif window.WINDOW is None:
                self.bus.emit("file", {"name": "", "kind": "", "detail": "",
                                       "hint": "Choosing files needs the JARVIS window (not a browser tab)."})
            return
        if kind == "file.clear":
            ui.clear_file()
            return
        if kind in ("media.state", "media.closed"):
            ui.media_report(m)
            return
        if kind == "camera.select":  # the camera card's camera list
            cam = await asyncio.to_thread(ui.select_camera, str(m.get("name", "")))
            if cam is None:
                ui.bus.emit("log", {"text": f"No camera called {m.get('name', '')!r} is connected."})
            return
        if kind == "camera.toggle":  # the camera card's close button
            if getattr(ui, "camera_open", False):
                ui.stop_camera_stream()
            else:
                ui.start_camera_stream()
            return
        if kind == "home.change":
            await asyncio.to_thread(self._home_change, m)
            return
        if kind == "hud.shown":
            ui.hud_shown(m)
            return
        if kind == "board.closed":
            ui.board_closed(m)
            return
        if kind == "hud.open":
            await asyncio.to_thread(ui.hud_open, m)
            return
        if kind == "hud.collapse":
            ui.collapse_card({"id": str(m.get("id") or "")})
            return
        if kind == "input.text":
            text = str(m.get("text", "")).strip()
            if text:
                ui.on_text_command(text)
        elif kind == "interrupt":
            ui.on_interrupt()
        elif kind == "ptt.down":
            ui.ptt_hold(True)
        elif kind == "ptt.up":
            ui.ptt_hold(False)
        elif kind in ("wake", "sleep"):
            awake = bool(ui.wake_get_state().get("awake", True)) if callable(ui.wake_get_state) else True
            if (kind == "wake") != awake:
                ui.on_wake_manual()
        elif kind == "settings.changed":
            keys = set(m.get("keys", []))
            if keys & {"voice_name", "language"}:
                ui.on_voice_change()
            if keys & {"input_device", "output_device"}:
                ui.on_audio_device_change()

    async def stop(self) -> None:
        live = self.live
        if live is not None:
            await asyncio.to_thread(live.finish)


__all__ = ["HudUI", "LegacyEngine"]
