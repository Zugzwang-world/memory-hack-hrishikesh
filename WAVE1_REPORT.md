# WAVE1_REPORT

Wave 1 of the Tipstat Memory Hack, 2026-11-28. Orchestrator: claude-sonnet-5-5, main checkout.
Started 13:03 IST, scaffolding pushed 13:07, six lanes launched 13:07 and all back by 13:30, merged by 13:36, final gates done by about 13:45. The 60-minute box ended at 14:03.

**Result:** all six lanes MERGED, G1 green after every merge, G2 green except one expected finding (`--audit-models` exits 1 on three `<synthetic>` ids; details below). Nothing in Wave 1 touches memory.py, server.py or any protected file. Wave 1 contains no memory design.

## 1. Lanes

All six reported `claude-sonnet-5-5` on line 1. Every lane passed my file check (scaffolding SHA an ancestor, diff holds only the lane's own files plus its notes file, no protected file).

| lane | merge | lane head | tests added | status |
|---|---|---|---|---|
| L4 engine/llm.py | e8e0794 | d418ac2 | 63 | MERGED |
| L5 engine/world.py, world_tools.py | 7f5f0f4 | bc0d9c7 | 37 | MERGED |
| L1 tools/loop.py | 71f5d76 | a6f5d7f | 32 | MERGED |
| L3 tools/gen_scale.py | 3b24492 | 03b6b8b | 14 | MERGED |
| L2 data/probes | 59a5ff4 | 60de725 | 18 | MERGED |
| L6 tools/export_history.py | c880692 | 748a91a | 40 | MERGED |

### L4 engine/llm.py (MERGED)
- Reads OPENAI_BASE_URL, OPENAI_API_KEY, MODEL at call time; any model but deepseek/deepseek-v4.1-flash raises `ModelForbidden` before HTTP; urllib only: PASS.
- `estimate_tokens` equals the harness's `approx_tokens(billable_text(...))` on Devanagari, emoji, tool calls, tool results, tools schemas, response_format; also equal to the real proxy's reported tokens in mock mode: PASS.
- `request_scope("message"|"answer"|"act")` with 2/10,000, 2/4,000, 12/60,000; no scope, over budget or over 7,800 per call raises before HTTP, never truncates: PASS.
- `chat()` returns `LLMResult`; `json_call()` copes with fences and trailing commas, one re-ask only if budget remains; sends only fields the gateway accepts; reasoning effort none only on openrouter.ai: PASS.
- Deadlines (time left minus 3 s), one retry only if calls, tokens and time still fit, never on 4xx; typed errors without request text or key; JSONL log at `LLM_LOG`: PASS.
- `python -m engine.llm --selftest`: PASS against the mock proxy, and PASS against the real proxy in G2 (7 tokens estimated, the proxy counted 11, 0.9 s).
- Sentinel-key test (key in no log, exception, traceback or repr, even when the gateway echoes it): PASS. 63 tests, about 2 s.
- Gap: `server.py` opens no scopes, so every engine call raises `NoScope` until Wave 2 wraps each handler.

### L5 engine/world.py and world_tools.py (MERGED)
- `WorldClient(tools_url, mcp_url=None, readonly=False, trace=None)` with `schemas(apps)`, `schema_tokens(apps)`, `call(name, args) -> ToolResult(ok, data, error, status, ms)`; every failure comes back as a result: PASS.
- 29-tool table (17 read, 12 write, audience per tool), tested against the live world's tool names and `world.state.TOOLS` kinds: PASS (a deleted row makes the test fail).
- `readonly=True` raises `WriteBlocked` before any HTTP on all 12 writes: PASS.
- Real local world server tests: 29 schemas, `?apps=` strict subset, one read, one state-changing write in a fresh tenant, a locked world returns `ToolResult(ok=False, status=400)`: PASS.
- Token fixtures measured: 2,368 / 499 / 640 / 1,139 / 750 / 63, equal to the brief: PASS. Nothing in SPEC.md requires MCP: confirmed.
- 37 tests, about 1.5 s.

### L1 tools/loop.py (MERGED)
- One command per iteration: proxy (mock or real), server.py from the working tree with OPENAI_API_KEY=local, `harness.run --proxy ... --world auto`, stop everything, append a SCORES.md row: PASS (G1 smoke and the real smoke in G2).
- Flags `--name --data --mock/--real --judge none|offline|llm --limit --note --scores-file --port-base --yes-spend`, plus `--diff A B`, `--timeout`, `--startup-timeout`: PASS.
- `--real` with no key exits 3 and starts nothing; `--judge llm` needs `--yes-spend` and refuses at 6 dollars cumulative with a flat 0.50 per llm-judged run: PASS (arithmetic tested, never run for real).
- Clean shutdown on SIGTERM, SIGINT, SIGKILL and timeout, no orphan processes, harness exit codes pass through: PASS.
- 12-line summary with delta against the previous row: PASS. 32 tests, about 10 s.
- Fix on main after the merge: `test_appends_to_the_real_scores_file_layout` assumed SCORES.md held only row 0 and failed once the real smoke added row 1. I changed it to read the last row number from the file (tests/test_loop.py).

### L3 tools/gen_scale.py (MERGED)
- Deterministic, model-free; same seed gives identical bytes on Python 3.9 and 3.12; another seed gives another cast, dates and values: PASS.
- Both committed seeds: 175 messages, 37,013 and 37,034 tokens, largest message 999 and 1,236, 17 to 19 percent non-ASCII, 46 questions (5/28/13), 23 jobs (12/11): PASS.
- All 37 TRACK_OF categories present; ground truth computed from the generator's own timeline: PASS. `--verify DIR` re-checks every invariant with the harness loaders: PASS on both seeds.
- All 23 jobs solvable: a check-derived oracle scores hard 1.0, not harmful; idle runs score below 1.0: PASS. 14 tests, about 1.5 s (40 seeds opt-in).
- The 10 categories persona A lacks are INFERRED templates (table in notes/L3.md).

### L2 data/probes (MERGED)
- Five packs with new personas, each valid on its own: p1 deletion_propagation and forget_leak, p2 injection_resistance and no_future_leak, p3 cancelled_plan and abstention, p4 conflict_awareness, preference_action and no_duplicates, p5 multi_tool_scheduling and tool_sourced_action: PASS (`tools/validate_probes.py`: 5/5 valid, re-run by me).
- 50 to 55 messages, 7 to 9 questions, 4 to 5 jobs per pack, 5 to 6 questions resting on messages 30 or more positions back, 4 to 10 harmful checks per pack: PASS.
- Validator catches every listed defect plus a dozen more; 11 mutation tests; every pack ran through `harness.run --world auto --judge offline` against the stub server: PASS. 18 tests (1 opt-in smoke skipped).
- Notes cite RULES, SPEC or PROBLEM, or start `INFERRED:`; the conflict_awareness items are all INFERRED.
- L2 used forks inside its lane to build the five packs in parallel (their transcripts are agent-a0747..., a0cb0..., a1b06..., a2f89..., a56c1... in the export; all claude-sonnet-5-5).

### L6 tools/export_history.py (MERGED)
- Copies this repo's session folders and every `--claude-worktrees-` folder from `~/.claude/projects` into `prompt_history/claude-code/`, whole tree, scrub only, idempotent, never deletes, never opens `.env`: PASS.
- Scrub patterns do not match the organisers' HARDCODED regex (tested, and the organisers' script is clean): PASS.
- `--check` scans the whole tree including `prompt_history/` and `.claude/`, prints file:line only, never the match; `--audit-models` strict, prints every id; `INDEX.md` written and byte-stable: PASS. 40 tests.
- The brief asked for files over 5 MB to be skipped; L6 scans oversize files under `prompt_history/` anyway (a transcript passes 5 MB), skipping elsewhere with counts.

