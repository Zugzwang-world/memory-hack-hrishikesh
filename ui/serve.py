#!/usr/bin/env python3
"""Twine demo UI server. Python standard library only, no model calls, no keys.

It serves the page in ui/web/ and a small JSON API under /api/. The page never talks to the
assistant or to the mock workspace itself: every call goes through this file, one at a time.

  python3 ui/serve.py --open                       # assistant on :8000, e.g. docker compose up
  python3 ui/serve.py --engine http://localhost:8001 --engine-local   # against ui/dev/fake_engine.py

What it calls (nothing else):
  the assistant   GET /health, POST /reset, /message, /answer, /act      (SPEC.md)
  the world       GET /health, POST /admin/clock, /admin/load            (world/server.py)
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
import webbrowser
from contextlib import contextmanager
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

UI_DIR = Path(__file__).resolve().parent
ROOT = UI_DIR.parent  # the repo root: the world code and the practice data live here
WEB = UI_DIR / "web"
MAX_BODY = 1_000_000  # bytes. The page sends a few KB at most.

# Seconds we wait for each kind of call. They follow the per-request time limits in SPEC.md.
T_HEALTH, T_MESSAGE, T_ANSWER, T_ACT, T_WORLD = 5, 35, 35, 100, 20

# The ledger records which app a message came from. This maps a message's `op` to that app.
APP_OF_OP = {
    "add_message": "slack", "add_email": "email",
    "add_event": "calendar", "update_event": "calendar", "cancel_event": "calendar", "rsvp_event": "calendar",
    "add_doc": "docs", "update_doc": "docs", "add_doc_comment": "docs",
    "add_task": "tasks", "update_task": "tasks", "add_task_comment": "tasks",
    "add_reminder": "reminders", "complete_reminder": "reminders",
    "add_person": "contacts",
}


# ---------------------------------------------------------------- small helpers

class Fail(Exception):
    """A call to the assistant or the workspace failed. `plain` is for people, `detail` is the raw cause."""

    def __init__(self, plain, detail="", status=0):
        super().__init__(plain)
        self.plain, self.detail, self.status = plain, str(detail), status


def cap(text):
    return text[:1].upper() + text[1:]


def iso(dt):
    """Format exactly like the messages in SPEC.md: 2026-11-14T20:00:07+05:30 (no milliseconds, no Z).
    The world compares these as strings, so the shape matters."""
    off = int((dt.utcoffset() or timedelta(0)).total_seconds() // 60)
    sign, off = ("+" if off >= 0 else "-"), abs(off)
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + f"{sign}{off // 60:02d}:{off % 60:02d}"


# The assistant and the world are always on this machine or on the Docker host, so never use a proxy.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_json(method, url, body=None, timeout=10, headers=None, who="the assistant"):
    """One JSON request. Returns the parsed reply, or raises Fail with a plain-English message."""
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:  # must come before URLError: it is a subclass
        raise Fail(f"{cap(who)} hit a snag (HTTP {e.code}).", e.read().decode("utf-8", "replace")[:600], status=e.code)
    except (socket.timeout, TimeoutError):
        raise Fail(f"{cap(who)} didn't answer within {timeout} seconds, so I stopped waiting.", "timed out")
    except urllib.error.URLError as e:
        if isinstance(e.reason, socket.timeout):
            raise Fail(f"{cap(who)} didn't answer within {timeout} seconds, so I stopped waiting.", "timed out")
        raise Fail(f"I can't reach {who} right now. Is it running?", e.reason)
    except OSError as e:  # connection reset and friends
        raise Fail(f"I can't reach {who} right now. Is it running?", repr(e))
    try:
        out = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise Fail(f"{cap(who)} sent back something I couldn't make sense of.", raw[:300].decode("utf-8", "replace"))
    if not isinstance(out, dict):
        raise Fail(f"{cap(who)} sent back something I wasn't expecting.", raw[:300].decode("utf-8", "replace"))
    return out


def ledger_entry(rec, ok):
    """What the UI remembers about one message it sent: enough to label evidence, nothing the engine returns."""
    d = rec.get("data") or {}
    base = {"id": rec.get("id"), "ts": rec.get("ts"), "ok": ok}
    if rec.get("type") == "chat":
        said = [t.get("content", "") for t in rec.get("turns") or [] if t.get("role") == "user"]
        return {**base, "kind": "chat", "app": "chat", "text": " / ".join(said), "who": "You"}
    op = rec.get("op") or ""
    subject = d.get("subject") or ""
    text = d.get("text") or d.get("body") or d.get("title") or d.get("comment") or d.get("name") or op
    if subject and d.get("body"):
        text = f"{subject}: {d['body']}"
    if rec.get("source") == "user":
        who = "You"
    else:
        who = d.get("from") or d.get("author") or d.get("organizer") or ("Assistant" if rec.get("source") == "assistant" else "Others")
    to = d.get("to")
    return {**base, "kind": "event", "app": APP_OF_OP.get(op, "event"), "text": str(text), "who": str(who),
            "channel": d.get("channel") or (to if isinstance(to, str) else None),
            "from": d.get("from"), "subject": subject or None,
            "ref": d.get("id") or d.get("key") or d.get("doc_id")}


# The assistant's forget receipts hold counts and ids only (never text). The page shows nothing else from them.
RECEIPT_NUMBERS = ("spans_removed", "facts_removed", "derived_removed", "index_entries_removed", "people_removed",
                   "terms_blocked", "facts_reopened")


def receipt_ids(rec):
    """Message ids a receipt names: the request that asked for the forget, and any list of ids it may carry."""
    ids = [rec["request_msg"]] if isinstance(rec.get("request_msg"), str) else []
    for value in rec.values():
        if isinstance(value, list):
            ids += [v for v in value if isinstance(v, str)]
    return ids


def receipt_view(rec):
    """A receipt as the page may see it: its number, time, the request's id and the counts. Nothing else gets through."""
    out = {k: rec[k] for k in RECEIPT_NUMBERS if isinstance(rec.get(k), (int, float)) and not isinstance(rec.get(k), bool)}
    for key in ("id", "ts", "request_msg"):
        if isinstance(rec.get(key), (int, str)) and len(str(rec[key])) <= 40:
            out[key] = rec[key]
    return out


