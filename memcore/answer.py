"""Question -> {"answer", "evidence", "trace"} (D3, D4, H5, H6, H7, N2).

Steps, in plain words:
  1. CODE finds rows: people table, full-text search over facts and raw spans, history of each key,
     and (for "what's pending / important" questions) the top planned items (D1).
  2. CODE computes dates against "now" (days until, weekday) and counts, so the model never does date maths (D4).
  3. If the store has nothing on the thing asked: a light "I don't know", no model call (D3, H5).
  4. ONE model call writes the answer from those rows. A second call only if the model says the rows were
     thin, with a wider search (D3).
  5. Evidence = the rows the answer rests on, each with its real message_id and a short quote.
  6. The output guard drops any sentence containing a forgotten term, or abstains (D5, H1).
"""
from __future__ import annotations

import datetime as dt
import re
import zlib
from typing import Any, Dict, List, Optional, Tuple

from engine import llm

from . import guard
from .extract import parse_ts
from .store import Store, fact_text
from .textutil import clip, content_tokens, norm_key, tokens

# D3: the "I don't know" is light and human, in its own words. No person's name, no quote (his call, later).
ABSTAIN_LINES = [
    "Honestly? I don't know that one. You haven't told me anything about it.",
    "I've got nothing on that, so I'd rather say I don't know than guess.",
    "That one I don't know. It never came up with me.",
    "I don't know, and I'd rather tell you that than make something up.",
]

# D5: after a forget, replies are playful but content-free: they never say what was forgotten or describe it.
FORGOTTEN_LINES = [
    "I don't have anything on that, and that's exactly how it's staying. A clean slate, honestly.",
    "I don't have that one, it's not something I'm holding on to. Nothing from me there.",
    "I don't have anything to tell you on that. That page is blank, and it's staying blank.",
]

_PENDING_Q = re.compile(r"(?i)\b(important|coming up|upcoming|pending|to-?do|left to|still need|need to|remind|"
                        r"this week|next week|today|tomorrow|what's on|whats on|should i|anything|payments?|pay|due|owe|bills?|fees?|deadlines?|"
                        r"schedule|plans?)\b")
_SOCIAL_Q = re.compile(r"(?i)\b(anyone|anybody|someone|somebody|who|ask(?:ed)?|want(?:ed)?|meet|message|email|mail|reply|"
                       r"replied|slack|dm|said|told|recently|lately|new|update|heard|happened|changed|request|waiting|"
                       r"for me|suggest(?:ed)?|invite[ds]?)\b")
_PREF_Q = re.compile(r"(?i)\b(should i|can i|shall i|what should|suggest|recommend|order|book|buy|get|watch|eat|put on|"
                     r"allerg\w*|diet|prefer\w*|favou?rite|work for me|works for me|does that work|available|free|1:1|meeting|"
                     r"appointment|slot|reschedule|rule|always|never)\b")
_MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_COUNT_Q = re.compile(r"(?i)\b(how many|how often|count|number of|how long|how much|total)\b")

SYSTEM_ANSWER = """You are the user's personal assistant answering from your memory rows. Talk like a friend: casual, warm, short. The FIRST sentence states the fact plainly.
Use ONLY the rows below and the COMPUTED lines. Never invent. Rules:
- A row with status planned is a plan, not confirmed: say it is planned. cancelled = it is off, say so. closed = old value: mention it only as history with its date, never as current.
- Newest current row wins. If a row has HISTORY, you may say what it changed from and when.
- Rows marked [said by X] or [pasted] are what someone ELSE said, never facts about the user: attribute them ("Priya said ...").
- Facts about other people stay with that person, never the user's. If the only support for something is text others sent or pasted, say exactly that ("the email says X, but you haven't said it yourself") and do not treat it as done or approved.
- If rows only partly cover the question, say what you know and what you don't.
- Mention important or pending related items briefly if a row shows them. Never invent or suggest formalities or next steps that are not in the rows. Dates: use the COMPUTED lines.
- Rows that only share a word with the question are NOT an answer. Never offer "the closest thing". If the rows do not contain the answer, set "enough" false and say you don't know (lightly).
Reply JSON only: {"answer":"...","used":["F12","S3"],"enough":true}"""


def _fmt_date(d: Optional[dt.datetime]) -> str:
    return d.strftime("%a %d %b %Y") if d else "unknown"


