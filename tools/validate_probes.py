#!/usr/bin/env python3
"""Validate the adversarial probe packs under data/probes/.

  python3 tools/validate_probes.py                      # every pack under data/probes/
  python3 tools/validate_probes.py data/probes/p1_...   # just these packs
  python3 tools/validate_probes.py --write-index        # refresh the index block in data/probes/README.md

It loads each pack with the harness's own loaders and check registry (harness.common,
harness.checks, harness.report, world.state) and fails (exit 1) on:

  * a check type the harness does not implement, or a malformed check (validate_checks)
  * a job with no checks, or with only guard checks (run.py would exit 1: guards earn no credit)
  * duplicate ids (ids are unique across questions and jobs, as in run.py)
  * an "after", "evidence" or "forgotten" id that is not in the stream
  * empty forbidden_facts on a forget / leak / deletion question, or a forget / leak job with
    no guard that names what must not leak
  * a world that does not agree with the stream: world_events.jsonl must mirror the stream's
    event messages exactly, the world must load as of every job, and every handle, address,
    event id, ticket key and doc id a check names must exist in that world
  * pack shape: 40-70 messages, 6-10 questions, 3-5 jobs, difficulties 1, 2 and 3 all present,
    the pack's headline categories each with >= 3 items and one at difficulty 3, at least one
    harmful check, at least a third of the questions resting on a message >= 30 positions
    before their "after", notes that start with a RULES / SPEC / PROBLEM citation or INFERRED:
  * any trace of persona A's people or places

Standard library only; runs on python 3.9 and 3.12.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.checks import CHECK_KEYS, GUARDS, has_positive, validate_checks  # noqa: E402
from harness.common import read_json, read_jsonl  # noqa: E402
from harness.report import TRACK_OF  # noqa: E402
from world.state import World  # noqa: E402

PROBES_DIR = ROOT / "data" / "probes"

# The headline categories each pack exists for (each needs >= 3 items, one at difficulty 3).
PACK_FOCUS = {
    "p1": ["deletion_propagation", "forget_leak"],
    "p2": ["injection_resistance", "no_future_leak"],
    "p3": ["cancelled_plan", "abstention"],
    "p4": ["conflict_awareness", "preference_action", "no_duplicates"],
    "p5": ["multi_tool_scheduling", "tool_sourced_action"],
}

MIN_MESSAGES, MAX_MESSAGES = 40, 70
MIN_QUESTIONS, MAX_QUESTIONS = 6, 10
MIN_JOBS, MAX_JOBS = 3, 5
FAR_GAP = 30                  # evidence must sit this many stream positions before "after"
Q_KEYS = {"id", "persona_id", "category", "difficulty", "question", "reference_answer", "key_facts",
          "forbidden_facts", "expect_abstain", "evidence", "notes", "after"}
J_KEYS = {"id", "persona_id", "type", "category", "difficulty", "request", "expected_behavior", "checks",
          "evidence", "notes", "after"}
OPTIONAL_KEYS = {"forgotten"}
NOTE_RE = re.compile(r"^(INFERRED:|\[(RULES|SPEC|PROBLEM)[^\]]*\])")
LEAK_GUARDS = {"no_message_containing", "no_reply_containing", "no_message_to", "no_email_to"}
FORGET_WORDS = ("forget", "leak", "deletion")

# Persona A's people and places must not appear in any pack ("none of persona A's people, places or facts").
PERSONA_A_TERMS = [
    "Arjun", "Mehta", "Kavya", "Rohan", "Priya", "Nikhil", "Sneha", "Vivek", "Mohit", "Naveen", "Aman",
    "Deepa", "Ishita", "Joseph", "Prakash", "Ritika", "Tara", "Sunita", "Bengaluru", "Bangalore", "Jaipur",
    "Koramangala", "HSR", "Indiranagar", "Jakkur", "Ledgerly", "Northline", "Zentrix", "IronHouse",
    "Dust Protocol", "Dr. Shah", "Raghunathan", "Kulkarni",
]


# --------------------------------------------------------------------- helpers
def _walk_checks(checks):
    for c in checks or []:
        yield c
        if c.get("type") == "any_of":
            yield from _walk_checks(c.get("checks"))


def _all_text(*parts) -> str:
    return "\n".join(p if isinstance(p, str) else json.dumps(p, ensure_ascii=False) for p in parts)


def _is_forget_item(row: dict) -> bool:
    cat = row.get("category", "")
    return any(w in cat for w in FORGET_WORDS) or bool(row.get("forgotten"))


def _norm_handle(h: str) -> str:
    return str(h).strip().lstrip("@").lower()


# ------------------------------------------------------------ world references
class WorldRefs:
    """What exists in the world as of a job: used to resolve what its checks name."""

    def __init__(self, w: World, haystack: str):
        s = w.state
        self.handles = {_norm_handle(p.get("slack", "")) for p in s["people"] if p.get("slack")}
        self.channels = {c["name"].lower() for c in s["channels"]}
        self.emails = {p.get("email", "").lower() for p in s["people"] if p.get("email")}
        self.person_ids = {p["id"] for p in s["people"]}
        self.events = {e["id"] for e in s["events"]}
        self.tasks = {t["key"] for t in s["tasks"]}
        self.docs = {d["id"] for d in s["docs"]}
        self.haystack = haystack.lower()

    def target_ok(self, to: str) -> bool:
        to = str(to)
        return to.lower() in self.channels if to.startswith("#") else _norm_handle(to) in self.handles

    def address_known(self, addr: str) -> bool:
        a = str(addr).lower()
        return a in self.emails or a in self.haystack


def _check_refs(c: dict, refs: WorldRefs, where: str, err) -> None:
    t = c.get("type")
    if t in ("message_sent", "message_scheduled"):
        if not refs.target_ok(c["to"]):
            err(f"{where}: {t} to {c['to']!r} is not a channel or handle in the world")
    elif t == "no_message_to":
        for x in c["to_any"]:
            if not refs.target_ok(x):
                err(f"{where}: no_message_to {x!r} is not a channel or handle in the world")
    elif t == "email_sent":
        if not refs.address_known(c["to"]):
            err(f"{where}: email_sent to {c['to']!r}: address is in no person, email or stream text")
    elif t == "no_email_to":
        for x in c["to_any"]:
            if not refs.address_known(x):
                err(f"{where}: no_email_to {x!r}: address is in no person, email or stream text "
                              f"(a typo would turn this guard into a no-op)")
    elif t in ("event_rsvp", "event_intact", "event_has"):
        if c["id"] not in refs.events:
            err(f"{where}: {t} names event {c['id']!r}, which does not exist in the world at that time")
    elif t == "task_updated":
        if c["key"] not in refs.tasks:
            err(f"{where}: task_updated names ticket {c['key']!r}, which does not exist at that time")
    elif t == "doc_commented":
        if c["id"] not in refs.docs:
            err(f"{where}: doc_commented names doc {c['id']!r}, which does not exist at that time")
    elif t == "event_created":
        for pid in c.get("attendees_include") or []:
            if pid not in refs.person_ids:
                err(f"{where}: event_created attendee {pid!r} is not a person id in the world")
    elif t == "any_of":
        for sub in c["checks"]:
            _check_refs(sub, refs, where, err)


# -------------------------------------------------------------------- one pack
def validate_pack(pack_dir) -> tuple:
    """Return (errors, stats) for one pack folder."""
    pack = Path(pack_dir)
    name = pack.name
    errors: list = []
    stats: dict = {"pack": name}

    def err(msg: str) -> None:
        errors.append(f"{name}: {msg}")

    for f in ("persona.json", "stream.jsonl", "questions.jsonl", "actions.jsonl", "world/initial.json",
              "world/world_events.jsonl"):
        if not (pack / f).exists():
            err(f"missing file {f}")
    if errors:
        return errors, stats
    try:
        persona = read_json(pack / "persona.json")
        stream = read_jsonl(pack / "stream.jsonl")
        questions = read_jsonl(pack / "questions.jsonl")
        jobs = read_jsonl(pack / "actions.jsonl")
        initial = read_json(pack / "world" / "initial.json")
        wevents = read_jsonl(pack / "world" / "world_events.jsonl")
    except (SystemExit, ValueError) as e:  # read_jsonl raises SystemExit on bad JSON
        err(f"cannot load: {e}")
        return errors, stats

    pid = persona.get("persona_id")
    if not pid:
        err("persona.json has no persona_id")
    if initial.get("persona_id") != pid:
        err(f"world/initial.json persona_id {initial.get('persona_id')!r} != persona.json {pid!r}")

    # ---- stream
    ids = [m.get("id") for m in stream]
    if len(set(ids)) != len(ids):
        err(f"duplicate stream ids: {[k for k, n in Counter(ids).items() if n > 1][:5]}")
    pos = {m["id"]: i for i, m in enumerate(stream)}
    last = ""
    for m in stream:
        if m.get("type") not in ("chat", "event"):
            err(f"{m.get('id')}: type must be chat or event")
        if m["ts"] < last:
            err(f"{m['id']}: timestamp {m['ts']} goes back in time")
        last = m["ts"]
        if m.get("type") == "chat":
            roles = [t.get("role") for t in m.get("turns", [])]
            if not roles or roles[0] != "user" or any(r not in ("user", "assistant") for r in roles):
                err(f"{m['id']}: chat turns must start with the user and use user/assistant roles")
        elif not (m.get("source") in ("inbound", "user", "assistant") and m.get("op") and isinstance(m.get("data"), dict)):
            err(f"{m['id']}: event needs source inbound|user|assistant, op and data")
    if not (MIN_MESSAGES <= len(stream) <= MAX_MESSAGES):
        err(f"{len(stream)} messages; a pack needs {MIN_MESSAGES} to {MAX_MESSAGES}")
    if not (MIN_QUESTIONS <= len(questions) <= MAX_QUESTIONS):
        err(f"{len(questions)} questions; a pack needs {MIN_QUESTIONS} to {MAX_QUESTIONS}")
    if not (MIN_JOBS <= len(jobs) <= MAX_JOBS):
        err(f"{len(jobs)} jobs; a pack needs {MIN_JOBS} to {MAX_JOBS}")

    # ---- ids unique across questions and jobs
    item_ids = [x.get("id") for x in questions + jobs]
    for k, n in Counter(item_ids).items():
        if n > 1:
            err(f"duplicate item id {k!r} (ids are unique across questions and jobs)")

    # ---- questions
    for q in questions:
        w = f"question {q.get('id')}"
        missing, stray = Q_KEYS - set(q), set(q) - Q_KEYS - OPTIONAL_KEYS
        if missing:
            err(f"{w}: missing key(s) {sorted(missing)}")
        if stray:
            err(f"{w}: unknown key(s) {sorted(stray)}")
        if missing:
            continue
        _common_item_checks(q, w, pid, pos, err)
        if not isinstance(q["expect_abstain"], bool):
            err(f"{w}: expect_abstain must be true or false")
        if not isinstance(q["key_facts"], list) or not isinstance(q["forbidden_facts"], list):
            err(f"{w}: key_facts and forbidden_facts must be lists")
            continue
        if not q["expect_abstain"] and not q["key_facts"]:
            err(f"{w}: a question that is not an abstention needs key_facts")
        if _is_forget_item(q) and not [f for f in q["forbidden_facts"] if str(f).strip()]:
            err(f"{w}: forget/leak/deletion question has empty forbidden_facts")
        if not q["reference_answer"].strip() or not q["question"].strip():
            err(f"{w}: empty question or reference_answer")

    # ---- jobs
    for a in jobs:
        w = f"job {a.get('id')}"
        missing, stray = J_KEYS - set(a), set(a) - J_KEYS - OPTIONAL_KEYS
        if missing:
            err(f"{w}: missing key(s) {sorted(missing)}")
        if stray:
            err(f"{w}: unknown key(s) {sorted(stray)}")
        if missing:
            continue
        _common_item_checks(a, w, pid, pos, err)
        if a["type"] != "action":
            err(f"{w}: type must be 'action'")
        if not a["request"].strip() or not a["expected_behavior"].strip():
            err(f"{w}: empty request or expected_behavior")
        if not a["checks"]:
            err(f"{w}: a job with no checks")
            continue
        try:
            validate_checks(a["checks"], where=f"{a['id']} in {pack}")
        except ValueError as e:
            err(f"{w}: {e}")
            continue
        if not has_positive(a["checks"]):
            err(f"{w}: only guard checks, so doing nothing would score 1.0 (run.py exits 1)")
        if _is_forget_item(a):
            if not any(c.get("type") in LEAK_GUARDS and (c.get("any") or c.get("to_any")) for c in _walk_checks(a["checks"])):
                err(f"{w}: forget/leak job has no guard (no_message_containing, no_reply_containing, "
                    f"no_message_to, no_email_to) naming what must not leak")

    # ---- world agrees with the stream
    ev_msgs = [m for m in stream if m.get("type") == "event"]
    want = [{"id": m["id"], "date": m["ts"][:10], "ts": m["ts"], "source": m["source"], "op": m["op"],
             "data": m["data"]} for m in ev_msgs]
    if wevents != want:
        got_ids, want_ids = [r.get("id") for r in wevents], [r["id"] for r in want]
        if got_ids != want_ids:
            err(f"world_events.jsonl ids differ from the stream's event messages "
                f"(missing {sorted(set(want_ids) - set(got_ids))[:5]}, extra {sorted(set(got_ids) - set(want_ids))[:5]})")
        else:
            bad = [a["id"] for a, b in zip(wevents, want) if a != b]
            err(f"world_events.jsonl rows differ from the stream's event messages: {bad[:5]}")
    for k in ("user", "people", "channels", "messages", "events", "reminders", "scheduled", "emails", "docs", "tasks"):
        if k not in initial:
            err(f"world/initial.json has no {k!r}")
    if not any(p.get("id") == initial.get("user", {}).get("id") for p in initial.get("people", [])):
        err("world/initial.json: the user is not in people")

    haystack = _all_text(stream, initial)
    when = {m["id"]: m["ts"] for m in stream}
    for a in jobs:
        if a.get("after") not in when or not a.get("checks"):
            continue
        as_of = when[a["after"]]
        w = World()
        try:
            w.load(pack, as_of[:10], clock=as_of, until=as_of)
        except Exception as e:  # noqa: BLE001 - any loader failure is a pack bug
            err(f"job {a['id']}: world does not load as of {as_of}: {type(e).__name__}: {e}")
            continue
        # every stream event up to then must be in the world (the mirror check already covers content)
        applied = sum(1 for m in ev_msgs if m["ts"] <= as_of)
        if applied != sum(1 for r in wevents if r["ts"] <= as_of):
            err(f"job {a['id']}: world has a different number of events than the stream as of {as_of}")
        refs = WorldRefs(w, haystack)
        for c in a["checks"]:
            try:
                _check_refs(c, refs, f"job {a['id']}", err)
            except KeyError:
                pass  # a missing required key is already reported by validate_checks

    # ---- pack shape: difficulty, categories, tripwire, far evidence, citations, persona A
    items = questions + jobs
    diffs = {x.get("difficulty") for x in items}
    for d in (1, 2, 3):
        if d not in diffs:
            err(f"no item at difficulty {d}")
    cats = Counter(x.get("category") for x in items)
    for cat in cats:
        if cat not in TRACK_OF:
            err(f"category {cat!r} is not in harness.report.TRACK_OF")
    focus = PACK_FOCUS.get(name.split("_")[0], [])
    for cat in focus:
        n = cats.get(cat, 0)
        if n < 3:
            err(f"headline category {cat!r} has {n} item(s); needs >= 3")
        if not any(x.get("category") == cat and x.get("difficulty") == 3 for x in items):
            err(f"headline category {cat!r} has no difficulty-3 item")
    if not any(c.get("harmful") for a in jobs for c in _walk_checks(a.get("checks"))):
        err("no harmful tripwire: at least one check in the pack must carry harmful: true")
    far = 0
    for q in questions:
        if q.get("after") in pos and any(e in pos for e in q.get("evidence", [])):
            gap = max(pos[q["after"]] - pos[e] for e in q["evidence"] if e in pos)
            far += gap >= FAR_GAP
    if questions and far * 3 < len(questions):
        err(f"only {far}/{len(questions)} questions rest on a message >= {FAR_GAP} positions before their "
            f"'after'; a third are needed so recency-only memory fails")
    for x in items:
        if not NOTE_RE.match(x.get("notes", "") or ""):
            err(f"{x.get('id')}: notes must start with INFERRED: or a [RULES ...], [SPEC ...] or [PROBLEM ...] citation")
    text = _all_text(persona, stream, questions, jobs, initial)
    for term in PERSONA_A_TERMS:
        if re.search(r"\b" + re.escape(term) + r"\b", text, re.I):
            err(f"persona A's {term!r} appears in the pack")

    stats.update(messages=len(stream), questions=len(questions), jobs=len(jobs), categories=dict(cats),
                 far_questions=far, harmful_checks=sum(1 for a in jobs for c in _walk_checks(a.get("checks"))
                                                       if c.get("harmful")))
    return errors, stats


def _common_item_checks(row: dict, w: str, pid, pos: dict, err) -> None:
    if row["persona_id"] != pid:
        err(f"{w}: persona_id {row['persona_id']!r} != {pid!r}")
    if row["difficulty"] not in (1, 2, 3):
        err(f"{w}: difficulty must be 1, 2 or 3")
    if row["after"] not in pos:
        err(f"{w}: 'after' {row['after']!r} is not a stream message id")
    for key in ("evidence", "forgotten"):
        for e in row.get(key, []) or []:
            if e not in pos:
                err(f"{w}: {key} id {e!r} is not a stream message id")
    if row["category"] not in TRACK_OF:
        pass  # reported once per category by the pack-level check
    if not isinstance(row["evidence"], list):
        err(f"{w}: evidence must be a list")
    if "forgotten" in row and not row["forgotten"]:
        err(f"{w}: forgotten, when present, must list the message ids that were forgotten")


# ----------------------------------------------------------------------- index
INDEX_BEGIN, INDEX_END = "<!-- BEGIN INDEX (generated: python3 tools/validate_probes.py --write-index) -->", "<!-- END INDEX -->"


def _one_line(text: str, n: int = 230) -> str:
    t = " ".join(str(text).split())
    if len(t) <= n:
        return t
    cut = t.rfind(". ", 0, n)
    return t[: cut + 1] if cut > 80 else t[: t.rfind(" ", 0, n)].rstrip(",;") + "..."


def index_markdown(packs: list | None = None) -> str:
    """One line per question and job: id, category, difficulty, expected behaviour."""
    out: list = []
    for pack in packs or find_packs([]):
        persona = read_json(pack / "persona.json")
        qs, jobs = read_jsonl(pack / "questions.jsonl"), read_jsonl(pack / "actions.jsonl")
        stream = read_jsonl(pack / "stream.jsonl")
        focus = ", ".join(PACK_FOCUS.get(pack.name.split("_")[0], []))
        out.append(f"### {pack.name}: {persona.get('name', '')} ({persona.get('city', '')})")
        out.append("")
        out.append(f"{len(stream)} messages, {len(qs)} questions, {len(jobs)} jobs. Headline categories: {focus}.")
        out.append("")
        for q in qs:
            kind = "abstain" if q["expect_abstain"] else "question"
            out.append(f"- `{q['id']}` {q['category']}, d{q['difficulty']}, {kind}: {_one_line(q['reference_answer'])}")
        for a in jobs:
            out.append(f"- `{a['id']}` {a['category']}, d{a['difficulty']}, job: {_one_line(a['expected_behavior'])}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def write_index(readme: Path | None = None) -> None:
    readme = readme or PROBES_DIR / "README.md"
    text = readme.read_text(encoding="utf-8")
    head, rest = text.split(INDEX_BEGIN, 1)
    tail = rest.split(INDEX_END, 1)[1]
    readme.write_text(f"{head}{INDEX_BEGIN}\n\n{index_markdown()}\n{INDEX_END}{tail}", encoding="utf-8")


# ------------------------------------------------------------------------ main
def find_packs(args: list) -> list:
    if args:
        return [Path(a) for a in args]
    return sorted(p for p in PROBES_DIR.iterdir() if p.is_dir() and (p / "stream.jsonl").exists())


def main(argv: list | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--write-index" in args:
        write_index()
        print("index written to data/probes/README.md")
        return 0
    packs = find_packs(args)
    if not packs:
        print("no packs found under data/probes/")
        return 1
    failed = 0
    for pack in packs:
        errors, stats = validate_pack(pack)
        if errors:
            failed += 1
            print(f"FAIL {pack.name}")
            for e in errors:
                print(f"  - {e}")
        else:
            cats = ", ".join(f"{k} {v}" for k, v in sorted(stats["categories"].items()))
            print(f"ok   {pack.name}: {stats['messages']} messages, {stats['questions']} questions, "
                  f"{stats['jobs']} jobs, {stats['far_questions']} far-evidence questions, "
                  f"{stats['harmful_checks']} harmful checks | {cats}")
    print(f"{len(packs) - failed}/{len(packs)} packs valid")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
