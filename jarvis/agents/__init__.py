"""Coding agents (Claude Code sessions) that JARVIS runs and shows in multi-agent mode."""

from .manager import AgentManager, get_manager, set_manager
from .state import AgentState

__all__ = ["AgentManager", "AgentState", "get_manager", "set_manager"]
