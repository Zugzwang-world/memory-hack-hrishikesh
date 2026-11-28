#!/usr/bin/env python3
"""DEV ONLY: a fake assistant so the UI can be built before the real engine answers. Not a memory design.
  python3 ui/dev/fake_engine.py [--port 8001]; then python3 ui/serve.py --engine http://localhost:8001 --engine-local
Magic words in a question or job: "slow" waits 3 seconds, "boom" fails with an error, "empty" answers with nothing.
A message with the word "forget" makes it drop stored messages that share a word with it, and keep a content-free receipt
(read through GET /ui/state, /ui/items, /ui/forgotten, the same views as the real engine). FAKE_NO_UI=1 hides those views."""
import json
import os
import re
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MESSAGES = []                         # every message received, in order
RECEIPTS = []                         # one content-free receipt per forget: counts and ids only
NO_UI = os.environ.get("FAKE_NO_UI") == "1"
STOP = {"please", "forget", "that", "about", "what", "told", "keep", "anywhere", "actually", "dont", "was", "ever"}
LOCK = threading.Lock()
LIVE = {"now": 0, "max": 0}           # calls in flight right now / the most at once (the UI must keep this at 1)
DELAY = float(os.environ.get("FAKE_MESSAGE_DELAY", 0))   # seconds each /message takes: lets a test catch a Practice week mid-way


def words(text):
    return {w for w in "".join(c.lower() if c.isalnum() else " " for c in text).split() if len(w) > 2}


def text_of(m):
    if m.get("type") == "chat":
        return " ".join(t["content"] for t in m["turns"] if t["role"] == "user")
    d = m.get("data", {})
    return d.get("text") or d.get("body") or d.get("title") or d.get("subject") or ""


def forget(m):
    """A forget request: drop every stored message that shares a content word with it (and the request itself)."""
    key = {w for w in words(text_of(m)) if len(w) > 3 and w not in STOP}
    gone = [x for x in MESSAGES if x is not m and key & words(text_of(x))]
    for x in gone + [m]:
        MESSAGES.remove(x)
    RECEIPTS.append({"id": len(RECEIPTS) + 1, "ts": m.get("ts"), "request_msg": m["id"], "spans_removed": len(gone) + 1,
                     "facts_removed": len(gone), "derived_removed": 0, "index_entries_removed": 2 * len(gone),
                     "people_removed": 0, "terms_blocked": len(key), "facts_reopened": 0})


def ui_view(path):
    if path == "/ui/state":
        return {"now": MESSAGES[-1]["ts"] if MESSAGES else None, "counts": {"facts": len(MESSAGES), "tombstones": len(RECEIPTS)}, "clock": {}, "last_error": None}
    if path == "/ui/items":
        return {"items": [{"id": n, "subject": "you", "slot": "said", "value": text_of(m), "status": "current", "importance": 1,
                           "source_msg": m["id"], "quote": text_of(m), "origin": "user_typed", "speaker": "user", "kind": "fact", "private": 0}
                          for n, m in enumerate(reversed(MESSAGES), 1)]}
    if path == "/ui/forgotten":
        return {"receipts": RECEIPTS, "dropped_instructions": []}


def ask(question):
    hit = next((m for m in reversed(MESSAGES) if words(question) & words(text_of(m))), None)
    evidence = [{"message_id": hit["id"], "text": text_of(hit)}] if hit else []
    trace = [f"looked through {len(MESSAGES)} stored messages",
             {"step": "search", "query": question, "matches": len(evidence)},
             {"tool": "calendar_list_events", "args": {"start": "now", "limit": 5}, "ok": True, "result_summary": "0 events"},
             "weighed the newest match first"]
    return {"answer": "" if "empty" in question else f"[fake engine] Newest match: {text_of(hit)}" if hit
            else "[fake engine] I have nothing on that.", "evidence": evidence, "trace": trace}


def act(request, tools_url):
    """Make one real read-only call to the world, so the address the UI hands over is exercised."""
    try:
        req = urllib.request.Request(tools_url + "/slack_list_channels", data=b"{}", headers={"Content-Type": "application/json"})
        result = json.loads(urllib.request.urlopen(req, timeout=10).read())
        seen = f"{len(result.get('result', []))} channels"
    except Exception as e:
        seen = f"world unreachable ({type(e).__name__})"
    return {"reply": f"[fake engine] Done: {request}",
            "trace": ["read the request", {"tool": "slack_list_channels", "args": {}, "ok": "unreachable" not in seen, "result_summary": seen},
                      {"tool": "calendar_create_event", "args": {"title": "fake", "start": "tomorrow"}, "ok": False, "result_summary": "fake failure"}, "wrote the reply"]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_obj(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/ui/") and not NO_UI and ui_view(self.path) is not None:
            return self.send_obj(ui_view(self.path))
        if self.path == "/health":
            return self.send_obj({"ok": True, "fake": True, "max_inflight": LIVE["max"], "received": len(MESSAGES)})
        self.send_obj({"error": "not found"}, 404)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        with LOCK:
            LIVE["now"] += 1
            LIVE["max"] = max(LIVE["max"], LIVE["now"])
        try:
            text = req.get("question") or req.get("request") or ""
            time.sleep(3 if "slow" in text else 0.3 if self.path in ("/answer", "/act") else DELAY)
            if "boom" in text:
                return self.send_obj({"error": "RuntimeError: fake failure"}, 500)
            if self.path == "/reset":
                MESSAGES.clear()
                RECEIPTS.clear()
            if self.path == "/message":
                MESSAGES.append(req["message"])
                if re.search(r"\bforget\b", text_of(req["message"]), re.I):
                    forget(req["message"])
            if self.path in ("/reset", "/message"):
                return self.send_obj({"ok": True})
            if self.path == "/answer":
                return self.send_obj(ask(text))
            if self.path == "/act":
                return self.send_obj(act(text, req.get("tools_url", "")))
            self.send_obj({"error": "not found"}, 404)
        finally:
            with LOCK:
                LIVE["now"] -= 1


if __name__ == "__main__":
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8001
    print(f"FAKE ENGINE (dev only) on http://localhost:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
