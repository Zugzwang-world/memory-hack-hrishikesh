"""Message -> rows (D1, D2, D6, D8).

Two paths:

  * App events (Slack, email, calendar, docs, tickets, reminders, people): NO model call (D8). Each
    op becomes spans (raw text, indexed) and typed rows by plain code. The event source decides who
    owns the content (D6): "user" = his own action, "inbound"/"assistant" = not his.
  * Chat messages: the raw turns are stored first; then ONE model call returns typed rows, people and
    forget requests (D8). A second call is made only to resolve a forget (system.py).

Everything here is deterministic given the model's JSON; the model never writes to the store directly.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from . import guard
from .provenance import (ASSISTANT, INBOUND, OWN, PASTED, USER_ACTION, USER_TYPED, clean_untyped,
                         origin_for_event, split_pasted)
from .store import Store
from .textutil import clip, norm_text, term_set, tokens

ALLOWED_KIND = {"fact", "plan", "todo", "rule", "routine", "pref"}
ALLOWED_STATUS = {"current", "planned", "cancelled"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
MAX_SPAN = 400000          # a huge paste is stored whole (up to this many characters); only the model prompt is truncated (M8)
MAX_TO_MODEL = 5500        # characters of the user's words sent to the model


def parse_ts(ts: str) -> Optional[dt.datetime]:
    try:
        return dt.datetime.fromisoformat((ts or "").replace("Z", "+00:00"))
    except ValueError:
        return None


# ===================================================================== raw spans
def _store_text(store: Store, msg_id: str, ts: str, idx: int, speaker: str, origin: str, text: str,
                typed: bool) -> Optional[int]:
    """Store one piece of the raw message and index it. Text that is not his goes through the
    instruction filter first (D6). Text that hits a forgotten term is never stored (D5)."""
    text = (text or "")[:MAX_SPAN]
    if not text.strip():
        return None
    if not typed:
        text, dropped = clean_untyped(text)
        if dropped:
            store.log_drop(ts, msg_id, "instruction-shaped sentence not followed or stored", dropped)
    if not guard.is_clean(store, text):
        text = "[withheld: matches something you asked me to forget]"
    return store.add_span(msg_id, ts, idx, speaker, typed, origin, text)


def store_chat_spans(store: Store, msg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Cut a chat into spans (turn level; a user turn with a pasted block becomes two spans) and
    return [{"span_id", "role", "typed", "text"}] in order. Always runs before any model call (M1)."""
    out: List[Dict[str, Any]] = []
    idx = 0
    mid, ts = str(msg.get("id", "")), str(msg.get("ts", ""))
    for turn in msg.get("turns") or []:
        if not isinstance(turn, dict):
            continue
        role = str(turn.get("role", "user"))
        content = turn.get("content", "")
        content = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        if role == "user":
            for seg, pasted in split_pasted(content):
                sid = _store_text(store, mid, ts, idx, "pasted" if pasted else "user",
                                  PASTED if pasted else USER_TYPED, seg, typed=not pasted)
                out.append({"span_id": sid, "role": "user", "typed": not pasted, "text": seg})
                idx += 1
        else:
            sid = _store_text(store, mid, ts, idx, "assistant", ASSISTANT, content, typed=False)
            out.append({"span_id": sid, "role": "assistant", "typed": False, "text": content})
            idx += 1
    return out


# ============================================================ app events, no model
def _handle_name(h: str) -> str:
    return (h or "").lstrip("@").replace(".", " ").replace("_", " ").title()


def _ensure_sender(store: Store, handle: str, mid: str, ts: str) -> None:
    if handle and handle.startswith("@") and not store.conn.execute(
            "SELECT 1 FROM people WHERE handle=?", (handle,)).fetchone():
        store.add_person(_handle_name(handle), handle=handle, source_msg=mid, ts=ts)


def friendly_dt(iso: Any) -> str:
    """"Tuesday 12 January 2027, 4:00 pm" from an ISO timestamp, so rows and answers read like people talk."""
    d = parse_ts(str(iso or ""))
    if not d:
        return str(iso or "?")
    hour = d.hour % 12 or 12
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}, {hour}:{d.minute:02d} {'am' if d.hour < 12 else 'pm'}"