# ---------------------------------------------------------------- config

def load_config(argv=None):
    """config.json, then UI_<KEY> environment variables, then command-line flags."""
    cfg = json.loads((UI_DIR / "config.json").read_text(encoding="utf-8"))
    for key, default in list(cfg.items()):
        raw = os.environ.get("UI_" + key.upper())
        if raw is None:
            continue
        if isinstance(default, bool):
            cfg[key] = raw.strip().lower() in ("1", "true", "yes", "on")
        elif isinstance(default, int):
            cfg[key] = int(raw)
        else:
            cfg[key] = raw

    p = argparse.ArgumentParser(description="Twine demo UI", formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog="Settings live in ui/config.json; env UI_<KEY> overrides each one.")
    p.add_argument("--port", type=int, help="port for this page (default 8080)")
    p.add_argument("--engine", metavar="URL", help="where the assistant listens (default http://localhost:8000)")
    p.add_argument("--engine-local", action="store_true",
                   help="the assistant runs outside Docker: it reaches the world at 127.0.0.1")
    p.add_argument("--world-port", type=int, help="port for the mock workspace (default 8801)")
    p.add_argument("--no-world", action="store_true", help="do not start a mock workspace")
    p.add_argument("--open", action="store_true", help="open the page in your browser")
    a = p.parse_args(argv)

    if a.port:
        cfg["ui_port"] = a.port
    if a.engine:
        cfg["engine_url"] = a.engine
    if a.world_port:  # move both world addresses to the new port
        cfg["world_port"] = a.world_port
        for k in ("world_url", "world_public_url"):
            cfg[k] = re.sub(r":\d+$", f":{a.world_port}", cfg[k].rstrip("/"))
    if a.engine_local:
        cfg["world_public_url"] = f"http://127.0.0.1:{cfg['world_port']}"
    if a.no_world:
        cfg["start_world"] = False
    for k in ("engine_url", "world_url", "world_public_url"):
        cfg[k] = cfg[k].rstrip("/")
    # The world must be reachable from Docker unless the assistant runs on this machine.
    cfg["world_host"] = "127.0.0.1" if a.engine_local else "0.0.0.0"
    cfg["open"] = a.open
    return cfg


# ---------------------------------------------------------------- the hub: all shared state lives here