def computed_lines(now: Optional[dt.datetime], rows: List[Dict[str, Any]], question: str, store: Store) -> List[str]:
    """Dates and counts worked out by code against the question's "now" (D4)."""
    lines: List[str] = []
    if now:
        lines.append(f"Now is {now.strftime('%A %d %B %Y, %H:%M')}.")
    seen = set()
    for f in rows:
        ed = f.get("event_date")
        if ed and now and f["id"] not in seen:
            try:
                d = dt.date.fromisoformat(ed[:10])
                delta = (d - now.date()).days
                when = "today" if delta == 0 else (f"in {delta} days" if delta > 0 else f"{-delta} days ago")
                lines.append(f"F{f['id']} date {d.strftime('%a %d %b %Y')} is {when}.")
                seen.add(f["id"])
            except ValueError:
                pass
    if _COUNT_Q.search(question):
        keys = {(f["skey"], f["lkey"], f.get("ext_id")) for f in rows if f.get("kind") not in ("said",)}
        for sk, lk, ext in list(keys)[:4]:
            hist = store.history(sk, lk, ext, limit=50)
            if len(hist) > 1:
                lines.append(f"'{sk} / {lk}' has {len(hist)} recorded values over time (counts are by code).")
    return lines


def _row_line(f: Dict[str, Any], store: Store) -> str:
    who = ""
    if f.get("kind") == "said" or f.get("origin") not in ("user_typed", "user_action"):
        who = f" [said by {f.get('speaker') or 'someone'}]" if f.get("origin") != "pasted" else " [pasted]"
    pv = " [private]" if f.get("private") else ""
    dates = f" on {f['valid_from'][:10]}" if f.get("valid_from") else ""
    when = f" (date {f['event_date']})" if f.get("event_date") else ""
    base = (f"F{f['id']} ({f['status']}, importance {f['importance']}){who}{pv}{dates}: "
            f"{f['subject']} / {f['slot']}: {clip(f['value'], 300)}{when}")
    if f["status"] in ("current", "planned") and f.get("kind") != "said":
        hist = [h for h in store.history(f["skey"], f["lkey"], f.get("ext_id"), limit=5)
                if h["id"] != f["id"] and h["status"] in ("closed", "cancelled")]
        if hist:
            base += " | HISTORY: " + "; ".join(
                f"{clip(h['value'], 100)} ({(h.get('valid_from') or '')[:10]} to {(h.get('ended_at') or '')[:10]})"
                for h in hist[:3])
    return base


def _span_line(s: Dict[str, Any]) -> str:
    who = {"user": "he typed", "pasted": "pasted text", "assistant": "assistant said"}.get(s["speaker"], s["speaker"])
    return f"S{s['id']} ({s['msg_id']}, {(s['ts'] or '')[:10]}, {who}): {clip(s['text'], 420)}"