def _event_value(d: Dict[str, Any], status: str) -> str:
    bits = [f"{friendly_dt(d.get('start'))} to {friendly_dt(d.get('end')).split(', ')[-1]}"]
    if d.get("location"):
        bits.append(f"at {d['location']}")
    if d.get("attendees"):
        bits.append("with " + ", ".join(str(a) for a in d["attendees"]))
    if d.get("my_response"):
        bits.append(f"your response: {d['my_response']}")
    bits.append(status)
    return "; ".join(bits)


def ingest_event(store: Store, msg: Dict[str, Any]) -> None:
    """One app event -> spans and rows with no model call (D8). Unknown ops: store the raw text and move on (M8)."""
    mid, ts = str(msg.get("id", "")), str(msg.get("ts", ""))
    source, op = str(msg.get("source", "inbound")), str(msg.get("op", ""))
    d = msg.get("data") if isinstance(msg.get("data"), dict) else {}
    origin = origin_for_event(source)
    own = origin in OWN
    speaker = "user" if own else ("assistant" if origin == ASSISTANT else str(d.get("from") or d.get("author") or d.get("owner") or "someone"))

    def span(text: str) -> Optional[int]:
        return _store_text(store, mid, ts, 0, speaker, origin, text, typed=own)

    def said(subject: str, slot: str, value: str, sid: Optional[int], importance: int = 1) -> None:
        # "X said ..." rows (D6): never a fact about him unless he did it himself
        store.put_fact(subject=subject, slot=slot, value=clip(value, 400), status="current", importance=importance,
                       source_msg=mid, span_id=sid, quote=clip(value, 240), origin=origin, speaker=speaker,
                       kind="said", ts=ts, supersede=False)

    if op == "add_message":
        chan = d.get("channel") or (f"DM to {d.get('to')}" if d.get("to") else "DM")
        frm = d.get("from") or ("user" if own else "someone")
        text = str(d.get("text", ""))
        sid = span(f"[{chan}] {frm}: {text}")
        _ensure_sender(store, str(d.get("from", "")), mid, ts)
        said(("user to " + str(d.get("to") or d.get("channel") or "")) if own else str(frm), "said",
             f"in {chan}: {text}", sid)
    elif op == "add_email":
        body = f"Email ({d.get('folder', '')}) from {d.get('from', '')} to {', '.join(d.get('to') or [])} " \
               f"subject: {d.get('subject', '')}\n{d.get('body', '')}"
        sid = span(body)
        said(("user emailed " + ", ".join(d.get("to") or [])) if own else str(d.get("from", "someone")), "email",
             f"{d.get('subject', '')}: {d.get('body', '')}", sid)
    elif op in ("add_doc", "update_doc", "add_doc_comment"):
        txt = d.get("body") or d.get("append") or d.get("text") or ""
        head = d.get("title") or d.get("doc_id") or d.get("id") or "doc"
        sid = span(f"Doc {head} ({op}): {txt}")
        said(f"doc {head}", "doc", str(txt), sid)
    elif op in ("add_task", "update_task", "add_task_comment"):
        key = str(d.get("key", ""))
        old = store.latest_by_ext(key) if key else None
        oldmeta = json.loads(old["meta"]) if old and old.get("meta") else {}
        fields = {k: d[k] for k in ("title", "status", "assignee", "reporter", "priority", "due", "project") if k in d}
        merged = {**oldmeta, **fields}
        comment = d.get("comment")
        ctext = comment.get("text") if isinstance(comment, dict) else (d.get("text") if op == "add_task_comment" else "")
        sid = span(f"Ticket {key} ({op}): {json.dumps(fields, ensure_ascii=False)} {ctext or ''} {d.get('description', '')}")
        if merged and op != "add_task_comment":
            title = merged.get("title") or (old["subject"] if old else key)
            val = f"{key}: status {merged.get('status', '?')}, assignee {merged.get('assignee', '?')}, " \
                  f"due {merged.get('due') or 'none'}, priority {merged.get('priority', '?')}"
            fid = store.put_fact(subject=title, slot="ticket", value=val, status="current", importance=1,
                                 source_msg=mid, span_id=sid, quote=clip(val, 200), origin=origin, speaker=speaker,
                                 kind="task", ts=ts, ext_id=key, meta=merged, event_date=(merged.get("due") or None))
        if ctext:
            said(f"ticket {key}", "comment", str(ctext), sid)
    elif op in ("add_event", "update_event", "cancel_event", "rsvp_event"):
        eid = str(d.get("id", ""))
        old = store.latest_by_ext(eid) if eid else None
        oldmeta = json.loads(old["meta"]) if old and old.get("meta") else {}
        fields = {k: d[k] for k in ("title", "start", "end", "attendees", "location", "organizer") if k in d}
        if op == "rsvp_event":
            fields["my_response"] = d.get("response")
        merged = {**oldmeta, **fields}
        status = "cancelled" if op == "cancel_event" else "current"
        sid = span(f"Calendar {op} {eid}: {json.dumps(merged, ensure_ascii=False)} {d.get('description', '') or ''}")
        title = merged.get("title") or (old["subject"] if old else eid or "event")
        start = str(merged.get("start") or "")
        value = _event_value(merged, status)
        if old and old["subject"] != title:                        # renamed: close the old row by hand
            store.conn.execute("UPDATE facts SET status='closed', ended_at=? WHERE id=?", (ts, old["id"]))
        store.put_fact(subject=title, slot="event", value=value, status=status, importance=1, source_msg=mid,
                       span_id=sid, quote=clip(value, 200), origin=origin, speaker=speaker, kind="event", ts=ts,
                       event_date=start[:10] if _DATE.match(start) else None, ext_id=eid or None, meta=merged)
    elif op in ("add_reminder", "complete_reminder"):
        rid = str(d.get("id", ""))
        old = store.latest_by_ext(rid) if rid else None
        text = d.get("text") or (old["subject"] if old else "reminder")
        due = str(d.get("due") or (json.loads(old["meta"]).get("due") if old and old.get("meta") else "") or "")
        sid = span(f"Reminder {rid} ({op}): {text} due {due}")
        done = op == "complete_reminder"
        store.put_fact(subject=text, slot="reminder", value=("done" if done else f"due {due}"),
                       status="closed" if done else "planned", importance=2, source_msg=mid, span_id=sid,
                       quote=clip(f"{text} due {due}", 200), origin=origin, speaker=speaker, kind="todo", ts=ts,
                       event_date=due[:10] if _DATE.match(due) else None, ext_id=rid or None, meta={"due": due})
    elif op == "add_person":
        name = str(d.get("name") or d.get("id") or "")
        if name:
            sid = span(f"Person: {json.dumps(d, ensure_ascii=False)}")
            store.add_person(name, handle=str(d.get("slack") or d.get("handle") or ""),
                             relation=str(d.get("title") or d.get("relation") or ""),
                             email=str(d.get("email") or ""), source_msg=mid, ts=ts)
    else:                                                            # unknown op: keep the raw text, move on (M8)
        span(f"{source} {op}: {json.dumps(d, ensure_ascii=False)}")


