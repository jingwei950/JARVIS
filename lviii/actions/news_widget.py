# actions/news_widget.py
# The news and web-result widgets on the HUD, by voice: open one up into the full article
# ("tell me more about the second one"), or open its page in the browser ("open it").
#
# The HUD side (which widgets are up, the article reader, the browser) lives in the new
# HUD's bridge, jarvis/engine/lviii.py; this file is only the tool the model calls.

from __future__ import annotations

from core import outcome

ARTICLE_CHARS = 6000


def _describe(cards: list[dict]) -> str:
    return "; ".join(f"{i}. {c.get('title') or c.get('body') or c.get('label')}" for i, c in enumerate(cards, 1))


# Names small local models use instead of `which` (gemma4 sent {'id': '3'}).
_WHICH_ALIASES = ("which", "id", "index", "number", "n", "widget", "item", "card", "story",
                  "article", "headline", "title", "query", "target", "position")


def which_of(params: dict) -> str:
    for key in _WHICH_ALIASES:
        v = params.get(key)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def news_widget(parameters: dict, player=None) -> str:
    params = parameters or {}
    action = str(params.get("action") or "expand").lower().strip()
    which = which_of(params)
    if player is None or not hasattr(player, "find_card") or type(player).__name__ != "HudUI":
        return outcome.failed("news_widget", "there is no HUD with widgets to point at")

    if action in ("dismiss", "dismiss_all", "clear", "clear_all", "close_all", "hide"):
        n = player.clear_cards()
        if not n:
            return outcome.done("news_widget", note="nothing was on screen; say so in a few words")
        return outcome.done("news_widget", dismissed=n,
                            note="every widget is off the screen; acknowledge in a few words only")

    card, cards = player.find_card(which)
    if not cards:
        return outcome.failed("news_widget", "no news or web-result widgets are on screen right now",
                              hint="search for it with web_search instead")
    if card is None:
        return outcome.ask("news_widget", "Which one, sir?",
                           on_screen=_describe(cards), said=which or "(nothing)")

    title = card.get("title") or card.get("label") or "the story"
    if action in ("open", "browser", "open_in_browser"):
        url = player.open_card(card)
        if not url:
            return outcome.failed("news_widget", "that widget has no web address", story=title)
        return outcome.done("news_widget", story=title, opened=url,
                            note="it is open in the default web browser")

    if action in ("close", "collapse", "shrink"):
        player.collapse_card(card)
        return outcome.done("news_widget", story=title, note="the focus view is closed and the widget is back on the board")

    art = player.expand_card(card)
    paras = art.get("paragraphs") or []
    text = "\n\n".join(p.removeprefix("## ") for p in paras)[:ARTICLE_CHARS]
    head = f"{art.get('title') or title}\n{art.get('source') or ''} {art.get('published') or ''}".strip()
    facts = {"story": title, "note": "the full article is now open in a focus view in the middle of the screen; tell the user "
             "about it in a few spoken sentences, and they can say 'open it' to read it in the browser"}
    if art.get("via"):
        facts["read_from"] = art.get("source") or "another outlet"
        if art.get("summary"):
            facts["read_from"] = "a web search summary"
            facts["note"] += (f"; {art['via']}'s own page and other outlets couldn't be read, so this is a "
                              "summary from a web search: mention that in a few words")
        elif art.get("related"):
            facts["note"] += (f"; {art['via']}'s own page couldn't be read and no outlet carried the same "
                              f"report, so this is related coverage from {facts['read_from']}: say so in a few words")
        else:
            facts["note"] += (f"; {art['via']}'s own page couldn't be read, so this is the same story as "
                              f"{facts['read_from']} reported it: mention that in a few words")
    if art.get("error"):
        facts["problem"] = art["error"]
        facts["note"] = ("only the headline and summary could be shown: neither its own page nor another outlet's "
                         "gave the text; say so briefly and offer to open it in the browser")
    return outcome.done("news_widget", **facts) + "\n" + outcome.untrusted("web", f"{head}\n\n{text}")


TOOL = {
    "name": "news_widget",
    "description": (
        "Works with the news and web-result widgets showing on the HUD (numbered NEWS // 01, 02 … or "
        "WEB // 01 …, in the order the results were listed). Use it whenever the user refers to one of "
        "them — 'tell me more about the second one', 'what's the Nvidia story about', 'expand that', "
        "'open it', 'open the third one in the browser' — after a news search AND after a web or "
        "research search. Always call it rather than answering from search text you already have: the "
        "numbers on screen differ from the search text's numbering, and it shows the article. "
        "action 'expand' (default) opens that widget in a focus view over the HUD with the full article and returns its text "
        "so you can tell the user about it; 'open' opens the article in the user's default web browser; "
        "'close' closes that focus view ('close it', 'go back') and shrinks the widget back; "
        "'dismiss' takes EVERY widget off the screen at once (news, web results, weather and the rest), "
        "for 'dismiss the widgets', 'dismiss what's on the screen', 'clear the screen', 'get rid of these', "
        "in any language: call it at once and reply in a few words. which:  the number ('2'), an ordinal ('second', "
        "'last'), words from its headline, or empty for the one just discussed."
    ),
    "brief": ("Expand, open, close or dismiss the NEWS // and WEB // widgets already on screen. "
              "Use it for 'expand the third widget', 'tell me more about that article', 'open it': "
              "never search again for those. action: expand (default), open, close, dismiss. "
              "which: the widget number, e.g. '3'."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "expand | open | close | dismiss"},
            "which": {"type": "STRING",
                      "description": "Which widget: '2', 'second', 'last', words from the headline, or empty for the one just discussed"},
        },
    },
    "handler": news_widget,
}