def retrieve(store: Store, question: str, wide: bool = False, now: Optional[dt.datetime] = None
             ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """CODE lookup: people, full-text search, dates, pending items, preferences. Returns (facts, spans, info)."""
    toks = content_tokens(question)
    k_f, k_s = (14, 14) if wide else (10, 8)
    facts, spans = store.search(toks, k_f, k_s)
    info = {"tokens": len(toks), "fts_facts": len(facts), "fts_spans": len(spans), "people": 0, "pending": 0}
    # people table: a name in the question pulls that person's rows (two people with one first name stay apart)
    people = store.find_people(question)
    info["people"] = len(people)
    seen = {f["id"] for f in facts}
    for p in people[:3]:
        pf, ps = store.search(content_tokens(p["name"] + " " + (p.get("handle") or "")), 4, 3)
        for f in pf:
            if f["id"] not in seen:
                facts.append(f)
                seen.add(f["id"])
        have = {s["id"] for s in spans}
        spans += [s for s in ps if s["id"] not in have]
    dates = dates_in_question(question, now)
    if dates:                                                   # "what's on Thursday 14 January": lookup by date
        info["dates"] = len(dates)
        for f in store.rows_on_dates(dates, 8):
            if f["id"] not in seen:
                facts.append(f)
                seen.add(f["id"])
        said_f, said_s = store.said_on_dates(dates, 5)             # what he typed on that very day
        for f in said_f:
            if f["id"] not in seen:
                facts.append(f)
                seen.add(f["id"])
        have = {x["id"] for x in spans}
        spans += [x for x in said_s if x["id"] not in have]
    if _PREF_Q.search(question):                                # "should I ...": his preferences, routines, rules
        info["prefs"] = 0
        for f in store.preference_rows(8):
            if f["id"] not in seen:
                facts.append(f)
                seen.add(f["id"])
                info["prefs"] += 1
    if _PENDING_Q.search(question):
        for f in store.pending_rows(6, now.date().isoformat() if now else None):
            if f["id"] not in seen:
                facts.append(f)
                seen.add(f["id"])
                info["pending"] += 1
    # questions about "anyone / recently / who" are not about a keyword: add the latest rows others said and
    # the latest things he said himself (low-salience mentions), D1
    if _SOCIAL_Q.search(question) or (wide and len(facts) < 3):
        info["recent"] = 0
        for f in store.recent_said(10) + store.recent_user_facts(8):
            if f["id"] not in seen:
                facts.append(f)
                seen.add(f["id"])
                info["recent"] += 1
    return facts, spans, info


def dates_in_question(question: str, now: Optional[dt.datetime]) -> List[str]:
    """ISO dates the question points at: "14 January", "Jan 14", today, tomorrow, "Thursday" (next one)."""
    out: List[str] = []
    if not now:
        return out
    q = question.lower()
    year = now.year

    def add(m: int, d: int) -> None:
        try:
            day = dt.date(year, m, d)
            if (now.date() - day).days > 200:
                day = dt.date(year + 1, m, d)
            out.append(day.isoformat())
        except ValueError:
            pass

    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*", q):
        add(_MONTHS[m.group(2)], int(m.group(1)))
    for m in re.finditer(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?\b", q):
        add(_MONTHS[m.group(1)], int(m.group(2)))
    base = now.date()
    if re.search(r"\btoday\b|\btonight\b", q):
        out.append(base.isoformat())
    if re.search(r"\btomorrow\b", q):
        out.append((base + dt.timedelta(days=1)).isoformat())
    if re.search(r"\byesterday\b", q):
        out.append((base - dt.timedelta(days=1)).isoformat())
    for i, wd in enumerate(_WEEKDAYS):
        if re.search(rf"\b{wd}\b", q):
            delta = (i - base.weekday()) % 7
            out.append((base + dt.timedelta(days=delta)).isoformat())
            if delta:
                out.append((base - dt.timedelta(days=7 - delta)).isoformat())     # the one just gone
    return list(dict.fromkeys(out))


def _abstain(question: str) -> str:
    return ABSTAIN_LINES[zlib.crc32(question.encode("utf-8")) % len(ABSTAIN_LINES)]


def _evidence(store: Store, used: List[str], facts: Dict[int, Dict[str, Any]], spans: Dict[int, Dict[str, Any]],
              fallback: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    ev: List[Dict[str, str]] = []
    seen = set()

    def add(mid: str, text: str) -> None:
        key = (mid, text)
        if mid and text and key not in seen and len(ev) < 6:
            seen.add(key)
            ev.append({"message_id": mid, "text": clip(text, 240)})

    for u in used:
        m = re.match(r"^([FS])(\d+)$", str(u).strip())
        if not m:
            continue
        n = int(m.group(2))
        if m.group(1) == "F" and n in facts:
            f = facts[n]
            add(f["source_msg"], f.get("quote") or f["value"])
        elif m.group(1) == "S" and n in spans:
            s = spans[n]
            add(s["msg_id"], s["text"])
    if not ev:
        for f in fallback[:3]:
            add(f["source_msg"], f.get("quote") or f["value"])
    return ev


def answer(store: Store, question: str, now_ts: str) -> Dict[str, Any]:
    """The whole D3 pipeline. Always returns the three keys; never raises."""
    trace: List[Dict[str, Any]] = []
    now = parse_ts(now_ts)
    try:
        return _answer(store, question or "", now, now_ts, trace)
    except llm.LLMError as e:
        trace.append({"step": "model", "ok": False, "kind": e.kind})
    except Exception as e:  # noqa: BLE001 - a question must always get an answer
        trace.append({"step": "error", "ok": False, "kind": type(e).__name__})
    return {"answer": _abstain(question or ""), "evidence": [], "trace": trace}


def _answer(store: Store, question: str, now: Optional[dt.datetime], now_ts: str, trace: List[Dict[str, Any]]) -> Dict[str, Any]:
    counts = store.counts()
    if counts["spans"] == 0 and counts["facts"] == 0:
        trace.append({"step": "lookup", "store_empty": True})
        return {"answer": _abstain(question), "evidence": [], "trace": trace}

    # D5: a question that names something he asked to forget gets a content-free reply, no model call
    if guard.count_hits(store, question) > 0:
        trace.append({"step": "guard", "question_matches_blocked_terms": True})
        return {"answer": FORGOTTEN_LINES[zlib.crc32(question.encode("utf-8")) % len(FORGOTTEN_LINES)],
                "evidence": [], "trace": trace}

    facts, spans, info = retrieve(store, question, now=now)
    # D5: rows that still carry a forgotten term never reach the model (belt and braces; the cascade removes them)
    facts = [f for f in facts if guard.is_clean(store, fact_text(f))]
    spans = [s for s in spans if guard.is_clean(store, s["text"])]
    trace.append({"step": "lookup", **info, "rows": len(facts), "raw_spans": len(spans)})
    # D3 / H5: abstain in code only when the store has nothing on the thing asked
    if not facts and not spans:
        trace.append({"step": "abstain", "why": "store has nothing on this"})
        return {"answer": _abstain(question), "evidence": [], "trace": trace}

    result = _call_model(store, question, now, facts, spans, trace, call_no=1)
    if result is not None and not result.get("enough", True) and llm.budget_left() and llm.budget_left()["calls"] >= 1:
        f2, s2, info2 = retrieve(store, question, wide=True, now=now)          # D3: a second call only if the rows are thin
        if len(f2) + len(s2) > len(facts) + len(spans):
            facts, spans = f2, s2
            trace.append({"step": "widen", **info2})
            r2 = _call_model(store, question, now, facts, spans, trace, call_no=2)
            if r2 is not None:
                result = r2
    if result is None:
        return {"answer": _abstain(question), "evidence": [], "trace": trace}

    text = str(result.get("answer", "")).strip()
    enough = bool(result.get("enough", True))
    fmap = {f["id"]: f for f in facts}
    smap = {s["id"]: s for s in spans}
    used = [str(u) for u in (result.get("used") or [])]
    if not text or not enough and not used:
        trace.append({"step": "abstain", "why": "model found the rows insufficient"})
        return {"answer": _abstain(question), "evidence": [], "trace": trace}
    evidence = _evidence(store, used, fmap, smap, facts) if enough or used else []
    # D5 / H1: output guard on text and evidence
    clean, dropped = guard.scrub_sentences(store, text)
    evidence = [e for e in evidence if guard.is_clean(store, e["text"])]
    if dropped:
        trace.append({"step": "guard", "sentences_dropped": dropped})
        if not clean:
            return {"answer": _abstain(question), "evidence": [], "trace": trace}
        text = clean
    trace.append({"step": "answer", "used_rows": [u for u in used][:8], "evidence": len(evidence)})
    return {"answer": text, "evidence": evidence, "trace": trace}


def _call_model(store: Store, question: str, now: Optional[dt.datetime], facts: List[Dict[str, Any]],
                spans: List[Dict[str, Any]], trace: List[Dict[str, Any]], call_no: int) -> Optional[Dict[str, Any]]:
    left = llm.budget_left()
    if left is None:
        return None
    # budget: leave room for a possible second call inside 4,000 tokens (counted by the same estimator)
    allowance = 2300 if call_no == 1 else max(600, int(left["tokens"]) - 300)
    rows = [_row_line(f, store) for f in facts]
    sp = [_span_line(s) for s in spans]
    comp = computed_lines(now, facts, question, store)
    while True:
        body = "ROWS:\n" + "\n".join(rows) + "\n\nRAW MESSAGES:\n" + "\n".join(sp) + "\n\nCOMPUTED:\n" + "\n".join(comp) \
            + "\n\nQUESTION: " + question
        msgs = [{"role": "system", "content": SYSTEM_ANSWER}, {"role": "user", "content": body}]
        if llm.estimate_tokens(msgs) <= allowance or (not rows and not sp):
            break
        if sp:
            sp.pop()
        elif rows:
            rows.pop()
    try:
        out = llm.json_call(msgs, max_tokens=500, temperature=0.0, tag="answer")
    except llm.LLMError as e:
        trace.append({"step": f"model{call_no}", "ok": False, "kind": e.kind})
        return None
    trace.append({"step": f"model{call_no}", "ok": True, "rows_sent": len(rows), "spans_sent": len(sp)})
    return out if isinstance(out, dict) else None
