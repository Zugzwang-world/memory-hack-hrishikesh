"""MemorySystem: the one object memory.py hands to server.py.

Every public method here takes one lock (the server is threaded, the engine is not), never raises out of
add_message (a failed message is not resent, M1), and opens the model request scope itself because
server.py opens none (WAVE1_REPORT section 10).
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

from engine import llm

from . import answer as answer_mod
from . import extract, guard
from .clock import RunClock
from .store import Store, fact_text
from .textutil import clip, content_tokens, content_tokens as _ct
from .textutil import phrase_grams, tokens

TRIVIAL_CHARS = 40          # chat messages with fewer user characters than this are "low importance"

SYSTEM_RESOLVE = """The user asked the assistant to forget something: {about}.
Below are stored items. Pick EVERY item that is about that thing or was built from it (the thing itself, anything derived from it such as totals, payments, orders, reminders, plans, and replies that repeat it). Do NOT pick items about other things, even if they share a name or a word.
Reply JSON only: {"ids":["S3","F7"]}"""


class MemorySystem:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.store = Store()
        self.clock = RunClock()
        self.now_ts = ""
        self.last_error = ""
        self.act_agent = None          # set lazily; see act()

    # ------------------------------------------------------------------- reset
    def reset(self) -> None:
        with self.lock:
            self.store.reset()
            self.clock = RunClock()
            self.now_ts = ""
            self.last_error = ""

    # ----------------------------------------------------------------- message
    def add_message(self, message: Dict[str, Any]) -> None:
        """Store the raw message first, then extract. Never raises (M1)."""
        t0 = time.monotonic()
        with self.lock:
            try:
                self._add_message(message)
            except Exception as e:  # noqa: BLE001 - the message stays stored; the server still answers ok
                self.last_error = type(e).__name__
            finally:
                self.clock.add_ingest(time.monotonic() - t0)

    def _add_message(self, message: Dict[str, Any]) -> None:
        if not isinstance(message, dict):
            return
        ts = str(message.get("ts", ""))
        if ts:
            self.now_ts = ts
        mtype = message.get("type")
        if mtype == "event":
            with self.store.tx():
                extract.ingest_event(self.store, message)
            return
        # chat (or anything else with turns): raw spans first, inside one transaction
        with self.store.tx():
            spans = extract.store_chat_spans(self.store, message)
        user_text = " ".join(s["text"] for s in spans if s["role"] == "user" and s["typed"])
        if not user_text.strip():
            return
        if self.clock.skip_all_optional() or (len(user_text) < TRIVIAL_CHARS and self.clock.skip_low_importance()):
            self.clock.skipped_extractions += 1
            return
        with llm.request_scope("message"):
            msgs = extract.build_extract_messages(self.store, message, spans)
            try:
                data = llm.json_call(msgs, max_tokens=900, temperature=0.0, tag="extract")
            except llm.LLMError:
                return                                              # raw text is stored and searchable (M1)
            if not isinstance(data, dict):
                return
            with self.store.tx():
                applied = extract.apply_extraction(self.store, message, spans, data)
            for req in applied["forget"]:
                self._forget(req, message)

    # ------------------------------------------------------------------ forget
    def _forget(self, req: Dict[str, Any], message: Dict[str, Any]) -> Optional[Dict[str, int]]:
        """D5. The request text itself is never kept: its own span is deleted with the rest (content-free
        tombstone only). One model call resolves which stored items belong to the thing (D8)."""
        about = clip(str(req.get("about", "")), 120)
        kws = [str(k) for k in (req.get("keywords") or [])][:8]
        toks = content_tokens(" ".join(kws) + " " + about)
        mid, ts = str(message.get("id", "")), str(message.get("ts", ""))
        facts, spans = self.store.search(toks, 12, 12)
        # the forget request's own message never counts as a candidate to keep: it is removed below
        own_spans = [s["id"] for s in self.store.spans_of_message(mid)]
        cand_spans = [s for s in spans if s["msg_id"] != mid]
        cand_facts = [f for f in facts if f["source_msg"] != mid]
        chosen_spans: List[int] = []
        chosen_facts: List[int] = []
        if cand_spans or cand_facts:
            lines = [f"S{s['id']}: {clip(s['text'], 200)}" for s in cand_spans] + \
                    [f"F{f['id']}: {clip(fact_text(f), 200)}" for f in cand_facts]
            msgs = [{"role": "system", "content": SYSTEM_RESOLVE.replace("{about}", about or "the thing he mentioned")},
                    {"role": "user", "content": "\n".join(lines)}]
            ids: Optional[List[str]] = None
            try:
                out = llm.json_call(msgs, max_tokens=200, temperature=0.0, tag="forget")
                if isinstance(out, dict):
                    ids = [str(x) for x in (out.get("ids") or [])]
            except llm.LLMError:
                ids = None
            if ids is None:
                # H1 beats H2 when the model is unavailable: delete every strong keyword candidate
                ids = [f"S{s['id']}" for s in cand_spans[:6]] + [f"F{f['id']}" for f in cand_facts[:6]]
            for i in ids:
                kind, num = i[:1], i[1:]
                if num.isdigit():
                    (chosen_spans if kind == "S" else chosen_facts).append(int(num)) if kind in "SF" else None
        # the request message itself: every span of it is removed (it names the thing)
        chosen_spans += own_spans
        return self.store.forget(chosen_spans, chosen_facts, ts, mid)

    # ------------------------------------------------------------------ answer
    def answer(self, question: str) -> Dict[str, Any]:
        with self.lock:
            try:
                with llm.request_scope("answer"):
                    out = answer_mod.answer(self.store, question, self.now_ts)
            except Exception as e:  # noqa: BLE001
                out = {"answer": answer_mod._abstain(question or ""), "evidence": [],
                       "trace": [{"step": "error", "kind": type(e).__name__}]}
            # last line of defence (H1): nothing forgotten leaves, whatever path produced it
            if not (guard.is_clean(self.store, out.get("answer", "")) and
                    guard.object_is_clean(self.store, out.get("evidence", [])) and
                    guard.object_is_clean(self.store, out.get("trace", []))):
                out = {"answer": answer_mod._abstain(question or ""), "evidence": [],
                       "trace": [{"step": "guard", "blocked": True}]}
            return out

    # --------------------------------------------------------------------- act
    def act(self, request: str, world: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            try:
                from . import act as act_mod
            except ImportError:
                return {"reply": "I can't do that one yet.", "trace": []}
            try:
                with llm.request_scope("act"):
                    return act_mod.run(self.store, request, world, self.now_ts)
            except Exception as e:  # noqa: BLE001
                return {"reply": "Sorry, something went wrong on my side, so I didn't change anything.",
                        "trace": [{"tool": "-", "ok": False, "result_summary": type(e).__name__}]}

    # ---------------------------------------------------------------- UI views
    def ui_state(self) -> Dict[str, Any]:
        with self.lock:
            return {"now": self.now_ts, "counts": self.store.counts(), "clock": self.clock.snapshot(),
                    "last_error": self.last_error}

    def ui_items(self) -> List[Dict[str, Any]]:
        with self.lock:
            return self.store.items()

    def ui_history(self, subject: str) -> List[Dict[str, Any]]:
        with self.lock:
            return self.store.history_for(subject)

    def ui_forgotten(self) -> Dict[str, Any]:
        with self.lock:
            return {"receipts": self.store.tombstones(), "dropped_instructions": self.store.drops()}
