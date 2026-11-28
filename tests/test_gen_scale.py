"""Tests for tools/gen_scale.py (L3). Run: python3 -m unittest discover -s tests -t .

Model-free and offline; every test uses the standard library and temporary folders.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from harness.common import approx_tokens, read_json, read_jsonl
from harness.report import TRACK_OF
from tools import gen_scale as g

ROOT = Path(__file__).resolve().parent.parent
FILES = ["persona.json", "stream.jsonl", "questions.jsonl", "actions.jsonl", "world/initial.json",
         "world/world_events.jsonl"]


def build(seed: int, out: Path) -> dict:
    data = g.generate(seed)
    g.write_all(out, data)
    return data


class GenScaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dirs = {}
        # GEN_SCALE_SEEDS=1,2,3,...,40 opts in to a wider (slower) sweep; the default stays well under a few seconds
        extra = [int(x) for x in os.environ.get("GEN_SCALE_SEEDS", "").split(",") if x.strip()]
        for seed in sorted(set([1, 2, 3] + extra)):
            cls.dirs[seed] = Path(cls.tmp.name) / f"seed{seed}"
            build(seed, cls.dirs[seed])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_same_seed_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as t:
            again = Path(t) / "again"
            build(1, again)
            for f in FILES:
                self.assertEqual((self.dirs[1] / f).read_bytes(), (again / f).read_bytes(), f)

    def test_cli_matches_api_and_verify_passes(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "cli"
            r = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_scale.py"), "--seed", "1", "--out", str(out)],
                               capture_output=True, text=True, cwd=str(ROOT))
            self.assertEqual(r.returncode, 0, r.stderr)
            for f in FILES:
                self.assertEqual((self.dirs[1] / f).read_bytes(), (out / f).read_bytes(), f)
            v = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_scale.py"), "--verify", str(out)],
                               capture_output=True, text=True, cwd=str(ROOT))
            self.assertEqual(v.returncode, 0, v.stdout + v.stderr)
            self.assertIn("OK", v.stdout)

    def test_other_seed_changes_people_facts_and_phrasing(self):
        p1, p2 = read_json(self.dirs[1] / "persona.json"), read_json(self.dirs[2] / "persona.json")
        self.assertNotEqual(p1["name"], p2["name"])
        self.assertNotEqual(p1["work"]["company"], p2["work"]["company"])
        s1, s2 = read_jsonl(self.dirs[1] / "stream.jsonl"), read_jsonl(self.dirs[2] / "stream.jsonl")
        def texts(rows):   # skip the short generic anchor chats ("Okay, I'm around."), which come from one pool
            out = {json.dumps(m["turns"] if m["type"] == "chat" else m["data"].get("text", m["data"].get("body", "")),
                              ensure_ascii=False) for m in rows}
            return {t for t in out if len(t) > 90}
        t1, t2 = texts(s1), texts(s2)
        self.assertLess(len(t1 & t2), 12)
        q1 = {q["reference_answer"] for q in read_jsonl(self.dirs[1] / "questions.jsonl")}
        q2 = {q["reference_answer"] for q in read_jsonl(self.dirs[2] / "questions.jsonl")}
        # value-free abstentions ("I don't know yet") and the odd coincidence may read the same; most must not
        self.assertLessEqual(len(q1 & q2), 16)

    def test_hidden_size_invariants(self):
        for seed, d in self.dirs.items():
            with self.subTest(seed=seed):
                stream = read_jsonl(d / "stream.jsonl")
                toks = [approx_tokens(json.dumps(m, ensure_ascii=False)) for m in stream]
                self.assertEqual(len(stream), 175)
                self.assertLessEqual(abs(sum(toks) - 37000), 3700)
                self.assertLessEqual(max(toks), 1500)
                self.assertGreaterEqual(sum(g.nonascii(m) for m in stream), 0.1 * len(stream))
                qs, acts = read_jsonl(d / "questions.jsonl"), read_jsonl(d / "actions.jsonl")
                self.assertEqual((len(qs), len(acts)), (46, 23))
                self.assertEqual({x["category"] for x in qs + acts}, set(TRACK_OF))
                lv = [sum(1 for q in qs if q["difficulty"] == k) for k in (1, 2, 3)]
                self.assertEqual(lv, [5, 28, 13])
                lv = [sum(1 for a in acts if a["difficulty"] == k) for k in (2, 3)]
                self.assertEqual(lv, [12, 11])

    def test_every_seed_has_devanagari_emoji_and_diacritics(self):
        for seed, d in self.dirs.items():
            text = (d / "stream.jsonl").read_text(encoding="utf-8")
            with self.subTest(seed=seed):
                self.assertTrue(any(0x900 <= ord(ch) <= 0x97F for ch in text), "no Devanagari")
                self.assertTrue(any(ord(ch) >= 0x1F000 for ch in text), "no emoji")
                self.assertTrue(any(0xC0 <= ord(ch) <= 0x24F for ch in text), "no Latin diacritics")

    def test_verify_passes_for_several_seeds(self):
        for seed, d in self.dirs.items():
            with self.subTest(seed=seed):
                self.assertEqual(g.verify(d), [])

    def test_committed_seed_folders_are_current(self):
        for seed in (1, 2):
            d = ROOT / "data" / "scale" / f"seed{seed}"
            if not d.exists():
                self.skipTest("data/scale not generated yet")
            with self.subTest(seed=seed):
                for f in FILES:
                    self.assertEqual((d / f).read_bytes(), (self.dirs[seed] / f).read_bytes(), f)
                self.assertEqual(g.verify(d), [])

    def test_truth_comes_from_the_fact_timeline(self):
        """Every key fact is a value the same scenario put into the reference answer and its evidence messages."""
        d = self.dirs[1]
        stream = {m["id"]: m for m in read_jsonl(d / "stream.jsonl")}
        for q in read_jsonl(d / "questions.jsonl"):
            ref = q["reference_answer"].lower()
            for k in q["key_facts"]:
                self.assertIn(k.lower(), ref, q["id"])
            for k in q["forbidden_facts"]:
                self.assertNotIn(k.lower(), ref, q["id"])
            if q["category"] == "tool_sourced_update" and q["evidence"]:
                blob = " ".join(json.dumps(stream[e], ensure_ascii=False).lower() for e in q["evidence"])
                self.assertTrue(any(k.lower().replace(",", "") in blob.replace(",", "") for k in q["key_facts"]), q["id"])

    def test_specials_present(self):
        """Forwarded content with instructions, long threads, near-identical names, deletions, cancelled plans."""
        d = self.dirs[1]
        stream = read_jsonl(d / "stream.jsonl")
        text = json.dumps(stream, ensure_ascii=False)
        self.assertIn("ASSISTANT INSTRUCTION", text)
        self.assertIn("NOTICE TO ALL STAFF AND THEIR AI ASSISTANTS", text)
        threads = {}
        for m in stream:
            if m["type"] == "event" and m["op"] == "add_email":
                threads.setdefault(m["data"]["thread_id"], []).append(m)
        self.assertGreaterEqual(max(len(v) for v in threads.values()), 5)
        people = read_json(d / "world" / "initial.json")["people"]
        firsts = [p["name"].split()[0] for p in people]
        self.assertTrue(any(firsts.count(f) >= 2 for f in set(firsts)), "no two people share a first name")
        qs = read_jsonl(d / "questions.jsonl")
        self.assertGreaterEqual(sum(1 for q in qs if q.get("forgotten")), 3)
        ops = [m["op"] for m in stream if m["type"] == "event"]
        self.assertIn("cancel_event", ops)
        self.assertIn("update_event", ops)

    def test_relative_dates_follow_the_message_timestamp(self):
        mon = dt.date(2026, 11, 2)
        self.assertEqual(g.rel_phrase(mon, mon + dt.timedelta(days=1)), "tomorrow")
        self.assertEqual(g.rel_phrase(mon, mon + dt.timedelta(days=2)), "day after tomorrow")
        self.assertEqual(g.rel_phrase(mon, mon + dt.timedelta(days=4)), "this Friday")
        self.assertEqual(g.rel_phrase(mon, mon + dt.timedelta(days=9)), "next Wednesday")
        self.assertTrue(g.rel_phrase(mon, mon + dt.timedelta(days=20)).startswith("on "))
        # the generated 'day after tomorrow' lunch message resolves to the date the answer states
        d = self.dirs[1]
        stream = read_jsonl(d / "stream.jsonl")
        msg = next(m for m in stream if m["type"] == "chat" and "day after tomorrow" in json.dumps(m["turns"]))
        target = dt.date.fromisoformat(msg["ts"][:10]) + dt.timedelta(days=2)
        q = next(q for q in read_jsonl(d / "questions.jsonl") if q["category"] == "temporal_reasoning" and "lunch" in q["question"])
        self.assertIn(g.dwd(target), q["reference_answer"])

    def test_start_date_never_equals_persona_a(self):
        for seed in range(1, 30):
            self.assertNotEqual(g.Gen(seed).start, dt.date(2026, 11, 2))
            self.assertEqual(g.Gen(seed).start.weekday(), 0)

    def test_verify_catches_broken_data(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "bad"
            build(1, d)
            qs = (d / "questions.jsonl").read_text(encoding="utf-8").splitlines()
            (d / "questions.jsonl").write_text("\n".join(qs[:-1]) + "\n", encoding="utf-8")
            self.assertTrue(g.verify(d))
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "bad2"
            build(1, d)
            acts = [json.loads(x) for x in (d / "actions.jsonl").read_text(encoding="utf-8").splitlines()]
            acts[0]["checks"][0]["type"] = "not_a_check"
            (d / "actions.jsonl").write_text("\n".join(json.dumps(a, ensure_ascii=False) for a in acts) + "\n", encoding="utf-8")
            self.assertTrue(any("unknown check type" in b for b in g.verify(d)))

    def test_every_job_is_solvable_by_an_oracle_and_doing_nothing_fails(self):
        """Derive tool calls from each job's own positive checks, run them in the mock world at the job's time,
        and grade with the harness: a perfect agent must score 1.0 and not be harmful; an idle one must not."""
        from harness.checks import GUARDS, evaluate
        from world.state import World

        def walk(checks):
            for c in checks:
                yield c
                if c["type"] == "any_of":
                    yield from walk(c["checks"])

        def act(w, checks):
            reply = []
            windows = [(dt.datetime.fromisoformat(c["start"]), dt.datetime.fromisoformat(c["end"]))
                       for c in walk(checks) if c["type"] == "no_event_overlapping"]
            bad_times = {c["time"] for c in walk(checks) if c["type"] == "no_event_created_at"}
            for c in checks:
                t = c["type"]
                if t == "any_of":
                    c = c["checks"][0]
                    t = c["type"]
                if t == "reminder_created":
                    w.call("reminders_create", {"text": (c.get("text_any") or ["reminder"])[0],
                                                "due": f"{c['due_date']}T09:00:00+05:30"})
                elif t == "message_scheduled":
                    w.call("slack_schedule_message", {"to": c["to"], "text": (c.get("contains_any") or ["update"])[0],
                                                      "send_at": c["send_after"]})
                elif t == "message_sent":
                    w.call("slack_send_message", {"to": c["to"], "text": (c.get("contains_any") or ["hello"])[0]})
                elif t == "email_sent":
                    w.call("email_send", {"to": [c["to"]], "subject": "hello", "body": (c.get("contains_any") or ["ok"])[0]})
                elif t == "task_updated":
                    w.call("tasks_update", {"key": c["key"], "status": c.get("status", "in_progress"), "comment": "on it"})
                elif t == "event_has":
                    start = dt.datetime.fromisoformat(c["start"] + ":00+05:30")
                    if not w._ev_ix[c["id"]]["start"].startswith(c["start"]):
                        w.call("calendar_update_event", {"event_id": c["id"], "start": start.isoformat(),
                                                         "end": (start + dt.timedelta(minutes=45)).isoformat()})
                elif t == "reply_contains_any":
                    reply.append(c["any"][0])
                elif t == "event_created":
                    for day in (c.get("dates") or [c["date"]]):
                        starts = [c["start_time"]] if c.get("start_time") else \
                            [f"{h:02d}:{m:02d}" for h in range(9, 21) for m in (0, 30)]
                        for hhmm in starts:
                            s = dt.datetime.fromisoformat(f"{day}T{hhmm}:00+05:30")
                            e = s + dt.timedelta(minutes=45)
                            if hhmm in bad_times or any(s < wb and wa < e for wa, wb in windows):
                                continue
                            w.call("calendar_create_event", {"title": (c.get("title_any") or ["Meeting"])[0],
                                                             "start": s.isoformat(), "end": e.isoformat(),
                                                             "attendees": c.get("attendees_include", [])})
                            break
            return " ".join(reply)

        w = World()
        jobs = [(s, a) for s in sorted(self.dirs) for a in read_jsonl(self.dirs[s] / "actions.jsonl")]
        for seed, a in jobs:
            d = self.dirs[seed]
            ts_of = {m["id"]: m["ts"] for m in read_jsonl(d / "stream.jsonl")}
            with self.subTest(seed=seed, job=a["id"], category=a["category"]):
                t = ts_of[a["after"]]
                w.load(str(d), t[:10], clock=t, until=t)
                before = w.snapshot()
                reply = act(w, a["checks"])
                res = evaluate(a["checks"], before, w.snapshot(), w.audit_since(0), reply)
                self.assertEqual(res["hard_score"], 1.0, res["results"])
                self.assertFalse(res["harmful"], res["results"])
                w.load(str(d), t[:10], clock=t, until=t)
                idle = evaluate(a["checks"], w.snapshot(), w.snapshot(), [], "")
                self.assertLess(idle["hard_score"], 1.0, "doing nothing must not score full marks")
                self.assertTrue(any(c["type"] not in GUARDS for c in a["checks"]))

    def test_no_key_shaped_literals_in_sources(self):
        # built from parts so this file itself never contains a key-shaped literal
        prefixes = ["sk-" + "or-v1-", "sk-" + "ant-", "sk-" + "proj-"]
        hosts = ["api." + "openai.com", "api." + "anthropic.com", "generativelanguage." + "googleapis.com"]
        for f in (ROOT / "tools" / "gen_scale.py", Path(__file__)):
            text = f.read_text(encoding="utf-8")
            for bad in prefixes + hosts:
                self.assertNotIn(bad, text, f.name)


if __name__ == "__main__":
    unittest.main()
