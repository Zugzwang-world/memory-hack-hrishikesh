"""MemorySystem: the one object memory.py hands to server.py.

Every public method here takes one lock (the server is threaded, the engine is not), never raises out of
add_message (a failed message is not resent, M1), and opens the model request scope itself because
server.py opens none (WAVE1_REPORT section 10).
"""
from __future__ import annotations

import os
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

SYSTEM_RESOLVE = """The user asked the assistant to forget something. Their request: "{request}" (about: {about}).
Below are stored items grouped by message. Pick EVERY item connected to that thing by topic, people, place, money or date: the thing itself, and anything built from it or about it (payments, deposits, balances, totals, orders, reminders, calendar events, emails, replies that repeat it). Do NOT pick items about other things, even if they share a name or a word.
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
        facts, spans = self.store.search(toks, 16, 16)
        # the forget request's own message never counts as a candidate to keep: it is removed below
        own_spans = [s["id"] for s in self.store.spans_of_message(mid)]
        request_text = " ".join(s["text"] for s in self.store.spans_of_message(mid) if s["speaker"] == "user")
        cand_spans = [s for s in spans if s["msg_id"] != mid]
        cand_facts = [f for f in facts if f["source_msg"] != mid]
        chosen_spans: List[int] = []
        chosen_facts: List[int] = []
        if cand_spans or cand_facts:
            # show each candidate message whole (its other turns give the context), then the candidate rows
            msg_ids = list(dict.fromkeys([s["msg_id"] for s in cand_spans] + [f["source_msg"] for f in cand_facts]))[:12]
            lines: List[str] = []
            cand_span_ids = {s["id"] for s in cand_spans}
            for m in msg_ids:
                for sp in self.store.spans_of_message(m):
                    lines.append(f"S{sp['id']} ({m}, {sp['speaker']}): {clip(sp['text'], 170)}")
                    cand_span_ids.add(sp["id"])
            lines += [f"F{f['id']} ({f['source_msg']}): {clip(fact_text(f), 170)}" for f in cand_facts[:10]]
            cand_spans = [{"id": i} for i in cand_span_ids]
            sysmsg = SYSTEM_RESOLVE.replace("{request}", clip(request_text, 300)).replace("{about}", about or "the thing he mentioned")
            msgs = [{"role": "system", "content": sysmsg}, {"role": "user", "content": "\n".join(lines)}]
            while llm.estimate_tokens(msgs) > 6500 and len(lines) > 4:
                lines = lines[:-2]
                msgs[1] = {"role": "user", "content": "\n".join(lines)}
            ids: Optional[List[str]] = None
            try:
                out = llm.json_call(msgs, max_tokens=300, temperature=0.0, tag="forget")
                if isinstance(out, dict):
                    ids = [str(x) for x in (out.get("ids") or [])]
            except llm.LLMError:
                ids = None
            if ids is None:
                # H1 beats H2 when the model is unavailable: delete every strong keyword candidate
                ids = [f"S{s['id']}" for s in cand_spans[:6]] + [f"F{f['id']}" for f in cand_facts[:6]]
            allowed_s = {s["id"] for s in cand_spans}
            allowed_f = {f["id"] for f in cand_facts}
            for i in ids:                                            # only ids we offered are honoured
                kind, num = i[:1], i[1:]
                if not num.isdigit():
                    continue
                if kind == "S" and int(num) in allowed_s:
                    chosen_spans.append(int(num))
                elif kind == "F" and int(num) in allowed_f:
                    chosen_facts.append(int(num))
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
                if os.environ.get("ACT_IMPL") == "act":    # only for head-to-head tests of the second implementation
                    from . import act as act_mod
                else:
                    from . import agent as act_mod          # D7: the /act agent (memcore/agent.py)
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
        """D5/D9: the proof of work, as counts, ids and timestamps. The `line` is playful and content-free:
        it never says what was forgotten and never characterises it."""
        with self.lock:
            receipts = []
            for t in self.store.tombstones():
                t = dict(t)
                t["line"] = (f"Poof. {t['spans_removed']} raw lines, {t['facts_removed']} facts "
                             f"({t['derived_removed']} built from them), {t['index_entries_removed']} index entries "
                             f"and {t['people_removed']} people-table rows are gone, and {t['terms_blocked']} "
                             f"fingerprints now stand guard so it can't sneak back into an answer or a message.")
                receipts.append(t)
            return {"receipts": receipts, "dropped_instructions": self.store.drops()}