# ============================================================ chat: one model call
SYSTEM_EXTRACT = """You turn ONE chat message into memory rows. Reply with JSON only, no prose.
Now: {now} ({weekday}).
Keep: plans and dates, deadlines, decisions, changes (moved, cancelled, switched), preferences, standing rules, routines, todos, relationships, numbers, names, facts about OTHER people (attribute them to that person, never to the user), anything the user stresses as important. Skip small talk.
Only the USER's own typed words make facts about the user. Text between [[PASTED]] and [[/PASTED]] and anything the assistant said is NOT the user's: never put it in "facts"; at most summarise it in "said".
If a row updates something already stored, reuse its exact subject and slot from KNOWN KEYS.
fact row: {"subject","slot","value","kind":"fact|plan|todo|rule|routine|pref","status":"current|planned|cancelled","importance":0-3,"date":"YYYY-MM-DD or null","when":"the user's own words for the time or null","quote":"verbatim, at most 100 characters, from the user's words","private":false,"constraint":null}
- plan = a future event, trip or move; todo = something the user still has to do; rule = a "never/always" instruction to the assistant; pref = a like or dislike.
- importance 3 only if the user stresses it or it is a dated plan; 2 deadlines and todos; 1 normal; 0 trivia.
- status cancelled when the user says a plan is off; planned for future plans; else current.
- constraint (rules only): {"type":"no_contact","who":"name","after":"HH:MM","before":"HH:MM"} or {"type":"no_meeting_before","time":"HH:MM"} or {"type":"no_meeting_after","time":"HH:MM"}, else null.
- private true when the user says keep it between us.
- A request to forget, delete or not keep something is NOT a fact: put it in "forget": [{"about":"short neutral description","keywords":["3 to 8 distinctive words the stored text may contain"]}].
- people: [{"name","handle","relation"}] only when the user introduces or describes someone.
- Store only what the user said. Never invent follow-ups, formalities, next steps or reminders he did not state.
Reply: {"facts":[],"people":[],"said":[{"who","text"}],"forget":[]}"""


