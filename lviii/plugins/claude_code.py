"""
Claude Code as JARVIS's coding agents (multi-agent mode).

New code for the JARVIS rebuild, not from Mark LVII. The voice model writes a coding brief
from what the user said and proposes it here; the HUD shows it as an agent card waiting
for the user's OK. Nothing runs until the user says "go ahead" (action="approve") or taps
GO AHEAD. Each approved agent is a Claude Code session in its own git worktree, see
jarvis/agents/manager.py.
"""

from __future__ import annotations

PLUGIN = {
    "name": "claude_code",
    "description": (
        "Hand coding work to Claude Code, which runs as separate coding agents on this computer, "
        "several at once, and shows their progress on the HUD in multi-agent mode. Use it whenever "
        "the user asks to build, change, fix, refactor or test code in one of their projects "
        "(including JARVIS itself), or asks how the agents are doing. "
        "action='start': write a complete coding brief from the user's words (goal, where in the "
        "project, what done looks like; plain sentences) in 'brief', a two or three word 'title', and "
        "'project' if the user named one (folder name; empty means JARVIS). It does NOT run yet: read the "
        "brief back in one sentence and ask the user to say 'go ahead'. "
        "action='approve' only after the user agrees (id of the agent, or 'all'). "
        "action='cancel' stops or drops one (id). action='status' says how each agent is doing. "
        "action='show' / 'hide' opens or closes the multi-agent view. "
        "Never approve on the user's behalf."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "start | approve | cancel | status | show | hide"},
            "brief": {"type": "STRING", "description": "start: the full coding brief for Claude Code"},
            "title": {"type": "STRING", "description": "start: two or three words naming the job"},
            "project": {"type": "STRING", "description": "start: the project folder name, if the user named one"},
            "id": {"type": "STRING", "description": "approve / cancel: agent id like A-03, a title word, or 'all'"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Coding agents (Claude Code) with a live HUD.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    from jarvis.agents import get_manager

    m = get_manager()
    if m is None:
        return "The coding agents aren't available in this mode."
    p = parameters or {}
    action = str(p.get("action") or "status").strip().lower()
    try:
        if action == "start":
            if not m.claude_bin():
                return "Claude Code isn't installed on this computer, so I can't start a coding agent."
            a = m.propose(str(p.get("brief") or ""), str(p.get("title") or ""), str(p.get("project") or ""))
            return (f"Proposed {a.id} ({a.title.title()}) in {a.repo.title()}, on branch {a.branch}. "
                    "It is waiting on the HUD. Read the brief back in one sentence and ask the user to say "
                    "'go ahead'; do not approve it yourself.")
        if action == "approve":
            started = m.approve(str(p.get("id") or ""))
            if not started:
                return "There was no brief waiting for approval with that id."
            running = len(m.running())
            names = ", ".join(f"{a.id} {a.title.title()}" for a in started)
            return f"Started {names}. {running} agent(s) working now; I'll say when each one finishes."
        if action == "cancel":
            a = m.cancel(str(p.get("id") or ""))
            return f"Stopped {a.id} {a.title.title()}." if a else "No agent with that id."
        if action == "show":
            m.show(True)
            return "Multi-agent view is open.\n" + m.summary()
        if action == "hide":
            m.show(False)
            return "Multi-agent view closed."
        return m.summary()
    except Exception as e:  # noqa: BLE001
        return f"The coding agent step failed: {e}"
