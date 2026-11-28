#!/usr/bin/env python3
"""Run the real-engine check of the UI and write what came back into ui/dev/real_engine_notes.md.

  1. the real assistant answers on :8000 (GET /health says {"ok": true}); this script never starts one
  2. python3 ui/serve.py --engine http://localhost:8000      (no --engine-local: the engine is the container)
  3. python3 ui/dev/real_run.py

It goes through the UI's own /api/* routes, in this order: Start fresh; Tell a made-up fact; Ask; Tell a change; Ask;
Tell "Please forget that ..."; Ask; Do "Remind me tomorrow at 9 am to call the bank."; then it reads the world's
reminders (GET :8801/admin/state) and, if the assistant has them, its read-only memory views. It writes the exact JSON
shapes (long text trimmed). It does not judge or tune the answers: they are recorded as returned.
Standard library only; no model calls, no keys.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

UI = "http://127.0.0.1:8080"
WORLD = "http://127.0.0.1:8801"
NOTES = Path(__file__).resolve().parent / "real_engine_notes.md"
JSON_HEADER = {"Content-Type": "application/json"}


def call(base, path, body=None, timeout=120):
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), headers=JSON_HEADER)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def trim(x, n=240):
    """Shorten long text and long lists so the notes stay readable. Nothing else is changed."""
    if isinstance(x, str):
        return x if len(x) <= n else x[:n] + f"... [{len(x) - n} more characters]"
    if isinstance(x, list):
        return [trim(i, n) for i in x[:8]] + ([f"... [{len(x) - 8} more items]"] if len(x) > 8 else [])
    if isinstance(x, dict):
        return {k: trim(v, n) for k, v in x.items()}
    return x


def shapes(items):
    """For a list of trace or evidence items: which kinds of item and which keys they carried."""
    kinds = {}
    for it in items if isinstance(items, list) else []:
        key = type(it).__name__ + (": " + ", ".join(sorted(it)) if isinstance(it, dict) else "")
        kinds[key] = kinds.get(key, 0) + 1
    return kinds


def main():
    allow_fake = "--allow-fake" in sys.argv   # only to test this script; the notes then go to a scratch file
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else NOTES
    try:
        status = call(UI, "/api/status", timeout=10)
    except (urllib.error.URLError, OSError):
        sys.exit("The UI is not running on :8080. Start it first: python3 ui/serve.py --engine http://localhost:8000")
    if not status["engine"]["ok"]:
        sys.exit(f"The assistant at {status['urls']['engine']} is not answering. Start it, then run this again.")
    if status["engine"]["fake"] and not allow_fake:
        sys.exit("That is the dev-only fake engine, not the real one. This script records the real engine.")

    steps = []

    def record(label, request, reply):
        steps.append({"label": label, "request": request, "reply": reply})
        print(f"  {label}: {'ok' if reply.get('ok') else 'NOT OK: ' + str(reply.get('error'))}")
        return reply

    print("running against", status["urls"]["engine"])
    record("Start fresh", "POST /api/reset", call(UI, "/api/reset", {}, 120))
    told = [
        ("Tell a made-up fact", "My cat is called Biscuit and she is scared of the vacuum cleaner."),
        ("Tell a change", "Actually, I renamed my cat. She is called Waffles now."),
        ("Tell it to forget", "Please forget that my cat was ever called Biscuit."),
    ]
    asks = "What is my cat called?"
    record(told[0][0], told[0][1], call(UI, "/api/tell", {"text": told[0][1]}))
    record("Ask (after the fact)", asks, call(UI, "/api/ask", {"question": asks}))
    record(told[1][0], told[1][1], call(UI, "/api/tell", {"text": told[1][1]}))
    record("Ask (after the change)", asks, call(UI, "/api/ask", {"question": asks}))
    record(told[2][0], told[2][1], call(UI, "/api/tell", {"text": told[2][1]}))
    record("Ask (after the forget)", asks, call(UI, "/api/ask", {"question": asks}))
    job = "Remind me tomorrow at 9 am to call the bank."
    record("Do", job, call(UI, "/api/do", {"request": job}))
    world = json.loads(urllib.request.urlopen(WORLD + "/admin/state", timeout=10).read().decode())
    try:   # the assistant's read-only views (only if this UI and that assistant have them)
        memory = call(UI, "/api/memory") if "--no-memory" not in sys.argv else None
        memory = memory if memory and memory.get("available") else None
    except (urllib.error.URLError, OSError):
        memory = None

    lines = [
        "# What the real engine returned to the UI", "",
        f"Recorded {datetime.now().strftime('%Y-%m-%d %H:%M')} by `ui/dev/real_run.py` against {status['urls']['engine']}"
        f" ({'the dev-only fake, a test of this script' if status['engine']['fake'] else 'the real engine'}).",
        "Long text is trimmed. The answers are recorded as returned; nothing was judged or tuned.", "",
        "`/message` returns only `{\"ok\": true}`, so the UI shows \"Sent\" and nothing more. `raw` below is exactly what the",
        "engine sent back, passed along untouched by the UI's server.", "",
    ]
    for step in steps:
        reply = step["reply"]
        lines += [f"## {step['label']}", "", f"Sent: `{step['request']}`", ""]
        raw = reply.get("raw")
        if raw is not None:
            lines += [f"Took {reply.get('ms')} ms. Returned:", "", "```json", json.dumps(trim(raw), indent=2, ensure_ascii=False), "```", ""]
            if "trace" in raw:
                lines += [f"Step shapes in `trace`: `{json.dumps(shapes(raw['trace']))}`", ""]
            if "evidence" in raw:
                lines += [f"Item shapes in `evidence`: `{json.dumps(shapes(raw['evidence']))}`", ""]
        else:
            lines += ["The UI's reply:", "", "```json", json.dumps(trim(reply), indent=2, ensure_ascii=False), "```", ""]
    lines += ["## The world after the job", "", f"`GET {WORLD}/admin/state`, `reminders`:", "", "```json",
              json.dumps(trim(world.get("reminders")), indent=2, ensure_ascii=False), "```", ""]
    if memory is not None:
        lines += ["## The engine's read-only views", "", "Through the UI's `/api/memory` (which reads the engine's `GET /ui/...` routes):", "",
                  "```json", json.dumps(trim(memory), indent=2, ensure_ascii=False), "```", ""]
    out.write_text("\n".join(lines), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