class Hub:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()   # THE one lock: every call to the assistant or the world takes its turn
        self.meta = threading.Lock()   # guards the little bits of state below, held for microseconds
        self.waiting, self.busy = 0, None
        self.health = {"at": 0.0, "engine": {"ok": None, "ms": None, "fake": False}, "world": {"ok": None, "clock": None}}
        self.demo_start = datetime.fromisoformat(cfg["demo_start"])
        self.world_proc = None
        self.replay = {"running": False, "n": 0, "total": 0, "current": None, "failed": [], "error": None, "stop": False,
                       "receipts": 0}
        try:
            self.replay["total"] = len(self.load_stream())   # so the menu can say "replays 43 messages" before it starts
        except (OSError, ValueError):
            pass
        self.clear_session()
        self.receipts_seen = None   # unknown until the first message: the assistant may already hold receipts

    # --- the session: ledger, ids and the demo clock all restart together on "Start fresh"
    def clear_session(self):
        with self.meta:
            self.ledger, self.counter = [], 0
            self.last_ts = None      # newest message we tried to send (keeps ids and times strictly increasing)
            self.last_ok_ts = None   # newest message the assistant confirmed: this is its idea of "now"
            self.t0 = time.time()
            self.epoch = uuid.uuid4().hex[:8]
            self.receipts_seen = 0      # a fresh assistant has no forget receipts
            self.scrubbed = set()       # message ids hidden from this page because the assistant forgot them

    def demo_now(self):
        return self.demo_start + timedelta(seconds=time.time() - self.t0)

    def new_message(self, text):
        """A chat message exactly as SPEC.md shows it: one user turn, never an invented assistant turn."""
        with self.meta:
            self.counter += 1
            ts = self.demo_now().replace(microsecond=0)
            if self.last_ts is not None and ts <= self.last_ts:
                ts = self.last_ts + timedelta(seconds=1)  # each ts = max(demo clock, previous + 1 s)
            self.last_ts = ts
            return {"id": f"u{self.counter:04d}", "ts": iso(ts), "type": "chat",
                    "turns": [{"role": "user", "content": text}]}

    def record(self, rec, ok):
        """Remember that we sent `rec` (and whether the assistant confirmed it)."""
        with self.meta:
            self.ledger.append(ledger_entry(rec, ok))
            try:
                ts = datetime.fromisoformat(rec["ts"])
                if self.last_ts is None or ts > self.last_ts:
                    self.last_ts = ts
                if ok and (self.last_ok_ts is None or ts > self.last_ok_ts):
                    self.last_ok_ts = ts
            except (KeyError, ValueError, TypeError):
                pass  # a message with no usable time cannot move the clock

    # --- forget receipts: the assistant's content-free delete log (a read-only view, if it has one)
    def receipt_log(self):
        """The assistant's list of receipts, or None when it has no such view (or did not answer)."""
        try:
            log = self.engine("/ui/forgotten", method="GET", timeout=T_HEALTH).get("receipts")
        except Fail:
            return None
        return log if isinstance(log, list) else None

    def watch_receipts(self):
        """Before a message goes in: learn how many receipts there are now, so only new ones count afterwards."""
        if self.receipts_seen is None:
            log = self.receipt_log()
            self.receipts_seen = None if log is None else len(log)

    def new_receipts(self):
        """After a message went in: {"new": [counts-only receipts], "scrubbed": [ids]}, or None without such a view.
        The ids are hidden from this page's ledger right here, before anything is sent to the browser."""
        log = self.receipt_log()
        if log is None:
            return None
        before = len(log) if self.receipts_seen is None or self.receipts_seen > len(log) else self.receipts_seen
        fresh, self.receipts_seen = log[before:], len(log)
        ids = sorted({i for rec in fresh if isinstance(rec, dict) for i in receipt_ids(rec)})
        self.scrub(ids)
        return {"new": [receipt_view(r) for r in fresh if isinstance(r, dict)], "scrubbed": ids}

    def scrub(self, ids):
        """Blank these messages in the ledger. They stay as an id (a "Forgotten" placeholder), never as words."""
        if not ids:
            return
        with self.meta:
            self.scrubbed.update(ids)
            for n, e in enumerate(self.ledger):
                if e["id"] in ids or e.get("ref") in ids:
                    self.ledger[n] = {"id": e["id"], "ts": e.get("ts"), "ok": e["ok"], "kind": e["kind"], "app": e["app"],
                                      "text": "", "who": "", "forgotten": True}

    def sent_ok(self):
        with self.meta:
            return sum(1 for e in self.ledger if e["ok"])

    # --- taking turns
    @contextmanager
    def turn(self, name):
        with self.meta:
            self.waiting += 1
        self.lock.acquire()
        with self.meta:
            self.waiting -= 1
            self.busy = name
        try:
            yield
        finally:
            with self.meta:
                self.busy = None
            self.lock.release()

    # --- talking to the two servers
    def engine(self, path, body=None, timeout=T_MESSAGE, method="POST"):
        return http_json(method, self.cfg["engine_url"] + path, body, timeout, who="the assistant")

    def world(self, path, body=None, timeout=T_WORLD, method="POST"):
        token = self.cfg["world_admin_token"]
        headers = {"X-Admin-Token": token} if token and path.startswith("/admin") else {}
        return http_json(method, self.cfg["world_url"] + path, body, timeout, headers, who="the mock workspace")

    def failed(self, f, hint=None):
        out = {"ok": False, "error": f.plain, "detail": f.detail}
        if hint:
            out["hint"] = hint
        return out

    def world_hint(self):
        return f"If your assistant runs in Docker, it needs to reach the mock workspace at {self.cfg['world_public_url']}."

    # --- the mock workspace (organisers' world): we start it ourselves unless one is already running
    def world_alive(self):
        try:
            return self.world("/health", method="GET", timeout=T_HEALTH).get("ok") is True
        except Fail:
            return False

    def start_world_process(self):
        cfg = self.cfg
        cmd = [sys.executable, "-m", "world.server", "--port", str(cfg["world_port"]), "--host", cfg["world_host"],
               "--persona", cfg["persona_dir"], "--date", cfg["demo_start"][:10], "--clock", cfg["demo_start"]]
        # The mock workspace needs no secrets, so it is handed only what it needs to run: nothing else from this environment.
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL", "PYTHONPATH", "PYTHONHOME", "TMPDIR", "SYSTEMROOT")}
        if cfg["world_admin_token"]:
            env["WORLD_ADMIN_TOKEN"] = cfg["world_admin_token"]
        self.world_proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL)

    def ensure_world(self, wait=8):
        """True when a world answers. Starts (or restarts) our own child if needed and allowed."""
        if self.world_alive():
            return True
        if not self.cfg["start_world"]:
            return False
        if self.world_proc is None or self.world_proc.poll() is not None:
            self.start_world_process()
        end = time.time() + wait
        while time.time() < end:
            if self.world_alive():
                return True
            time.sleep(0.25)
        return False

    def stop_world(self):
        if self.world_proc and self.world_proc.poll() is None:
            self.world_proc.terminate()
            try:
                self.world_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.world_proc.kill()

    # --- status (polled by the page every few seconds)
    def refresh_health(self, force=False):
        """Ask the assistant and the world if they are up. Skipped while a call is in flight (we keep the
        last known answer) and at most once every 3 seconds (unless forced by "Check again")."""
        if (not force and time.time() - self.health["at"] < 3) or not self.lock.acquire(blocking=False):
            return
        try:
            engine = {"ok": False, "ms": None, "fake": False}
            t0 = time.time()
            try:
                out = self.engine("/health", method="GET", timeout=T_HEALTH)
                engine = {"ok": out.get("ok") is True, "ms": int((time.time() - t0) * 1000), "fake": bool(out.get("fake"))}
            except Fail:
                pass
            world = {"ok": False, "clock": None}
            try:
                out = self.world("/health", method="GET", timeout=T_HEALTH)
                world = {"ok": out.get("ok") is True, "clock": out.get("clock")}
            except Fail:
                pass
            self.health = {"at": time.time(), "engine": engine, "world": world}
        finally:
            self.lock.release()

    def status(self, force=False):
        self.refresh_health(force)
        cfg = self.cfg
        with self.meta:
            return {
                "engine": self.health["engine"], "world": self.health["world"],
                "demo_clock": iso(self.demo_now().replace(microsecond=0)),
                "last_ts": iso(self.last_ok_ts) if self.last_ok_ts else None,
                "config": {k: cfg[k] for k in ("user_name", "user_org", "brand")},
                "urls": {"engine": cfg["engine_url"], "world": cfg["world_url"], "world_public": cfg["world_public_url"]},
                "busy": self.busy, "waiting": self.waiting, "replay": self.replay_view(),
                "sent": sum(1 for e in self.ledger if e["ok"]), "epoch": self.epoch,
            }

    # --- the API: each returns a plain dict. {ok: false, error, detail} on any failure.
    def blocked(self):
        """A reason to refuse a Tell, Ask or Do right now, or None."""
        if self.replay["running"]:
            return {"ok": False, "error": "Hang on, practice week is still running."}
        return None

    def tell_first(self):
        if self.sent_ok() == 0:
            return {"ok": False, "code": "tell_first",
                    "error": "Tell me something first. I only know what time it is from what you tell me."}
        return None

    def api_tell(self, body):
        text = str(body.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "Type something first."}
        if self.blocked():
            return self.blocked()
        with self.turn("tell"):
            self.watch_receipts()
            msg = self.new_message(text)
            t0 = time.time()
            try:
                out = self.engine("/message", {"message": msg}, T_MESSAGE)
                if out.get("ok") is not True:
                    raise Fail("The assistant didn't confirm it got that.", json.dumps(out)[:300])
            except Fail as f:
                self.record(msg, ok=False)
                return self.failed(f)
            self.record(msg, ok=True)
            out = {"ok": True, "id": msg["id"], "ts": msg["ts"], "ms": int((time.time() - t0) * 1000)}
            forget = self.new_receipts()
            if forget is not None:   # only when the assistant has a delete log to read
                out["forget"] = forget
            return out

    def api_ask(self, body):
        question = str(body.get("question") or "").strip()
        if not question:
            return {"ok": False, "error": "Type a question first."}
        if self.blocked() or self.tell_first():
            return self.blocked() or self.tell_first()
        with self.turn("ask"):
            t0 = time.time()
            try:
                out = self.engine("/answer", {"question": question}, T_ANSWER)
            except Fail as f:
                return self.failed(f)
            return {"ok": True, "answer": out.get("answer"), "evidence": out.get("evidence"), "trace": out.get("trace"),
                    "raw": out,   # exactly what the assistant sent back, for "Show raw"
                    "ms": int((time.time() - t0) * 1000), "ts": iso(self.demo_now().replace(microsecond=0))}

    def api_do(self, body):
        request = str(body.get("request") or "").strip()
        if not request:
            return {"ok": False, "error": "Type a job first."}
        if self.blocked() or self.tell_first():
            return self.blocked() or self.tell_first()
        with self.turn("do"):
            with self.meta:
                clock = iso(self.last_ok_ts) if self.last_ok_ts else iso(self.demo_now().replace(microsecond=0))
            # The assistant's "now" is its latest message, so the world's clock must be the same. Never /admin/load here:
            # that would wipe the changes earlier jobs made.
            try:
                if not self.ensure_world():
                    raise Fail("I can't reach the mock workspace right now. Is it running?", self.cfg["world_url"])
                self.world("/admin/clock", {"clock": clock}, T_WORLD)
            except Fail as f:
                return self.failed(f, self.world_hint())
            pub = self.cfg["world_public_url"]
            t0 = time.time()
            try:
                out = self.engine("/act", {"request": request, "mcp_url": pub + "/mcp", "tools_url": pub + "/tools"}, T_ACT)
            except Fail as f:
                return self.failed(f, self.world_hint())
            return {"ok": True, "reply": out.get("reply"), "trace": out.get("trace"), "raw": out, "workspace": pub,
                    "ms": int((time.time() - t0) * 1000), "ts": clock}

    def fresh(self):
        """Wipe the assistant, then reload the mock workspace. The caller holds the lock."""
        try:
            self.engine("/reset", {}, T_MESSAGE)
        except Fail as f:
            return self.failed(f)
        self.clear_session()
        cfg = self.cfg
        try:
            if not self.ensure_world():
                raise Fail("I can't reach the mock workspace right now.", cfg["world_url"])
            self.world("/admin/load", {"persona_dir": str((ROOT / cfg["persona_dir"]).resolve()),
                                       "date": cfg["demo_start"][:10], "clock": cfg["demo_start"], "until": cfg["demo_start"]})
        except Fail as f:
            return {"ok": False, "error": "I wiped the assistant, but I couldn't reload the mock workspace.",
                    "detail": f"{f.plain} {f.detail}".strip(), "hint": self.world_hint()}
        return {"ok": True, "epoch": self.epoch}

    def api_reset(self, body):
        if self.blocked():
            return self.blocked()
        with self.turn("reset"):
            before = self.epoch
            out = self.fresh()
        if self.epoch != before:   # the session really was wiped, so an old Practice week summary is no longer true
            self.replay = dict(self.replay, n=0, current=None, failed=[], error=None, stop=False, receipts=0)
        return out

    def api_ledger(self):
        with self.meta:
            return {"ok": True, "ledger": list(self.ledger), "epoch": self.epoch}

    # --- Memory: read-only views of what the assistant holds (its GET /ui/... routes, if it has them)
    def ui_view(self, name):
        try:
            return self.engine(f"/ui/{name}", method="GET", timeout=T_HEALTH)
        except Fail as f:
            if f.status == 404:
                return None   # this assistant has no such view
            raise

    def api_memory(self):
        with self.turn("memory"):
            try:
                got = {name: self.ui_view(name) for name in ("state", "items", "forgotten")}
            except Fail as f:
                return self.failed(f)
        if all(v is None for v in got.values()):
            return {"ok": True, "available": False}
        items = (got["items"] or {}).get("items")
        items = items if isinstance(items, list) else []
        with self.meta:
            hidden = set(self.scrubbed)
        shown = [i for i in items if not (isinstance(i, dict) and i.get("source_msg") in hidden)]
        receipts = (got["forgotten"] or {}).get("receipts")
        return {"ok": True, "available": True, "state": got["state"], "items": shown, "hidden": len(items) - len(shown),
                "receipts": [receipt_view(r) for r in receipts if isinstance(r, dict)] if isinstance(receipts, list) else []}

    # --- Practice week: replay persona A's stream, one message at a time, through the same lock
    def stream_path(self):
        return ROOT / self.cfg["persona_dir"] / "stream.jsonl"

    def load_stream(self):
        """The practice week's messages in file order. Read-only; they are sent exactly as written."""
        lines = self.stream_path().read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def replay_view(self):
        r = self.replay
        return {"running": r["running"], "n": r["n"], "total": r["total"], "current": r["current"],
                "failed": list(r["failed"]), "error": r["error"], "stopping": r["running"] and r["stop"], "receipts": r["receipts"]}

    def api_replay_start(self, body):
        if self.replay["running"]:
            return {"ok": False, "error": "Practice week is already running."}
        try:
            records = self.load_stream()
        except (OSError, ValueError) as e:
            return {"ok": False, "error": "I couldn't read the practice week messages.", "detail": str(e)}
        self.replay = {"running": True, "n": 0, "total": len(records), "current": None, "failed": [], "error": None, "stop": False,
                       "receipts": 0}
        threading.Thread(target=self.replay_run, args=(records, self.replay), daemon=True).start()
        return {"ok": True, "total": len(records)}

    def api_replay_stop(self, body):
        self.replay["stop"] = True   # takes effect after the message being sent right now
        return {"ok": True}

    def replay_run(self, records, r):
        """Start fresh, then send each record as the assistant would receive it live. A message that fails is
        logged and skipped, never sent again (SPEC.md: failed messages are not re-sent)."""
        try:
            with self.turn("replay"):
                res = self.fresh()
            if not res["ok"]:
                r["error"] = res["error"]
                return
            for rec in records:
                if r["stop"]:
                    break
                shown = ledger_entry(rec, True)
                r["current"] = {"id": rec.get("id"), "app": shown["app"], "text": shown["text"][:80]}
                with self.turn("replay"):
                    ok, receipts = self.send_record(rec)
                r["n"] += 1
                r["receipts"] += receipts
                if not ok:
                    r["failed"].append(rec.get("id"))
        except Exception as e:
            traceback.print_exc()
            r["error"] = f"something broke inside the demo page ({type(e).__name__})"
        finally:
            r["running"], r["current"] = False, None

    def send_record(self, rec):
        try:
            ok = self.engine("/message", {"message": rec}, T_MESSAGE).get("ok") is True
        except Fail:
            ok = False
        self.record(rec, ok)
        got = self.new_receipts() if ok else None
        return ok, len(got["new"]) if got else 0