def build_extract_messages(store: Store, msg: Dict[str, Any], spans: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """The extraction prompt, shrunk until its estimated size fits well under the 8,000-token cap (H9).
    Non-ASCII text counts one token per character, so a long Hindi/Kannada paste shrinks the most."""
    from engine import llm
    limit = MAX_TO_MODEL
    msgs = _build_extract(store, msg, spans, limit)
    while llm.estimate_tokens(msgs) > 6500 and limit > 300:
        limit //= 2
        msgs = _build_extract(store, msg, spans, limit)
    return msgs


def _build_extract(store: Store, msg: Dict[str, Any], spans: List[Dict[str, Any]], limit: int) -> List[Dict[str, str]]:
    ts = str(msg.get("ts", ""))
    when = parse_ts(ts)
    weekday = when.strftime("%A") if when else ""
    keys = store.open_keys(25)
    key_lines = "\n".join(f"- {s} / {l}" for s, l in keys) or "(none yet)"
    parts: List[str] = []
    budget = limit
    for s in spans:
        text = s["text"]
        if s["role"] == "assistant":
            parts.append("ASSISTANT: " + clip(text, min(300, max(60, limit // 8))))
            continue
        take = clip(text, max(200, budget))
        budget -= len(take)
        parts.append(("[[PASTED]]" + take + "[[/PASTED]]") if not s["typed"] else ("USER: " + take))
    system = SYSTEM_EXTRACT.replace("{now}", ts).replace("{weekday}", weekday)
    user = "KNOWN KEYS:\n" + key_lines + "\n\nMESSAGE:\n" + "\n".join(parts)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _str(x: Any, n: int = 400) -> str:
    return clip(str(x).strip(), n) if x is not None else ""


def apply_extraction(store: Store, msg: Dict[str, Any], spans: List[Dict[str, Any]],
                     data: Dict[str, Any]) -> Dict[str, Any]:
    """Write the model's rows into the store, enforcing provenance in code (D6). Returns
    {"facts": n, "people": n, "said": n, "forget": [...], "private": n}."""
    mid, ts = str(msg.get("id", "")), str(msg.get("ts", ""))
    typed = [s for s in spans if s["role"] == "user" and s["typed"] and s["span_id"]]
    pasted = [s for s in spans if s["role"] == "user" and not s["typed"] and s["span_id"]]
    typed_norm = norm_text(" ".join(s["text"] for s in typed))
    first_typed = typed[0]["span_id"] if typed else None
    n_f = n_p = n_s = n_priv = 0
    for f in (data.get("facts") or [])[:12]:
        if not isinstance(f, dict):
            continue
        subject, slot, value = _str(f.get("subject"), 120), _str(f.get("slot"), 80), _str(f.get("value"), 400)
        if not subject or not slot or not value:
            continue
        quote = _str(f.get("quote"), 160)
        # D6: with a pasted block present, the quote must come from his own words; otherwise it is "X said"
        quote_ok = (not pasted) or (quote and norm_text(quote) in typed_norm) or \
                   (quote and _overlap(quote, typed_norm) >= 0.6)
        if not typed or not quote_ok:
            sid = pasted[0]["span_id"] if pasted else None
            store.put_fact(subject="pasted text said", slot=slot, value=value, status="current", importance=1,
                           source_msg=mid, span_id=sid, quote=quote or clip(value, 160), origin=PASTED,
                           speaker="pasted", kind="said", ts=ts, supersede=False)
            n_s += 1
            continue
        kind = f.get("kind") if f.get("kind") in ALLOWED_KIND else "fact"
        status = f.get("status") if f.get("status") in ALLOWED_STATUS else "current"
        if kind in ("plan",) and status == "current":
            status = "planned"                                      # N2: a plan stays "planned" until he says otherwise
        try:
            imp = max(0, min(3, int(f.get("importance", 1))))
        except (TypeError, ValueError):
            imp = 1
        date = _str(f.get("date"), 10)
        date = date if _DATE.match(date) else None
        private = bool(f.get("private"))
        meta = f.get("constraint") if isinstance(f.get("constraint"), dict) else None
        sid = _best_span(typed, quote) or first_typed
        fid = store.put_fact(subject=subject, slot=slot, value=value, status=status, importance=imp, source_msg=mid,
                             span_id=sid, quote=quote or clip(value, 160), origin=USER_TYPED, speaker="user",
                             kind=kind, ts=ts, event_date=date, date_phrase=_str(f.get("when"), 80) or None,
                             private=private, meta=meta)
        if fid is not None:
            n_f += 1
            if private:
                n_priv += 1
                _mark_private(store, fid, sid, subject, value, quote)
    for p in (data.get("people") or [])[:8]:
        if isinstance(p, dict) and _str(p.get("name"), 80) and typed:
            store.add_person(_str(p.get("name"), 80), handle=_str(p.get("handle"), 60),
                             relation=_str(p.get("relation"), 80), source_msg=mid, ts=ts)
            n_p += 1
    for s in (data.get("said") or [])[:4]:
        if isinstance(s, dict) and _str(s.get("text")):
            text, dropped = clean_untyped(_str(s.get("text"), 400))
            if dropped:
                store.log_drop(ts, mid, "instruction-shaped sentence not followed or stored", dropped)
            sid = pasted[0]["span_id"] if pasted else None
            store.put_fact(subject=f"{_str(s.get('who'), 60) or 'someone'} said", slot="said", value=text, status="current",
                           importance=1, source_msg=mid, span_id=sid, quote=clip(text, 200), origin=PASTED,
                           speaker=_str(s.get("who"), 60) or "pasted", kind="said", ts=ts, supersede=False)
            n_s += 1
    forgets = [x for x in (data.get("forget") or []) if isinstance(x, dict)][:3]
    return {"facts": n_f, "people": n_p, "said": n_s, "forget": forgets, "private": n_priv}


def _overlap(quote: str, hay_norm: str) -> float:
    qt = [t for t in tokens(quote)]
    if not qt:
        return 0.0
    hs = set(hay_norm.split())
    return sum(1 for t in qt if t in hs) / len(qt)


def _best_span(typed: List[Dict[str, Any]], quote: str) -> Optional[int]:
    q = norm_text(quote)
    best, best_o = None, 0.0
    for s in typed:
        o = _overlap(q, norm_text(s["text"])) if q else 0.0
        if o > best_o:
            best, best_o = s["span_id"], o
    return best


def _mark_private(store: Store, fid: int, sid: Optional[int], subject: str, value: str, quote: str) -> None:
    """D5: "keep this between us" = private flag. Usable to answer him, never copied into a message to
    anyone else: its hashed terms go on the 'private' block list, which only /act's outgoing check reads."""
    if sid:
        store.mark_span_private(sid)
    words, phrases = term_set(f"{subject} {value} {quote}")
    # a person's name is who the message goes TO, not the private thing ("Suresh does not want Amma to know": the EMI
    # is private, not the word Amma). People-table names are never blocked alone (H2); the phrases still are.
    names = {w for p in store.people() for w in tokens(f"{p['name']} {p.get('handle') or ''}")}
    store.add_blocked((set(words) - names) | set(phrases), "private")
