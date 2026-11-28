"""Your memory system: a thin wrapper. The memory logic lives in the memcore/ package (see notes/ENGINE.md).

The server loads this class and calls these four methods. Every model call goes through engine/llm.py,
which uses OPENAI_BASE_URL / OPENAI_API_KEY / MODEL from the environment and refuses any model other than
deepseek/deepseek-v4.1-flash (RULES.md section 5).
"""
from __future__ import annotations

from typing import Any, Dict

from memcore.system import MemorySystem as _Engine


class MemorySystem:
    def __init__(self) -> None:
        self._e = _Engine()

    def reset(self) -> None:
        """Wipe everything. Called once before a run starts (also restarts the run clock)."""
        self._e.reset()

    def add_message(self, message: Dict[str, Any]) -> None:
        """ONE message arrives. Raw text is stored and indexed first; a failed extraction never loses it."""
        self._e.add_message(message)

    def answer(self, question: str) -> Dict[str, Any]:
        """{"answer", "evidence": [{"message_id", "text"}], "trace": [...]}, from stored rows only."""
        return self._e.answer(question)

    def act(self, request: str, world: Dict[str, Any]) -> Dict[str, Any]:
        """Carry out `request` with the mock world's tools: {"reply", "trace"}."""
        return self._e.act(request, world)

    # read-only views for the interface routes in server.py (D9)
    def ui_state(self) -> Dict[str, Any]:
        return self._e.ui_state()

    def ui_items(self):
        return self._e.ui_items()

    def ui_history(self, subject: str):
        return self._e.ui_history(subject)

    def ui_forgotten(self):
        return self._e.ui_forgotten()
