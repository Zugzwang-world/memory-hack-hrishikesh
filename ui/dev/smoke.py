#!/usr/bin/env python3
"""Smoke test for the Twine UI server. Standard library only. No keys, no real engine, no Docker.

  python3 ui/dev/smoke.py

It starts three things, on the only ports this lane may use: the fake assistant on 8001 (ui/dev/fake_engine.py),
ui/serve.py on 8080, and the organisers' real mock world on 8801 (started by ui/serve.py itself). It never touches
port 8000 (the real assistant) or 8100-8299. Then it drives the /api/* routes the way the page does, runs the
show-my-work and routine tests (node ui/dev/work_test.js, if node is installed) and checks the page's wording.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("  ok    " if ok else "  FAIL  ") + name + ("" if ok else f"   <- {detail}"))


PORTS = {"fake assistant": 8001, "UI server": 8080, "mock world": 8801}


def port_free(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) != 0


def call(base, path, body=None, headers=None, raw=None, method=None):
    """One request. Returns (http status, parsed JSON or text)."""
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            status, text = r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        status, text = e.code, e.read().decode()
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def wait_for(fn, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


WEB = ROOT / "ui" / "web"


def node_tests():
    """The show-my-work reader and the routine store (ui/web/work.js) are plain logic, tested with node."""
    node = shutil.which("node")
    if not node:
        print("  skip  node is not installed, so ui/dev/work_test.js did not run (it checks the step reader and routines)")
        return
    done = subprocess.run([node, "ui/dev/work_test.js"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    for line in done.stdout.splitlines():
        if line.startswith(("  ok    ", "  FAIL  ")):
            check("js: " + line[8:].split("   <- ")[0], line.startswith("  ok"), line)
    check("js: the test file itself ran to the end", "checks passed" in done.stdout, done.stderr[-300:])


def node_value(expression):
    """Read one value out of work.js (for example the Evening brief's wording) so the test uses the real thing."""
    node = shutil.which("node")
    if not node:
        return None
    return subprocess.run([node, "-e", f"process.stdout.write(String({expression}))"], cwd=ROOT, capture_output=True, text=True).stdout or None


JARGON = re.compile(r"\b(endpoints?|payloads?|traces?|json|evidence)\b", re.I)
# Words that would claim the assistant did something. Only the engine's own receipt may say more than "Sent".
CLAIMS = re.compile(r"\b(remember(?:ed)?|forgot(?:ten)?|saved?|noted?|updated?|got it|done)\b", re.I)
# Not claims: the person's own words (an example they send) and the names of buttons.
CLAIM_OK = ("what I should remember for tomorrow", "Please forget that", "Forget something", "Save routine", "Save changes", "Forgotten")
JS_STRING = re.compile(r"\'((?:[^\'\\\n]|\\.)*)\'|\"((?:[^\"\\\n]|\\.)*)\"|`((?:[^`\\]|\\.)*)`")


def page_texts():
    """Every piece of wording the page or the server can show: (where, text). Code and comments are left out."""
    found = []
    for name in ("app.js", "work.js"):
        code = (WEB / name).read_text()
        code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
        code = re.sub(r"(?m)(^|\s)//.*$", r"\1", code)
        for m in JS_STRING.finditer(code):
            text = re.sub(r"\$\{[^}]*\}", "", next(g for g in m.groups() if g is not None))   # ${...} is code, not words
            if " " in text or text[:1].isupper():
                found.append((name, text))
    html = re.sub(r"<script.*?</script>|<!--.*?-->", "", (WEB / "index.html").read_text(), flags=re.S)
    for text in re.sub(r"<[^>]+>", "\n", html).splitlines() + re.findall(r'(?:placeholder|title|aria-label)="([^"]*)"', html):
        if text.strip():
            found.append(("index.html", text.strip()))
    for line in (ROOT / "ui" / "serve.py").read_text().splitlines():
        if "Fail(" in line or '"error":' in line or "_hint" in line or "return f\"If" in line or '"line"' in line:
            found.extend(("serve.py", t) for t in re.findall(r'f?"((?:[^"\\]|\\.)*)"', line) if " " in t)
    return found


def wording_problems():
    """Words the page must not show people. (Code and comments may use them; "Show raw" may show anything.)"""
    return [f"{where}: {text[:70]}" for where, text in page_texts() if " " in text and JARGON.search(text)]


def claim_problems():
    """Copy audit: nothing on the page claims the assistant remembered, forgot, saved, noted or updated anything."""
    return [f"{where}: {text[:70]}" for where, text in page_texts()
            if CLAIMS.search(text) and not any(ok in text for ok in CLAIM_OK)]


SCREENSHOT_DIR = "ui/screenshots/"   # the only place an image may live in ui/
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".ico", ".bmp", ".svg", ".tif", ".tiff", ".avif")


