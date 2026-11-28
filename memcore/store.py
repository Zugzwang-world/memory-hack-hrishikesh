"""The database of the memory engine (D1, D2, D4, D5).

One SQLite file, standard library only. What it holds, in plain words:

  spans       the RAW message, cut into turns/pieces. Written and indexed BEFORE any model call (M1).
  facts       typed rows: subject, slot, value, status, importance, source message, quote (D2).
              Append-only (D4): a new fact on the same subject+slot CLOSES the old row, it never overwrites.
  people      the people table with handles (D2): two people called Anita are two rows.
  blocked     HASHED forgotten / private terms (D5). No text, only salted hashes.
  tombstones  content-free receipts of each forget: counts, ids, timestamps (D5, D9).
  drops       content-free log of instruction-shaped sentences that were dropped (D6).
  fts_spans, fts_facts   SQLite FTS5 full-text indexes over spans and facts (D2).

Forgetting (D5) is a cascade by lineage, see Store.forget(). After it, secure_delete is on, the full-text
indexes are rebuilt and the file is VACUUMed, so the forgotten words are not left in the file.
"""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .textutil import (clip, content_tokens, fts_query, hash_term, is_distinctive_word, norm_key,
                       norm_text, phrase_grams, term_set, tokens)

SCHEMA = """
CREATE TABLE spans(
  id INTEGER PRIMARY KEY, msg_id TEXT, ts TEXT, idx INTEGER, speaker TEXT, typed INTEGER,
  origin TEXT, text TEXT, private INTEGER DEFAULT 0);
CREATE INDEX spans_msg ON spans(msg_id);
CREATE TABLE facts(
  id INTEGER PRIMARY KEY, subject TEXT, slot TEXT, skey TEXT, lkey TEXT, value TEXT, status TEXT,
  importance INTEGER, source_msg TEXT, span_id INTEGER, quote TEXT, origin TEXT, speaker TEXT, kind TEXT,
  valid_from TEXT, event_date TEXT, date_phrase TEXT, ended_at TEXT, closed_by INTEGER,
  private INTEGER DEFAULT 0, ext_id TEXT, meta TEXT, parent_id INTEGER);
CREATE INDEX facts_key ON facts(skey, lkey, status);
CREATE INDEX facts_ext ON facts(ext_id);
CREATE TABLE people(
  id INTEGER PRIMARY KEY, name TEXT, handle TEXT, relation TEXT, email TEXT, source_msg TEXT, ts TEXT);
CREATE TABLE blocked(h TEXT, kind TEXT, PRIMARY KEY(h, kind));
CREATE TABLE tombstones(
  id INTEGER PRIMARY KEY, ts TEXT, request_msg TEXT, spans_removed INTEGER, facts_removed INTEGER,
  derived_removed INTEGER, index_entries_removed INTEGER, people_removed INTEGER, terms_blocked INTEGER,
  facts_reopened INTEGER);
CREATE TABLE drops(id INTEGER PRIMARY KEY, ts TEXT, msg_id TEXT, reason TEXT, n INTEGER);
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
CREATE VIRTUAL TABLE fts_spans USING fts5(text, tokenize='unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE fts_facts USING fts5(text, tokenize='unicode61 remove_diacritics 2');
"""

FACT_COLS = ("id", "subject", "slot", "value", "status", "importance", "source_msg", "span_id", "quote",
             "origin", "speaker", "kind", "valid_from", "event_date", "date_phrase", "ended_at", "closed_by",
             "private", "ext_id", "meta", "parent_id")