# ---------------------------------------------------------------- HTTP plumbing

TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".json": "application/json"}


class Handler(BaseHTTPRequestHandler):
    hub = None   # set in main()
    port = 0

    def log_message(self, fmt, *args):
        if os.environ.get("VERBOSE"):
            super().log_message(fmt, *args)

    def send_bytes(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_obj(self, obj, code=200):
        self.send_bytes(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json")

    def same_origin(self):
        """Only pages served by us may call us (blocks other websites and DNS-rebinding tricks)."""
        hosts = {f"localhost:{self.port}", f"127.0.0.1:{self.port}"}
        if (self.headers.get("Host") or "").lower() not in hosts:
            return False
        origin = (self.headers.get("Origin") or "").lower()
        return not origin or origin in {"http://" + h for h in hosts}

    def do_GET(self):
        if not self.same_origin():
            return self.send_obj({"ok": False, "error": "Not allowed."}, 403)
        url = urlparse(self.path)
        path, hub = url.path, self.hub
        try:
            if path == "/api/status":
                return self.send_obj(hub.status(force="fresh=1" in url.query))
            if path == "/api/ledger":
                return self.send_obj(hub.api_ledger())
            if path == "/api/memory":
                return self.send_obj(hub.api_memory())
            if path == "/api/replay/status":
                return self.send_obj(dict(hub.replay_view(), ok=True))
            if path.startswith("/api/"):
                return self.send_obj({"ok": False, "error": "Not found."}, 404)
            self.static(path)
        except Exception as e:  # never crash on a bug: say so and carry on
            traceback.print_exc()
            self.send_obj({"ok": False, "error": "Something broke inside the demo page's server.", "detail": repr(e)})

    def static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        target = (WEB / rel).resolve()
        if WEB.resolve() not in target.parents or not target.is_file():
            return self.send_bytes(404, b"Not found", "text/plain")
        self.send_bytes(200, target.read_bytes(), TYPES.get(target.suffix, "application/octet-stream"))

    def do_POST(self):
        if not self.same_origin() or "application/json" not in (self.headers.get("Content-Type") or ""):
            return self.send_obj({"ok": False, "error": "Not allowed."}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                self.rfile.read(min(n, 10 * MAX_BODY))  # let the sender finish, or its connection breaks before it can see our answer
                return self.send_obj({"ok": False, "error": "That's too big to send."}, 413)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self.send_obj({"ok": False, "error": "I couldn't make sense of that request."}, 400)
            if not isinstance(body, dict):
                return self.send_obj({"ok": False, "error": "I couldn't make sense of that request."}, 400)
            routes = {"/api/tell": self.hub.api_tell, "/api/ask": self.hub.api_ask,
                      "/api/do": self.hub.api_do, "/api/reset": self.hub.api_reset,
                      "/api/replay/start": self.hub.api_replay_start, "/api/replay/stop": self.hub.api_replay_stop}
            fn = routes.get(urlparse(self.path).path)
            if fn is None:
                return self.send_obj({"ok": False, "error": "Not found."}, 404)
            self.send_obj(fn(body))
        except Exception as e:
            traceback.print_exc()
            self.send_obj({"ok": False, "error": "Something broke inside the demo page's server.", "detail": repr(e)})


def main(argv=None):
    cfg = load_config(argv)
    hub = Hub(cfg)
    Handler.hub, Handler.port = hub, cfg["ui_port"]
    try:
        server = ThreadingHTTPServer(("127.0.0.1", cfg["ui_port"]), Handler)  # this machine only
    except OSError:
        print(f"Port {cfg['ui_port']} is busy. Try: python3 ui/serve.py --port {cfg['ui_port'] + 1}")
        return 1
    server.daemon_threads = True
    atexit.register(hub.stop_world)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # so the world we started stops with us

    url = f"http://localhost:{cfg['ui_port']}"
    print(f"{cfg['brand']} demo UI on {url}")
    print(f"  assistant:      {cfg['engine_url']}")
    if cfg["start_world"]:
        up = hub.ensure_world()
        print(f"  mock workspace: {cfg['world_url']} ({'ready' if up else 'did not start: Jobs will fail'})")
    else:
        print(f"  mock workspace: {cfg['world_url']} (not started by us)")
    print(f"  the assistant reaches the workspace at {cfg['world_public_url']}")
    if cfg["open"]:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBye.")
    finally:
        server.server_close()
        hub.stop_world()
    return 0


if __name__ == "__main__":
    sys.exit(main())