def hygiene_problems():
    """Images only under ui/screenshots/ (at most 8, PNG or JPEG, each under 300 KB); no personal path; no other product's name."""
    tracked = subprocess.run(["git", "ls-files", "ui"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    files = [f for f in tracked if (ROOT / f).is_file()]
    images = [f for f in files if f.lower().endswith(IMAGE_TYPES)]
    found = [f"image outside {SCREENSHOT_DIR}: {f}" for f in images if not f.startswith(SCREENSHOT_DIR)]
    shots = [f for f in images if f.startswith(SCREENSHOT_DIR)]
    found += [f"not a PNG or JPEG: {f}" for f in shots if not f.lower().endswith((".png", ".jpg", ".jpeg"))]
    found += [f"over 300 KB ({(ROOT / f).stat().st_size // 1024} KB): {f}" for f in shots if (ROOT / f).stat().st_size > 300 * 1024]
    if len(shots) > 8:
        found.append(f"{len(shots)} screenshots, at most 8 allowed")
    for f in files:
        if f.endswith("smoke.py") or f in images:
            continue   # this file names the things it hunts for; images are binary
        text = (ROOT / f).read_text(errors="ignore")
        for pattern, label in ((r"/Users/\w+", "a personal path"), (r"/home/\w+", "a personal path"), (r"littlebird", "another product's name")):
            if re.search(pattern, text, re.I):
                found.append(f"{label} in {f}")
    return found


def tool_kinds_from_the_world():
    """The world's own list of its 29 tools, and whether each one changes things (world/state.py: kind write)."""
    sys.path.insert(0, str(ROOT))
    from world.state import TOOLS
    return {name: t["kind"] for name, t in TOOLS.items()}


def main():
    busy = [f"{name} (port {port})" for name, port in PORTS.items() if not port_free(port)]
    if busy:
        print("These ports are already in use, so the smoke test will not start: " + ", ".join(busy))
        print("Stop whatever is using them (for example a dev copy of the UI) and run it again.")
        return False
    ep, wp, up = PORTS["fake assistant"], PORTS["mock world"], PORTS["UI server"]
    ui, eng, world = f"http://127.0.0.1:{up}", f"http://127.0.0.1:{ep}", f"http://127.0.0.1:{wp}"
    procs = []
    try:
        slow_messages = dict(os.environ, FAKE_MESSAGE_DELAY="0.05")   # so a Practice week lasts about 2 seconds
        fake = subprocess.Popen([sys.executable, "ui/dev/fake_engine.py", "--port", str(ep)], cwd=ROOT, env=slow_messages, stdout=subprocess.DEVNULL)
        procs.append(fake)
        server = subprocess.Popen([sys.executable, "ui/serve.py", "--port", str(up), "--engine", eng, "--engine-local"],
                                  cwd=ROOT, stdout=subprocess.DEVNULL)
        procs.append(server)
        ready = wait_for(lambda: call(ui, "/api/status")[1]["world"]["ok"] and call(eng, "/health")[1]["ok"])
        check("fake engine, mock world and UI server all start", ready)
        if not ready:
            return False

        print("\nstatus and the page")
        st = call(ui, "/api/status")[1]
        check("status has every part the page needs", all(k in st for k in ("engine", "world", "demo_clock", "config", "busy", "waiting", "replay")))
        check("status says the engine is the fake one", st["engine"]["fake"] is True and st["engine"]["ok"] is True)
        check("demo clock starts at 14 Nov 20:00 (+05:30)", st["demo_clock"].startswith("2026-11-14T20:00:") and st["demo_clock"].endswith("+05:30"), st["demo_clock"])
        code, page = call(ui, "/", method="GET")
        check("the page is served at /", code == 200 and "Twine" in page)
        check("files outside ui/web/ are not served", call(ui, "/../serve.py")[0] == 404 and call(ui, "/%2e%2e/serve.py")[0] == 404)

        print("\nthe guards")
        check("Ask before any Tell is refused with the plain reason", (lambda r: r["ok"] is False and r.get("code") == "tell_first")(call(ui, "/api/ask", {"question": "hi?"})[1]))
        check("Do before any Tell is refused too", call(ui, "/api/do", {"request": "do it"})[1].get("code") == "tell_first")
        check("another website cannot call the API (bad Origin)", call(ui, "/api/reset", {}, {"Origin": "http://evil.example"})[0] == 403)
        check("a form post is refused (wrong content type)", call(ui, "/api/reset", raw=b"{}", headers={"Content-Type": "text/plain"})[0] == 403)
        check("a body over 1 MB is refused", call(ui, "/api/tell", raw=b"x" * 1_100_000)[0] == 413)
        check("bad JSON gets a 400, not a crash", call(ui, "/api/tell", raw=b"{nope")[0] == 400)

        print("\nthe words")
        problems = wording_problems()
        check("no jargon (endpoint, payload, trace, JSON, evidence) in what people read", not problems, problems)
        problems = claim_problems()
        check("copy audit: nothing claims the assistant remembered, forgot, saved, noted or updated anything", not problems, problems)
        problems = hygiene_problems()
        check("images only under ui/screenshots/ (at most 8, PNG or JPEG, under 300 KB each); no personal path; no other product's name", not problems, problems)
        kinds = tool_kinds_from_the_world()
        check("the world has 29 tools and 12 of them change things", len(kinds) == 29 and sum(k == "write" for k in kinds.values()) == 12, kinds)
        tags = node_value("JSON.stringify(Object.fromEntries(" + json.dumps(list(kinds)) + ".map(n => [n, require('./ui/web/work.js').describeTool(n).kind])))")
        if tags:
            tags = json.loads(tags)
            check("the page tags exactly those 12 as Did and the other 17 as Looked", all(tags[n] == ("did" if k == "write" else "looked") for n, k in kinds.items()), tags)
        page = (WEB / "app.js").read_text()
        check("the friend voice shipped (greeting, waiting, error and panel wording)", all(p in page for p in ("Hey ", "Let me think", "Oops, that didn't go through", "Show my work", "Hang on")), "old wording?")

        print("\ntell -> ask -> do")
        told = [call(ui, "/api/tell", {"text": t})[1] for t in ("I'm switching to decaf from today.", "Actually, back to regular coffee.", "My locker is 214.")]
        check("tell returns {ok, id, ts, ms}", all(t["ok"] and set(t) >= {"id", "ts", "ms"} for t in told), told)
        ids = [t["id"] for t in told]
        check("ids are unique and look like u0001", len(set(ids)) == 3 and all(re.fullmatch(r"u\d{4}", i) for i in ids), ids)
        stamps = [t["ts"] for t in told]
        check("ts is exactly YYYY-MM-DDTHH:MM:SS+05:30", all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+05:30", s) for s in stamps), stamps)
        parsed = [datetime.fromisoformat(s) for s in stamps]
        check("ts strictly increases even for messages sent in the same second", all(a < b for a, b in zip(parsed, parsed[1:])), stamps)
        ledger = call(ui, "/api/ledger")[1]["ledger"]
        check("the ledger holds exactly those messages", [e["id"] for e in ledger] == ids and all(e["kind"] == "chat" for e in ledger))

        ans = call(ui, "/api/ask", {"question": "What did I say about coffee?"})[1]
        check("ask returns {ok, answer, evidence[], trace[], ms}", ans["ok"] and isinstance(ans["evidence"], list) and isinstance(ans["trace"], list) and "ms" in ans, ans)
        check("evidence points at a message the UI sent", ans["evidence"] and ans["evidence"][0]["message_id"] in ids, ans["evidence"])
        job = call(ui, "/api/do", {"request": "Remind me tomorrow at 9 am to call the bank."})[1]
        check("do returns {ok, reply, trace[], ms}", job["ok"] and "reply" in job and isinstance(job["trace"], list) and "ms" in job, job)
        check("the world's clock was moved to the latest message's time", call(world, "/health")[1]["clock"] == stamps[-1], call(world, "/health")[1])
        check("the fake assistant could reach the world at the address it was given", any("channels" in json.dumps(s) for s in job["trace"]), job["trace"])

        print("\nshow my work: what the page is given to draw")
        check("ask passes along exactly what the assistant sent back (raw)", set(ans["raw"]) >= {"answer", "evidence", "trace"} and ans["raw"]["trace"] == ans["trace"] and ans["raw"]["evidence"] == ans["evidence"], ans.get("raw"))
        step = next((x for x in job["raw"]["trace"] if isinstance(x, dict) and x.get("tool") == "calendar_create_event"), {})
        check("a step keeps its {tool, args, ok, result_summary} fields, a failed one included", set(step) >= {"tool", "args", "ok", "result_summary"} and step["ok"] is False, step)
        check("do passes along raw too, plus the workspace address it handed over", job["raw"]["reply"] == job["reply"] and job["workspace"] == world, job.get("workspace"))
        check("the job reports the demo time it ran at (the workspace clock it set)", job["ts"] == stamps[-1], job["ts"])

        print("\nroutines: Run now is an ordinary question")
        brief = node_value("require('./ui/web/work.js').EVENING_BRIEF.instruction")
        if brief:
            remembered = call(ui, "/api/tell", {"text": "Remember to call the bank tomorrow, it is still pending."})[1]
            result = call(ui, "/api/ask", {"question": brief})[1]
            check("the Evening brief's words go to /api/ask and a reply comes back", result["ok"] and "raw" in result, result)
            check("the reply comes with evidence that points at a message the page sent", [e["message_id"] for e in result["evidence"]] == [remembered["id"]], result.get("evidence"))
            ids.append(remembered["id"])
            job_run = call(ui, "/api/do", {"request": "Remind me tomorrow at 9 am to stretch."})[1]
            check("a Do routine's words go to /api/do instead, and a reply with steps comes back", job_run["ok"] and bool(job_run["raw"]["trace"]) and "workspace" in job_run, job_run)
        else:
            print("  skip  node is not installed, so the Evening brief's words could not be read")
        node_tests()

        print("\none at a time")
        replies = []
        threads = [threading.Thread(target=lambda: replies.append(call(ui, "/api/ask", {"question": "coffee again?"})[1])) for _ in range(3)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        check("three requests at once all get answered", len(replies) == 3 and all(r["ok"] for r in replies))
        check("they reached the assistant one at a time", call(eng, "/health")[1]["max_inflight"] == 1, call(eng, "/health")[1])

        print("\nstart fresh")
        call(world, "/tools/reminders_create", {"text": "smoke test", "due": "2026-11-20T09:00:00+05:30"})
        before = json.loads(urllib.request.urlopen(world + "/admin/state").read())["reminders"]
        res = call(ui, "/api/reset", {})[1]
        after = json.loads(urllib.request.urlopen(world + "/admin/state").read())["reminders"]
        check("reset returns ok", res.get("ok") is True, res)
        check("the world was reloaded (a job's change is gone)", len(before) == 1 and len(after) == 0, (len(before), len(after)))
        check("the world's clock went back to the start", call(world, "/health")[1]["clock"] == "2026-11-14T20:00:00+05:30")
        check("the ledger is empty again", call(ui, "/api/ledger")[1]["ledger"] == [])
        check("ids start again at u0001", call(ui, "/api/tell", {"text": "fresh"})[1]["id"] == "u0001")
        check("the demo clock restarted near 20:00", call(ui, "/api/status")[1]["demo_clock"].startswith("2026-11-14T20:00:"))

        print("\npractice week")
        stream = [json.loads(line) for line in (ROOT / "data/dev/persona_a/stream.jsonl").read_text().splitlines() if line.strip()]
        total = len(stream)
        status = lambda: call(ui, "/api/replay/status")[1]
        check(f"the page can learn the practice week has {total} messages", call(ui, "/api/status")[1]["replay"]["total"] == total)
        check("replay/start returns ok", call(ui, "/api/replay/start", {})[1].get("ok") is True)
        for path, body in (("/api/tell", {"text": "x"}), ("/api/ask", {"question": "x?"}), ("/api/do", {"request": "x"}), ("/api/reset", {})):
            check(f"{path} says practice week is still running", call(ui, path, body)[1].get("error") == "Hang on, practice week is still running.")
        check("a second start is refused", call(ui, "/api/replay/start", {})[1]["ok"] is False)
        wait_for(lambda: status()["n"] >= 3, 10)
        call(ui, "/api/replay/stop", {})
        ended = wait_for(lambda: not status()["running"], 10)
        check("Stop ends the replay part-way", ended and 3 <= status()["n"] < total, status())
        call(ui, "/api/replay/start", {})
        check("a full replay finishes", wait_for(lambda: not status()["running"], 30) and status()["n"] == total, status())
        check("no message failed", status()["failed"] == [] and status()["error"] is None, status())
        removed = sum(r["spans_removed"] for r in call(eng, "/ui/forgotten")[1]["receipts"])   # the fake drops what a forget request names
        check("the assistant received every message (less what its own forget removed)", call(eng, "/health")[1]["received"] == total - removed, (call(eng, "/health")[1], removed))
        ledger = call(ui, "/api/ledger")[1]["ledger"]
        check("messages went in file order with their own ids and times", [(e["id"], e["ts"]) for e in ledger] == [(r["id"], r["ts"]) for r in stream])
        origin = {"add_message": "slack", "add_email": "email", "add_event": "calendar", "update_event": "calendar", "cancel_event": "calendar",
                  "rsvp_event": "calendar", "add_doc": "docs", "update_doc": "docs", "add_doc_comment": "docs", "add_task": "tasks",
                  "update_task": "tasks", "add_task_comment": "tasks", "add_reminder": "reminders", "complete_reminder": "reminders",
                  "add_person": "contacts"}
        check("each message is labelled with the app it came from", [e["app"] for e in ledger] == [origin[r["op"]] if r["type"] == "event" else "chat" for r in stream])
        check("a forget request inside the practice week is counted and hidden from the ledger",
              status()["receipts"] == 1 and next(e for e in ledger if e["id"] == "m033").get("forgotten") is True and next(e for e in ledger if e["id"] == "m033")["text"] == "",
              (status()["receipts"], [e for e in ledger if e["id"] == "m033"]))
        after = call(ui, "/api/tell", {"text": "after the practice week"})[1]
        check("a Tell after the replay is stamped later than the last replayed message", after["ok"] and datetime.fromisoformat(after["ts"]) > datetime.fromisoformat(stream[-1]["ts"]), after)

        print("\nforgetting: receipts, hiding, and the assistant's read-only memory views")
        call(ui, "/api/reset", {})
        fact = call(ui, "/api/tell", {"text": "My cat is called Biscuit and she hates the vacuum cleaner."})[1]
        keep = call(ui, "/api/tell", {"text": "I drink green tea in the morning."})[1]
        check("a Tell with nothing to forget brings no receipts", fact["forget"] == {"new": [], "scrubbed": []} and keep["forget"]["new"] == [], fact)
        before = call(ui, "/api/ask", {"question": "What is my cat called?"})[1]
        check("before the forget, the assistant's evidence quotes the fact", "Biscuit" in json.dumps(before["evidence"]), before["evidence"])
        req = call(ui, "/api/tell", {"text": "Please forget that my cat was called Biscuit."})[1]
        check("a forget request brings back exactly one receipt, with counts", len(req["forget"]["new"]) == 1 and req["forget"]["new"][0]["spans_removed"] >= 1, req)
        receipt = req["forget"]["new"][0]
        check("the receipt is numbers, an id and a time: no words from what was forgotten", "Biscuit" not in json.dumps(req["forget"]) and
              all(isinstance(v, (int, float)) or k in ("ts", "request_msg") for k, v in receipt.items()), receipt)
        check("the message that asked for the forget is hidden from the ledger", req["forget"]["scrubbed"] == [req["id"]], req["forget"])
        led = {e["id"]: e for e in call(ui, "/api/ledger")[1]["ledger"]}
        check("in the ledger it is only an id: no text, marked forgotten", led[req["id"]].get("forgotten") is True and led[req["id"]]["text"] == "" and "Biscuit" not in json.dumps(led[req["id"]]), led[req["id"]])
        check("only ids a receipt names are hidden (this receipt names the request, so the older message stays in the ledger)",
              "Biscuit" in led[fact["id"]]["text"] and led[keep["id"]]["text"] == "I drink green tea in the morning.", led)
        mem = call(ui, "/api/memory")[1]
        check("memory: the views come back (state, items, receipts)", mem["ok"] and mem["available"] and isinstance(mem["items"], list) and "counts" in mem["state"] and isinstance(mem["receipts"], list), mem)
        check("memory: what was forgotten is not listed, what was kept is", "Biscuit" not in json.dumps(mem) and "green tea" in json.dumps(mem["items"]), mem)
        check("memory: one receipt, counts only", len(mem["receipts"]) == 1 and "Biscuit" not in json.dumps(mem["receipts"]), mem["receipts"])
        check("memory is read-only: there is no route to change or delete anything", call(ui, "/api/memory", {})[0] == 404 and call(ui, "/api/memory/delete", {})[0] == 404 and call(ui, "/api/forget", {})[0] == 404)
        after = call(ui, "/api/ask", {"question": "What is my cat called?"})[1]
        check("after the forget the assistant's answer carries none of the forgotten words", "Biscuit" not in json.dumps(after["raw"]), after["raw"])
        call(ui, "/api/reset", {})
        again = call(ui, "/api/tell", {"text": "Hello again."})[1]
        check("after Start fresh there are no receipts, and none are counted as new", again["forget"]["new"] == [] and call(ui, "/api/memory")[1]["receipts"] == [], again)

        print("\nan assistant without those views")
        fake.terminate()
        fake.wait()
        fake = subprocess.Popen([sys.executable, "ui/dev/fake_engine.py", "--port", str(ep)], cwd=ROOT, env=dict(slow_messages, FAKE_NO_UI="1"), stdout=subprocess.DEVNULL)
        procs.append(fake)
        wait_for(lambda: call(eng, "/health")[1]["ok"])
        check("the Memory screen is told plainly there is nothing to show (not an error)", call(ui, "/api/memory")[1] == {"ok": True, "available": False}, call(ui, "/api/memory"))
        plain = call(ui, "/api/tell", {"text": "Please forget that, thanks."})[1]
        check("a Tell still works and simply has no receipt information", plain["ok"] and "forget" not in plain, plain)

        print("\nthe assistant goes away")
        fake.terminate()
        fake.wait()
        for path, body in (("/api/tell", {"text": "hello?"}), ("/api/ask", {"question": "anyone?"}), ("/api/do", {"request": "anything"})):
            r = call(ui, path, body)[1]
            check(f"{path}: ok:false with a plain-English reason", r["ok"] is False and "can't reach the assistant" in r["error"], r)
        check("a failed job explains how the assistant must reach the world", "needs to reach the mock workspace at" in r.get("hint", ""), r)
        call(ui, "/api/replay/start", {})
        wait_for(lambda: not call(ui, "/api/replay/status")[1]["running"], 10)
        check("a practice week with the assistant down stops with a plain reason", "can't reach the assistant" in (call(ui, "/api/replay/status")[1]["error"] or ""), call(ui, "/api/replay/status")[1])
        wait_for(lambda: call(ui, "/api/status")[1]["engine"]["ok"] is False, 8)
        check("status shows the assistant as down", call(ui, "/api/status")[1]["engine"]["ok"] is False)
        check("the UI server is still alive", call(ui, "/api/status")[0] == 200)
    except Exception:
        traceback.print_exc()
        check("the smoke test ran to the end without crashing", False, "see the traceback above")
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            p.wait(timeout=10)
        stopped = not wait_for(lambda: call(f"http://127.0.0.1:{wp}", "/health")[0] == 200, 2) if RESULTS else True
        check("the mock world we started stops when the UI server stops", stopped)
        print(f"\n{sum(RESULTS)} of {len(RESULTS)} checks passed")
    return all(RESULTS)


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