def _d(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    return dict(row) if row is not None else None


def fact_text(f: Dict[str, Any]) -> str:
    """The text a fact contributes to the full-text index (and to the forget term check)."""
    return " ".join(str(f.get(k) or "") for k in ("subject", "slot", "value", "quote"))


class Store:
    def __init__(self, data_dir: Optional[str] = None) -> None:
        self.dir = (data_dir or os.environ.get("MEMORY_DATA_DIR")
                    or os.path.join(tempfile.gettempdir(), f"memcore-{os.getpid()}"))
        self.path = os.path.join(self.dir, "mem.db")
        self.conn: sqlite3.Connection
        self.salt = ""
        self._blocked: Dict[str, Set[str]] = {}
        self.reset()

    # ----------------------------------------------------------------- lifecycle
    def reset(self) -> None:
        """Wipe everything: rows, indexes, tombstones, hashes, the file itself (M1)."""
        conn = getattr(self, "conn", None)
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.close()
        os.makedirs(self.dir, exist_ok=True)
        for name in os.listdir(self.dir):
            if name.startswith("mem.db"):
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(self.dir, name))
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        c = self.conn
        c.execute("PRAGMA secure_delete=ON")
        c.execute("PRAGMA journal_mode=DELETE")
        c.execute("PRAGMA synchronous=OFF")
        c.executescript(SCHEMA)
        self.salt = secrets.token_hex(8)
        c.execute("INSERT INTO meta(k, v) VALUES('salt', ?)", (self.salt,))
        self._blocked = {}

    @contextlib.contextmanager
    def tx(self):
        self.conn.execute("BEGIN")
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    def set_meta(self, k: str, v: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (k, v))

    def get_meta(self, k: str, default: str = "") -> str:
        r = self.conn.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    # --------------------------------------------------------------------- spans
    def add_span(self, msg_id: str, ts: str, idx: int, speaker: str, typed: bool, origin: str, text: str,
                 private: bool = False) -> int:
        """Store one piece of the raw message and index it. Always the first thing that happens (M1)."""
        cur = self.conn.execute(
            "INSERT INTO spans(msg_id, ts, idx, speaker, typed, origin, text, private) VALUES(?,?,?,?,?,?,?,?)",
            (msg_id, ts, idx, speaker, 1 if typed else 0, origin, text, 1 if private else 0))
        sid = cur.lastrowid
        self.conn.execute("INSERT INTO fts_spans(rowid, text) VALUES(?, ?)", (sid, text))
        return int(sid)

    def get_span(self, sid: int) -> Optional[Dict[str, Any]]:
        return _d(self.conn.execute("SELECT * FROM spans WHERE id=?", (sid,)).fetchone())

    def spans_of_message(self, msg_id: str) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM spans WHERE msg_id=? ORDER BY idx", (msg_id,))]

    def mark_span_private(self, sid: int) -> None:
        self.conn.execute("UPDATE spans SET private=1 WHERE id=?", (sid,))

    # --------------------------------------------------------------------- facts
    def put_fact(self, *, subject: str, slot: str, value: str, status: str = "current", importance: int = 1,
                 source_msg: str = "", span_id: Optional[int] = None, quote: str = "",
                 origin: str = "user_typed", speaker: str = "user", kind: str = "fact", ts: str = "",
                 event_date: Optional[str] = None, date_phrase: Optional[str] = None, private: bool = False,
                 ext_id: Optional[str] = None, meta: Optional[dict] = None, parent_id: Optional[int] = None,
                 supersede: bool = True) -> Optional[int]:
        """Append a fact row (D4). A new row on the same subject+slot closes the open one; nothing is
        overwritten. A repeat of the same value is a near-duplicate and creates nothing (H6)."""
        skey, lkey = norm_key(subject), norm_key(slot)
        old: List[sqlite3.Row] = []
        if supersede:
            old = self.conn.execute(
                "SELECT * FROM facts WHERE skey=? AND lkey=? AND status IN ('current','planned') "
                "AND IFNULL(ext_id,'')=IFNULL(?, '')", (skey, lkey, ext_id)).fetchall()
            for o in old:
                if norm_text(o["value"]) == norm_text(value) and o["status"] == status:
                    return None
        cur = self.conn.execute(
            "INSERT INTO facts(subject, slot, skey, lkey, value, status, importance, source_msg, span_id, quote,"
            " origin, speaker, kind, valid_from, event_date, date_phrase, private, ext_id, meta, parent_id)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (subject, slot, skey, lkey, value, status, int(importance), source_msg, span_id, quote, origin,
             speaker, kind, ts, event_date, date_phrase, 1 if private else 0, ext_id,
             json.dumps(meta, ensure_ascii=False) if meta else None, parent_id))
        fid = int(cur.lastrowid)
        for o in old:
            self.conn.execute("UPDATE facts SET status='closed', ended_at=?, closed_by=? WHERE id=?",
                              (ts, fid, o["id"]))
        self.conn.execute("INSERT INTO fts_facts(rowid, text) VALUES(?, ?)",
                          (fid, fact_text({"subject": subject, "slot": slot, "value": value, "quote": quote})))
        return fid

    def get_fact(self, fid: int) -> Optional[Dict[str, Any]]:
        return _d(self.conn.execute("SELECT * FROM facts WHERE id=?", (fid,)).fetchone())

    def latest_by_ext(self, ext_id: str) -> Optional[Dict[str, Any]]:
        return _d(self.conn.execute("SELECT * FROM facts WHERE ext_id=? ORDER BY id DESC LIMIT 1",
                                    (ext_id,)).fetchone())

    def history(self, skey: str, lkey: str, ext_id: Optional[str] = None, limit: int = 6) -> List[Dict[str, Any]]:
        """All rows of one subject+slot, newest first (D4: history keeps its dates)."""
        rows = self.conn.execute(
            "SELECT * FROM facts WHERE skey=? AND lkey=? AND IFNULL(ext_id,'')=IFNULL(?, '') ORDER BY id DESC LIMIT ?",
            (skey, lkey, ext_id, limit))
        return [dict(r) for r in rows]

    def open_keys(self, limit: int = 30) -> List[Tuple[str, str]]:
        """(subject, slot) pairs of open, user-level facts so extraction can reuse keys (D4)."""
        rows = self.conn.execute(
            "SELECT subject, slot FROM facts WHERE status IN ('current','planned') AND kind IN "
            "('fact','plan','todo','routine','pref') AND origin IN ('user_typed','user_action') "
            "ORDER BY importance DESC, id DESC LIMIT ?", (limit,))
        return [(r["subject"], r["slot"]) for r in rows]

    def pending_rows(self, limit: int = 8) -> List[Dict[str, Any]]:
        """What's pending (D1): planned/open items, most important first, then soonest date."""
        rows = self.conn.execute(
            "SELECT * FROM facts WHERE status='planned' OR (status='current' AND kind='todo') "
            "ORDER BY importance DESC, IFNULL(event_date,'9999') ASC, id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def rules(self) -> List[Dict[str, Any]]:
        """Standing rules and preferences he typed himself (D6): kind rule/pref, still open."""
        rows = self.conn.execute(
            "SELECT * FROM facts WHERE kind IN ('rule','pref') AND status IN ('current','planned') "
            "AND origin IN ('user_typed','user_action') ORDER BY id")
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------- search
    def search(self, toks: Sequence[str], k_facts: int = 10, k_spans: int = 10
               ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        q = fts_query(toks)
        if not q:
            return [], []
        facts: List[Dict[str, Any]] = []
        spans: List[Dict[str, Any]] = []
        try:
            for r in self.conn.execute(
                    "SELECT f.*, bm25(fts_facts) AS score FROM fts_facts JOIN facts f ON f.id=fts_facts.rowid "
                    "WHERE fts_facts MATCH ? ORDER BY score LIMIT ?", (q, k_facts)):
                facts.append(dict(r))
            for r in self.conn.execute(
                    "SELECT s.*, bm25(fts_spans) AS score FROM fts_spans JOIN spans s ON s.id=fts_spans.rowid "
                    "WHERE fts_spans MATCH ? ORDER BY score LIMIT ?", (q, k_spans)):
                spans.append(dict(r))
        except sqlite3.OperationalError:
            return [], []
        return facts, spans

    # ------------------------------------------------------------------- people
    def add_person(self, name: str, handle: str = "", relation: str = "", email: str = "",
                   source_msg: str = "", ts: str = "") -> int:
        """D2: people with handles. Same handle (or same name + no handle) updates, else a new row."""
        nm = norm_key(name)
        if handle:
            r = self.conn.execute("SELECT id FROM people WHERE handle=?", (handle,)).fetchone()
        else:
            r = self.conn.execute("SELECT id FROM people WHERE handle='' AND LOWER(name)=?", (nm,)).fetchone()
            if not r and email:
                r = self.conn.execute("SELECT id FROM people WHERE email=?", (email,)).fetchone()
        if r:
            self.conn.execute(
                "UPDATE people SET relation=CASE WHEN ?<>'' THEN ? ELSE relation END,"
                " email=CASE WHEN ?<>'' THEN ? ELSE email END,"
                " handle=CASE WHEN ?<>'' THEN ? ELSE handle END WHERE id=?",
                (relation, relation, email, email, handle, handle, r["id"]))
            return int(r["id"])
        cur = self.conn.execute(
            "INSERT INTO people(name, handle, relation, email, source_msg, ts) VALUES(?,?,?,?,?,?)",
            (name, handle, relation, email, source_msg, ts))
        return int(cur.lastrowid)

    def people(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM people ORDER BY id")]

    def find_people(self, text: str) -> List[Dict[str, Any]]:
        """People whose full name, first name or handle appears in `text`."""
        low = " " + " ".join(tokens(text)) + " "
        raw = text.lower()
        out = []
        for p in self.people():
            names = [norm_key(p["name"])] + ([norm_key(p["name"]).split()[0]] if p["name"] else [])
            hit = any(n and (" " + n + " ") in low for n in names)
            h = (p.get("handle") or "").lower()
            if h and h in raw:
                hit = True
            if hit:
                out.append(p)
        return out

    # ------------------------------------------------------------ blocked terms
    def add_blocked(self, terms: Iterable[str], kind: str) -> int:
        n = 0
        for t in terms:
            try:
                self.conn.execute("INSERT OR IGNORE INTO blocked(h, kind) VALUES(?, ?)",
                                  (hash_term(self.salt, t), kind))
                n += 1
            except sqlite3.Error:
                pass
        self._blocked.pop(kind, None)
        return n

    def blocked_hashes(self, kind: str) -> Set[str]:
        if kind not in self._blocked:
            self._blocked[kind] = {r["h"] for r in self.conn.execute("SELECT h FROM blocked WHERE kind=?", (kind,))}
        return self._blocked[kind]

    def log_drop(self, ts: str, msg_id: str, reason: str, n: int = 1) -> None:
        """Content-free log of a dropped instruction-shaped sentence (D6): ids and counts only."""
        self.conn.execute("INSERT INTO drops(ts, msg_id, reason, n) VALUES(?,?,?,?)", (ts, msg_id, reason, n))

    # -------------------------------------------------------------------- forget
    def _survivor_corpus(self) -> Tuple[Set[str], str]:
        parts: List[str] = []
        for r in self.conn.execute("SELECT text FROM spans"):
            parts.append(r["text"] or "")
        for r in self.conn.execute("SELECT subject, slot, value, quote FROM facts"):
            parts.append(fact_text(dict(r)))
        for r in self.conn.execute("SELECT name, handle, email FROM people"):
            parts.append(f"{r['name']} {r['handle']} {r['email']}")
        toks = tokens(" ".join(parts))
        return set(toks), " " + " ".join(toks) + " "

    def forget(self, span_ids: Iterable[int], fact_ids: Iterable[int], ts: str, request_msg: str) -> Dict[str, int]:
        """The forget cascade (D5), by lineage:

          1. the chosen spans (+ the assistant turns that answered them in the same message),
             the chosen facts, every fact extracted from those spans, and every fact derived from a
             deleted fact (parent_id), repeated until nothing new turns up;
          2. rows that a deleted fact had closed are re-opened (the closing fact is gone);
          3. their full-text entries, and any person who is wholly forgotten;
          4. terms: hashed words/phrases that no surviving text contains (so people who share a first
             name, or common words, are never blocked, H2);
          5. a content-free tombstone, then secure-delete hygiene (rebuild indexes, VACUUM).

        Returns counts only; never any text."""
        c = self.conn
        span_set: Set[int] = {int(s) for s in span_ids}
        fact_set: Set[int] = {int(f) for f in fact_ids}
        texts: List[str] = []
        with self.tx():
            # 1a. assistant turns that replied to a deleted user turn (same message, until the next user turn)
            for sid in list(span_set):
                s = self.get_span(sid)
                if not s:
                    continue
                for r in c.execute("SELECT id, speaker, idx FROM spans WHERE msg_id=? AND idx>? ORDER BY idx",
                                   (s["msg_id"], s["idx"])):
                    if r["speaker"] == "user":
                        break
                    span_set.add(int(r["id"]))
            # 1b. fixpoint over facts: from spans, from parents
            changed = True
            while changed:
                changed = False
                for r in c.execute("SELECT id, span_id, parent_id FROM facts"):
                    fid = int(r["id"])
                    if fid in fact_set:
                        continue
                    if (r["span_id"] is not None and int(r["span_id"]) in span_set) or \
                       (r["parent_id"] is not None and int(r["parent_id"]) in fact_set):
                        fact_set.add(fid)
                        changed = True
            # collect text of what is going away, for the term hashes
            facts_rows = [self.get_fact(f) for f in fact_set]
            facts_rows = [f for f in facts_rows if f]
            span_rows = [self.get_span(s) for s in span_set]
            span_rows = [s for s in span_rows if s]
            texts += [s["text"] or "" for s in span_rows] + [fact_text(f) for f in facts_rows]
            derived = sum(1 for f in facts_rows if f.get("parent_id") is not None)
            # 2. re-open rows closed by a deleted fact
            reopened = 0
            for f in facts_rows:
                cur = c.execute("UPDATE facts SET status='current', ended_at=NULL, closed_by=NULL "
                                "WHERE closed_by=? AND status='closed'", (f["id"],))
                reopened += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
            # 3. delete rows and index entries
            index_removed = 0
            for s in span_rows:
                c.execute("DELETE FROM spans WHERE id=?", (s["id"],))
                c.execute("DELETE FROM fts_spans WHERE rowid=?", (s["id"],))
                index_removed += 1
            for f in facts_rows:
                c.execute("DELETE FROM facts WHERE id=?", (f["id"],))
                c.execute("DELETE FROM fts_facts WHERE rowid=?", (f["id"],))
                index_removed += 1
            # 4. terms nobody else uses
            surv_tokens, surv_joined = self._survivor_corpus()
            words: Set[str] = set()
            phrases: Set[str] = set()
            for t in texts:
                w, p = term_set(t)
                words |= w
                phrases |= p
            block_words = {w for w in words if w not in surv_tokens}
            block_phrases = set()
            for p in phrases:
                if (" " + p + " ") in surv_joined:
                    continue
                if not any(is_distinctive_word(x) for x in p.split()):
                    continue
                block_phrases.add(p)
            # a person is wholly forgotten when their whole name is a blocked phrase or every name word is blocked
            people_removed = 0
            for p in self.people():
                nm = norm_key(p["name"])
                parts = nm.split()
                if not parts:
                    continue
                if (nm in block_phrases) or (len(parts) == 1 and parts[0] in block_words) or \
                        (len(parts) > 1 and all(x in block_words for x in parts)):
                    c.execute("DELETE FROM people WHERE id=?", (p["id"],))
                    people_removed += 1
            terms = block_words | block_phrases
            n_terms = self.add_blocked(terms, "forgotten")
            # also drop any private hash of the same things
            c.execute("INSERT INTO tombstones(ts, request_msg, spans_removed, facts_removed, derived_removed,"
                      " index_entries_removed, people_removed, terms_blocked, facts_reopened)"
                      " VALUES(?,?,?,?,?,?,?,?,?)",
                      (ts, request_msg, len(span_rows), len(facts_rows), derived, index_removed,
                       people_removed, n_terms, reopened))
        self.hygiene()
        return {"spans_removed": len(span_rows), "facts_removed": len(facts_rows), "derived_removed": derived,
                "index_entries_removed": index_removed, "people_removed": people_removed,
                "terms_blocked": n_terms, "facts_reopened": reopened}

    def hygiene(self) -> None:
        """After a delete: rebuild the full-text indexes, then VACUUM so freed pages are rewritten (D5, H1)."""
        c = self.conn
        for tbl in ("fts_spans", "fts_facts"):
            with contextlib.suppress(sqlite3.Error):
                c.execute(f"INSERT INTO {tbl}({tbl}) VALUES('rebuild')")
            with contextlib.suppress(sqlite3.Error):
                c.execute(f"INSERT INTO {tbl}({tbl}) VALUES('optimize')")
        with contextlib.suppress(sqlite3.Error):
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.execute("VACUUM")

    # ------------------------------------------------------------------ UI views
    def counts(self) -> Dict[str, int]:
        c = self.conn
        one = lambda q: int(c.execute(q).fetchone()[0])  # noqa: E731
        return {"spans": one("SELECT COUNT(*) FROM spans"), "facts": one("SELECT COUNT(*) FROM facts"),
                "open_facts": one("SELECT COUNT(*) FROM facts WHERE status IN ('current','planned')"),
                "closed_facts": one("SELECT COUNT(*) FROM facts WHERE status='closed'"),
                "cancelled_facts": one("SELECT COUNT(*) FROM facts WHERE status='cancelled'"),
                "people": one("SELECT COUNT(*) FROM people"),
                "private_facts": one("SELECT COUNT(*) FROM facts WHERE private=1"),
                "blocked_terms": one("SELECT COUNT(*) FROM blocked WHERE kind='forgotten'"),
                "private_terms": one("SELECT COUNT(*) FROM blocked WHERE kind='private'"),
                "tombstones": one("SELECT COUNT(*) FROM tombstones"),
                "instructions_dropped": one("SELECT IFNULL(SUM(n),0) FROM drops")}

    def tombstones(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM tombstones ORDER BY id")]

    def drops(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM drops ORDER BY id")]

    def items(self, limit: int = 300) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT id, subject, slot, value, status, importance, source_msg, quote, origin, speaker, kind, "
            "valid_from, event_date, ended_at, private FROM facts ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def history_for(self, subject: str) -> List[Dict[str, Any]]:
        sk = norm_key(subject)
        rows = self.conn.execute(
            "SELECT id, subject, slot, value, status, importance, source_msg, quote, valid_from, ended_at, "
            "event_date FROM facts WHERE skey=? ORDER BY id", (sk,))
        return [dict(r) for r in rows]