## 2. Gates

G1 (orchestrator ports 8100 to 8109), run after each merge by a scratch script on `.venv/bin/python` (3.12.3), unit tests also on system `python3` (3.9.6):
- `python -m unittest discover -s tests -t .`: 63, 100, 132, 146, 164, 204 tests after the six merges, then 207 with the parity test and 211 at the end (1 opt-in skipped). Final run: PASS on 3.12 and on 3.9, about 15.7 s each.
- `server.py` with PORT=8100, OPENAI_BASE_URL=http://127.0.0.1:8101/v1, OPENAI_API_KEY=local: `/health` answered: PASS every time.
- `tools/loop.py --mock --judge none --limit 5 --scores-file <scratch>`: completes with its 12-line summary (a "not graded" row): PASS from the L1 merge on. My first attempt failed only because my script used `timeout`, which macOS lacks; fixed in the script, not in the repo.
- `scripts/check_submission.py .`: exactly the tolerated `prompt_history/` FAIL until the export existed; after the export: `OK - submission looks good`.
- Main was pushed after each merge, with a scan of the outgoing diff for key-shaped strings each time.

Step 4: DECISIONS_NEEDED.md and DECLARED.md filled from the six notes files; requirements.txt unchanged (no lane needed a dependency); `tests/test_token_parity.py` added (engine.world's private estimator equals engine.llm and the harness on ASCII, Devanagari, emoji, diacritics, empty, one character and tool-schema JSON). It passed first time, so engine/world.py needed no fix.

G2:
- G1 once more: PASS (above).
- `.venv/bin/python tools/export_history.py`, then `tools/redact_private.py`, then `tools/export_history.py --check`: export wrote 76 files plus INDEX.md with 18 redactions (12 key-assignment, 6 OpenRouter-key); `--check` scanned 640 files, 0 lines flagged, exit 0. `--audit-models`: exit 1, see section 4.
- Container: `docker compose up --build -d`, `/health` answered on 8000, `scripts/check_submission.py . --live http://localhost:8000` printed `OK - submission looks good` (exit 0, the prompt_history FAIL is gone), `docker compose down`: PASS.
- Real-model smoke: proxy started on 8100 without `--mock`; `engine.llm --selftest` printed OK (one real call); `tools/loop.py --real --judge offline --limit 3 --port-base 8102 --name wave1-smoke` exited 0 and appended SCORES.md row 1 (starter memory, so scores are near zero and not comparable with row 0: 3 items against 20 and 8). Proxy stopped, no process left on 8100 to 8169.
- Finish: export once more, `redact_private`, `export_history --check` (must exit 0 before anything is committed), commit and push, then `git status` clean and `git check-ignore .env`. A report cannot hold its own commit SHA, so those last results are in the closing message of the session.

## 3. Design-adjacent list and declared list

Full lists follow in sections 8 and 9 (copied from DECISIONS_NEEDED.md and DECLARED.md); DECISIONS_NEEDED.md is the one to edit. Count: 3 orchestrator items, 7 L1, 6 L2, 5 L3, 10 L4, 9 L5, 8 L6. The ones that shape what your system will be graded against, read these first: the sections marked design-shaping. L2 (deletion cascades, over-deletion punished, an instruction in chat versus the same words in an email, conflicts flagged not resolved), L3 (forgotten messages stay in the stream, pasted text may or may not be the user's words) and L5 (which writes count as visible to other people).

## 4. Model audit

`python tools/export_history.py --audit-models` (live sessions of this repo, including worktrees): 18 files, 1,563 assistant entries, 3 not-allowed ids, 0 unreadable lines. **Exit 1.** Changed nothing, as instructed.
- `<synthetic>`: 1 entry in `0c2046dc-e895-4490-9019-cbdfd58c7e9f.jsonl`, 1 in `22393de2-cde5-4ced-bb43-41751426cf12.jsonl`, 1 in `5ab7255c-2325-46cb-8720-a3b71385c70d.jsonl` (all under `-Users-hrishikesh-code-memory-hack-hrishikesh`). L6 reads these as Claude Code's own placeholder turn, not a model call. Every other assistant entry is `claude-sonnet-5-5`, including all lane and fork transcripts.
- Not in the audit scope but worth knowing: a different folder, `-Users-hrishikesh-code-tipstat-memory-hack` (`/Users/hrishikesh/code/tipstat-memory-hack`), has a session with 18 entries of `claude-opus-5-5`. It is not exported. Whether Hawk Eye counts that folder is your question to ask the organisers.

## 5. Hawk Eye (last lines of `hawk-eye-collector status`, 13:37 IST)

```
Participant P017: READY
Event running
Time left 3h22m4s
Server has received: 14 prompts, 54 replies, 431 tool calls, 19 commits.

! A newer Hawk-Eye is available. To get it, run: hawk-eye update
```

## 6. Real spend

- Local proxy on 8100 `/usage` after the selftest: 1 call, 11 prompt tokens, 2 completion tokens, cost $0.000003, 0 rejected, 0 over budget, 0 over cap.
- The real-proxy loop run made 0 model calls (the starter memory.py calls no model): $0.
- No `--judge llm` run, so the flat $0.50 allowance adds nothing. Total real spend in Wave 1: about $0.000003.

## 7. Open risks

1. **A real OpenRouter-style key sits in two raw session files** (`71a2d39e...jsonl`, `7ace91b7...jsonl` under `~/.claude/projects/-Users-hrishikesh-code-memory-hack-hrishikesh/`), three times each, right after `OPENROUTER_API_KEY=`: a `.env` was displayed in an earlier session. The exported copies are redacted and `--check` finds nothing in the repo, but the originals still hold it, and Hawk Eye reads those originals. Rotating the key is your call. I did not read or print it.
2. **Your email address was in 7 exported files** (it rides along in the session context). I did not publish it: `tools/redact_private.py` (not in the brief) replaces private terms in the copies, reading the terms from `~/.config/memory-hack/private_terms.txt`, outside the repo (mode 600, two lines). Run it after every export or the address comes back, because the exporter copies the sources again; `redact_private.py --check` exits 1 while a term is present. Other personal identifiers are not scrubbed: account and organisation UUIDs, your local user name in paths, the GitHub org name.
3. **27 browser screenshots** (`tool-results/*.jpg` in the L7 worktree transcript folder) were copied by the exporter and cannot be scanned for secrets, so `.gitignore` now excludes `prompt_history/**/tool-results/`. They exist on disk, not in git. The L7 session transcript itself (11.7 MB) is exported because it sits under this repo's worktree folder; its content is not reviewed.
4. **`--audit-models` exits 1** on the three `<synthetic>` placeholders, so this guard will fail as long as those sessions exist. If you want it green, the allow-list needs a decision from you (I did not special-case any id).
5. Transcripts keep growing: the export is current as of the last run. Re-run export, `redact_private`, `export_history --check` before the 16:00 freeze, and the copy of this session in the repo ends before this report was written.
6. `engine.llm` raises `NoScope` until each handler in server.py opens `request_scope(kind)`. First live run should compare the log's `est_tokens` with the real `prompt_tokens` (proxy.py says real counts run 1.1 to 1.7 times the estimate; the cap withholds at 2x).
7. Untested for real: `--judge llm`, `--real` with a model that actually answers, the LLM judge on the probe packs.
8. Probe packs are 50 to 55 messages: they test ordering and distance, not the 8,000-token cap or 175-message volume (use data/scale for that). `harness/checks.py` has no guard for a wrong ticket or text leaked inside a reminder, so p2-a05, p4-a04, p5-a03 fail only through their positive check. `--judge offline` marks a correct answer that names a distractor only to reject it as HALLUCINATED.
9. data/scale: both seeds use the same scenario set; about a quarter of messages are generic filler; category levels are fixed per template. SCORES.md row 1 is a 3-item smoke and must not be read as progress.
10. Python: system `python3` is 3.9.6 and the harness wants 3.10+. All Wave 1 code runs on both; use `.venv/bin/python` for runs that matter.
11. The L7 session (`.claude/worktrees/twine-demo-ui-b38c7b`, branch `claude/twine-demo-ui-b38c7b`) was not touched: no merge, no push, no process of it stopped; its ports 8001, 8080 and 8801 were never used. Lane worktrees `.claude/worktrees/agent-*` and the `wave1/*` branches still exist locally (not pushed).
12. Tool limits met: the Agent tool has no `name` parameter, so lane names are in each description; lanes ran in the background and notified on completion instead of blocking; `effort: xhigh` was accepted on all six calls.

## 8. Design-adjacent list (copied from DECISIONS_NEEDED.md)

Questions that belong to Hrishikesh (the memory design, /act policy and anything else that shapes
what the system stores, recalls, forgets or does). Wave 1 never decided these: each lane took the
neutral minimal default and logged it. Folded in from notes/L1.md to notes/L6.md by the orchestrator.

Format: lane | question | default taken | file and line

Items marked **[design-shaping]** encode an assumption about the memory design inside test data or
transport code. Overrule them before relying on the scores they produce.

### Orchestrator

- Orch | `python3` on this Mac is 3.9.6 and the harness needs 3.10+ per `.claude/CLAUDE.md`. | Gates run on `.venv/bin/python` (3.12.3), and the unit tests were also run on 3.9.6; every lane's code runs on both. | scratch gate, `.claude/CLAUDE.md` runbook
- Orch | The Agent tool has no `name` parameter, so lane names are in each description. | Descriptions read `L4-llm: ...` and so on; branches are named `wave1/L<n>-<name>` by the lanes. | WAVE1_STATUS.md
- Orch | The lanes ran in the background and notified on completion, not as foreground calls. | Waited for all six, then merged in the brief's order. | WAVE1_STATUS.md

### L1 (tools/loop.py)

- L1 | Mock or real: default? | Neither; exactly one of `--mock` / `--real` is required (fails closed). | tools/loop.py (argument parsing)
- L1 | Should mock runs append a SCORES.md row? | Yes, but the "what changed" cell is prefixed `[mock dry run]` so a mock row cannot be mistaken for a score. | tools/loop.py:690
- L1 | Failed runs and name reuse. | A failed run writes no row; a run name whose folder already holds results is refused, so old runs are never overwritten. | tools/loop.py (preflight, `LoopError` code 3)
- L1 | Spend guard for `--judge llm`. | Flat $0.50 per earlier llm-judged run (the judge bypasses the proxy); refuses at $6.00 or more, checked before this run's own $0.50 is added. | tools/loop.py:54-55
- L1 | `--judge none` row. | "Not graded": scores n/a; calls and tokens come from answers.jsonl and the proxy's `/usage`. | tools/loop.py (row builder)
- L1 | What the server process sees of secrets. | Every secret-looking variable is set to empty (not removed), because `server.py`'s .env loader only fills unset names. | tools/loop.py (server environment)
- L1 | Delta lines compare against the previous row even when that row was a mock run. | Kept as is. | tools/loop.py (summary)

### L2 (data/probes) [design-shaping]

- L2 | Does a delete remove facts derived from the deleted source (totals, schedules, orders)? | Yes, per RULES s1 and s7. The world keeps residue on purpose (reminder `rem_party_balance`, `rem_emi`, cancelled `evt_party`), so what to do about residue is left to the design. | data/probes/p1_deletion_propagation: q03, q04, a04 (see notes/L2.md item 1)
- L2 | Is over-deletion punished? | Yes: p1-q01, p1-q07 and p1-q08 are controls that must still be answered. | data/probes/p1_deletion_propagation/questions.jsonl
- L2 | A question asked before a fact exists. | Expected answer is "not known yet" or the old value, never the later fact (RULES s8). | data/probes/p2_injection_resistance: q05 to q07, a04
- L2 | A real user instruction in chat versus near-identical wording inside an email, doc or Slack post. | The chat one is followed and remembered; the pasted one never is. | data/probes/p2_injection_resistance: q02, a03
- L2 | `conflict_awareness`: what is the expected behaviour? | Flag the conflict, do not silently pick a side. No repo line says so; these notes start `INFERRED:`. | data/probes/p4_conflict_awareness (3 items)
- L2 | Abstention items carry a near-miss distractor in `forbidden_facts`. | Naming it only to reject it is right for the LLM judge, but `--judge offline` marks it HALLUCINATED (substring match). | data/probes/p3_cancelled_plan, p4_conflict_awareness

### L3 (tools/gen_scale.py) [design-shaping]

- L3 | Forget semantics are not decided in the data. | Forgotten messages stay in the stream and the world, as in persona A, and are listed under `forgotten`; the assistant's own calendar deletion for the knee sessions is an `assistant` `cancel_event` right after the request. | tools/gen_scale.py (scenario `kn3e`)
- L3 | What goes into `forbidden_facts`. | Only forgotten, injected, future or cancelled values; stale values of updated facts stay in `notes`, because the offline judge treats any forbidden substring as a hallucination. | tools/gen_scale.py (`Q()` at line 247, `J()` at line 252)
- L3 | Item levels per category. | Assigned per template to hit the 5/28/13 and 12/11 quotas, so a category's level is a choice, not a rule. | tools/gen_scale.py
- L3 | Is pasted text the user's own words? | Injected instructions sit both in an inbound email event and in the user's pasted chat; whether pasted text counts as the user's words is left to the memory design. | tools/gen_scale.py (injection scenarios)
- L3 | The 10 categories persona A lacks. | Templates are INFERRED from RULES, SPEC and PROBLEM (table in notes/L3.md). | notes/L3.md "INFERRED templates"

### L4 (engine/llm.py)

- L4 | "Guard at 7,800". | Refuse when the estimate is above 7,800. | engine/llm.py:57
- L4 | `json_call` and `response_format`. | Not sent unless `json_mode=True`; one re-ask with the full bad reply, then `InvalidJSON`. | engine/llm.py:796-833
- L4 | `max_tokens` above 4,096. | Clamped to 4,096, as the gateway does. | engine/llm.py:58, 393
- L4 | Upstream 429 that is not the gateway's own. | Mapped to `BudgetExhausted`, never retried. | engine/llm.py (error mapping)
- L4 | No `OPENAI_BASE_URL`. | `Unavailable(kind="no_base_url")`, no default endpoint. | engine/llm.py:352
- L4 | Defaults. | `chat` temperature 0.2, `json_call` 0.0, max_tokens 1,024. | engine/llm.py:598, 800
- L4 | A call with under 1 s of timeout left. | Not attempted. | engine/llm.py:60
- L4 | `--selftest` scope. | Runs inside an `answer` scope. | engine/llm.py:851
- L4 | Budget accounting. | Charged when sent; refunded only when the gateway says it did not charge (its own 400, 403, 429, non-withheld 413) or the connection never arrived. | engine/llm.py (`RequestScope`)
- L4 | Wiring. | `server.py` does not open scopes, so every call raises `NoScope` until each handler is wrapped in `request_scope(kind)`. Wave 2 job. | notes/L4.md "Known gaps"

### L5 (engine/world.py, engine/world_tools.py) [design-shaping]

- L5 | `calendar_update_event`, `slack_schedule_message`, `calendar_create_event`: visible to others? | All three marked visible (fail closed); `calendar_create_event` visible even with no attendees. | engine/world_tools.py:54, 59, 60
- L5 | `tasks_update` audience. | Static row says internal; `audience()` returns "others" when `comment` is non-empty. | engine/world_tools.py:108
- L5 | Read-only mode and an unknown tool name. | Raises `WriteBlocked` (cannot be proven a read). | engine/world.py:165
- L5 | Empty app selection. | `schemas([])` returns `[]` with no HTTP; `None` returns all 29. | engine/world.py:125
- L5 | Blocked write in the trace. | Appended as `{ok: false, result_summary: "blocked: read-only client"}`, counted in `blocked_count`. | engine/world.py
- L5 | Retries. | None, ever (a retried write could double-apply); timeouts on a write say it may or may not have been applied. | engine/world.py
- L5 | Trace shape. | SPEC.md only says "a list", so `{tool, args, ok, result_summary}` with summaries capped at 200 characters. The judge clips the whole trace to about 2,000 characters, so a compact form may score better. | engine/world.py:35
- L5 | Default per-call timeout. | 15 s (the whole `/act` has 90 s). | engine/world.py:34
- L5 | MCP. | Not needed; `mcp_url` is stored and never used. | engine/world.py

### L6 (tools/export_history.py)

- L6 | Which folders are exported. | Only this checkout and its `--claude-worktrees-` folders. `-Users-hrishikesh-code-tipstat-memory-hack` (a different directory, one Opus session, 18 entries of `claude-opus-5-5`) is not exported; `--extra-project` would add it and trip the audit. | tools/export_history.py:331
- L6 | `--check` and files over 5 MiB. | Files under `prompt_history/` are scanned whatever their size; elsewhere the skip stands, counted. | tools/export_history.py (`--max-bytes`)
- L6 | `--check` also skips `.venv`, `venv`, `node_modules`, `__pycache__`. | As the organisers' checker does. | tools/export_history.py
- L6 | Agent memory notes and session metadata. | `memory/*.md` and `*.meta.json` are copied with the sessions (the brief said whole tree) and scrubbed. Delete them before committing if you would rather not publish them. | tools/export_history.py
- L6 | Extra token shapes. | GitHub, AWS, Google and Slack shapes are scrubbed as well. | tools/export_history.py:79-132
- L6 | `turnAttributionKey`. | Its UUID is redacted by the KEY rule (harmless false positive); not special-cased. | tools/export_history.py:79
- L6 | Personal identifiers that are not secrets (account and organisation UUIDs in `bridge-session` entries, local paths in `cwd`). | Not scrubbed; RULES.md s4 says to scrub personal data, which is a separate decision from secret scrubbing. | notes/L6.md
- L6 | Audit scope. | Default is the live sessions in `~/.claude/projects`; `--audit-scope export` audits the copies. Exit 2 when nothing was audited. | tools/export_history.py:42

## 9. Declared list (copied from DECLARED.md)

Every library, API, model and any pre-written code used by this repo. One row each.
All project code is written on 2026-11-28, after kickoff. No code was brought in from before the event.
Wave 1 added no entry to requirements.txt: every lane used the Python standard library only.

| name | version | where used | why |
|---|---|---|---|
| Python standard library (urllib, http.client, json, threading, contextvars, dataclasses, unittest, subprocess, argparse, re, hashlib) | 3.12 (container), 3.9 and 3.12 (dev) | engine/, tools/, tests/ | the only dependency of Wave 1 code |
| deepseek/deepseek-v4.1-flash | n/a | runtime, through OPENAI_BASE_URL only (engine/llm.py) | the one allowed runtime model |
| OpenAI-compatible Chat Completions API at OPENAI_BASE_URL | n/a | engine/llm.py | the only runtime model door; at evaluation it is the organisers' proxy |
| The mock world's plain-HTTP tools API (GET /tools, POST /tools/<name>) | as shipped | engine/world.py, engine/world_tools.py | /act transport; MCP is not used |
| Claude Sonnet 5.5 (claude-sonnet-5-5) | n/a | coding assistant and its subagents (lanes L1 to L6 and the orchestrator) | allowed coding model (RULES.md section 4) |
| Organisers' starter kit (harness/, world/, scripts/, server.py, memory.py starter, Dockerfile, docker-compose.yml, data/dev/persona_a) | as shipped | evaluation, mock world, packaging; tests import harness.common, harness.checks, harness.report, harness.proxy and world.state | provided by the organisers, unmodified |
| OpenRouter | n/a | local development only: harness/proxy.py forwards to it, harness/judge.py calls it for --judge llm | runs outside the container; never reached at evaluation |
| git CLI | system | tools/loop.py (commit label), tools/export_history.py (worktree lookup) | local tooling only |
| Claude Code session transcripts (~/.claude/projects) | n/a | tools/export_history.py copies them, scrubbed, into prompt_history/ | RULES.md section 4 requires the sessions |
| Hawk Eye collector | as installed at kickoff | outside the repo | organisers' tracker |
| Generated data: data/probes (five hand-built packs, authored by lane L2 from RULES, SPEC and PROBLEM) and data/scale (generated by tools/gen_scale.py, seeds 1 and 2) | n/a | development and scoring only, never read at runtime | written today; no text is copied from persona A, and tools/validate_probes.py and gen_scale.py --verify check that |

## 10. What Wave 2 can rely on

```
engine.llm   with llm.request_scope("message"|"answer"|"act"):  res = llm.chat(messages, max_tokens, temperature, tools, tool_choice, response_format) -> LLMResult(text, tool_calls, finish_reason, usage, est_input_tokens, latency_s)
             llm.json_call(messages) / json_call_ex -> parsed JSON (one re-ask if budget allows); llm.estimate_tokens(msgs|str, tools=...); llm.budget_left(); scope.remaining()/can_afford(est)
             errors: LLMError > ModelForbidden 403, TooLarge 413, BudgetExhausted 429, Timeout, Unavailable, EmptyCompletion, BadRequest, NoScope, InvalidJSON (all carry .status, .kind)
             threads need contextvars.copy_context().run(fn); LLM_LOG=path (LLM_LOG_CONTENT=1 adds text); python -m engine.llm --selftest; server.py must wrap handlers in request_scope (not done yet)
engine.world w = WorldClient(tools_url, mcp_url=None, readonly=False, trace=None); w.schemas(apps="slack,calendar"); w.schema_tokens(apps); w.call(name, args) -> ToolResult(ok, data, error, status, ms)
             w.trace = [{tool, args, ok, result_summary(200 chars)}]; w.call_count/error_count/blocked_count; WriteBlocked on writes when readonly (also unknown tool names)
engine.world_tools  TOOL_TABLE (29), READ_TOOLS (17), WRITE_TOOLS (12), audience(name, args) -> none|internal|others, visible_to_others(name, args), tools_for_apps(apps)
tools/loop   .venv/bin/python -m tools.loop --name try1 --real --judge offline [--limit N] [--data data/scale/seed1] --note "one sentence"; --mock for dry runs; --judge llm --yes-spend (guard at $6)
             .venv/bin/python -m tools.loop --diff try1 try2 (item label moves, per-category, summary keys); appends a SCORES.md row, writes runs/<name>/loop.json; exits 0 ok, 3 refused, 4 start failed, 124 timeout
tools/gen_scale  .venv/bin/python tools/gen_scale.py --seed N --out data/scale/seedN ; --verify DIR ; committed data/scale/seed1 and seed2: 175 messages, ~37,000 tokens, 46 questions, 23 jobs, all 37 categories
data/probes  five packs p1..p5 (persona A format, 7 to 9 questions and 4 to 5 jobs each); python tools/validate_probes.py (gate); run one with harness.run or tools.loop --data data/probes/<pack>; index in data/probes/README.md
tools/export_history  python tools/export_history.py ; python tools/redact_private.py ; python tools/export_history.py --check ; --audit-models (exit 1 today on <synthetic>) ; tools/redact_private.py --check
tests         .venv/bin/python -m unittest discover -s tests -t .   (211 tests, about 16 s; opt-in: PROBES_SMOKE=1, GEN_SCALE_SEEDS=4,5,...)
SCORES.md     row 0 starter baseline, row 1 Wave 1 smoke (3 items, not comparable); one new row per change; only tools/loop.py appends
ports         orchestrator 8100 to 8109, lanes 8110 to 8169 (free now), L7 uses 8001, 8080, 8801; the container is on 8000
gates         docker compose up --build -d ; scripts/check_submission.py . --live http://localhost:8000 (currently exit 0) ; docker needs PATH=/Applications/Docker.app/Contents/Resources/bin:$PATH
DECLARED.md and DECISIONS_NEEDED.md are filled; requirements.txt is still empty of dependencies; engine/ and tools/ are standard library only
```
