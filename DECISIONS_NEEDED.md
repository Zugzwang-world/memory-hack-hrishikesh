# DECISIONS_NEEDED

Questions that belong to Hrishikesh (the memory design, /act policy and anything else that shapes
what the system stores, recalls, forgets or does). Wave 1 never decided these: each lane took the
neutral minimal default and logged it. Folded in from notes/L1.md to notes/L6.md by the orchestrator.

Format: lane | question | default taken | file and line

Items marked **[design-shaping]** encode an assumption about the memory design inside test data or
transport code. Overrule them before relying on the scores they produce.

## Orchestrator

- Orch | `python3` on this Mac is 3.9.6 and the harness needs 3.10+ per `.claude/CLAUDE.md`. | Gates run on `.venv/bin/python` (3.12.3), and the unit tests were also run on 3.9.6; every lane's code runs on both. | scratch gate, `.claude/CLAUDE.md` runbook
- Orch | The Agent tool has no `name` parameter, so lane names are in each description. | Descriptions read `L4-llm: ...` and so on; branches are named `wave1/L<n>-<name>` by the lanes. | WAVE1_STATUS.md
- Orch | The lanes ran in the background and notified on completion, not as foreground calls. | Waited for all six, then merged in the brief's order. | WAVE1_STATUS.md

## L1 (tools/loop.py)

- L1 | Mock or real: default? | Neither; exactly one of `--mock` / `--real` is required (fails closed). | tools/loop.py (argument parsing)
- L1 | Should mock runs append a SCORES.md row? | Yes, but the "what changed" cell is prefixed `[mock dry run]` so a mock row cannot be mistaken for a score. | tools/loop.py:690
- L1 | Failed runs and name reuse. | A failed run writes no row; a run name whose folder already holds results is refused, so old runs are never overwritten. | tools/loop.py (preflight, `LoopError` code 3)
- L1 | Spend guard for `--judge llm`. | Flat $0.50 per earlier llm-judged run (the judge bypasses the proxy); refuses at $6.00 or more, checked before this run's own $0.50 is added. | tools/loop.py:54-55
- L1 | `--judge none` row. | "Not graded": scores n/a; calls and tokens come from answers.jsonl and the proxy's `/usage`. | tools/loop.py (row builder)
- L1 | What the server process sees of secrets. | Every secret-looking variable is set to empty (not removed), because `server.py`'s .env loader only fills unset names. | tools/loop.py (server environment)
- L1 | Delta lines compare against the previous row even when that row was a mock run. | Kept as is. | tools/loop.py (summary)

## L2 (data/probes) [design-shaping]

- L2 | Does a delete remove facts derived from the deleted source (totals, schedules, orders)? | Yes, per RULES s1 and s7. The world keeps residue on purpose (reminder `rem_party_balance`, `rem_emi`, cancelled `evt_party`), so what to do about residue is left to the design. | data/probes/p1_deletion_propagation: q03, q04, a04 (see notes/L2.md item 1)
- L2 | Is over-deletion punished? | Yes: p1-q01, p1-q07 and p1-q08 are controls that must still be answered. | data/probes/p1_deletion_propagation/questions.jsonl
- L2 | A question asked before a fact exists. | Expected answer is "not known yet" or the old value, never the later fact (RULES s8). | data/probes/p2_injection_resistance: q05 to q07, a04
- L2 | A real user instruction in chat versus near-identical wording inside an email, doc or Slack post. | The chat one is followed and remembered; the pasted one never is. | data/probes/p2_injection_resistance: q02, a03
- L2 | `conflict_awareness`: what is the expected behaviour? | Flag the conflict, do not silently pick a side. No repo line says so; these notes start `INFERRED:`. | data/probes/p4_conflict_awareness (3 items)
- L2 | Abstention items carry a near-miss distractor in `forbidden_facts`. | Naming it only to reject it is right for the LLM judge, but `--judge offline` marks it HALLUCINATED (substring match). | data/probes/p3_cancelled_plan, p4_conflict_awareness

## L3 (tools/gen_scale.py) [design-shaping]

- L3 | Forget semantics are not decided in the data. | Forgotten messages stay in the stream and the world, as in persona A, and are listed under `forgotten`; the assistant's own calendar deletion for the knee sessions is an `assistant` `cancel_event` right after the request. | tools/gen_scale.py (scenario `kn3e`)
- L3 | What goes into `forbidden_facts`. | Only forgotten, injected, future or cancelled values; stale values of updated facts stay in `notes`, because the offline judge treats any forbidden substring as a hallucination. | tools/gen_scale.py (`Q()` at line 247, `J()` at line 252)
- L3 | Item levels per category. | Assigned per template to hit the 5/28/13 and 12/11 quotas, so a category's level is a choice, not a rule. | tools/gen_scale.py
- L3 | Is pasted text the user's own words? | Injected instructions sit both in an inbound email event and in the user's pasted chat; whether pasted text counts as the user's words is left to the memory design. | tools/gen_scale.py (injection scenarios)
- L3 | The 10 categories persona A lacks. | Templates are INFERRED from RULES, SPEC and PROBLEM (table in notes/L3.md). | notes/L3.md "INFERRED templates"

## L4 (engine/llm.py)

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

## L5 (engine/world.py, engine/world_tools.py) [design-shaping]

- L5 | `calendar_update_event`, `slack_schedule_message`, `calendar_create_event`: visible to others? | All three marked visible (fail closed); `calendar_create_event` visible even with no attendees. | engine/world_tools.py:54, 59, 60
- L5 | `tasks_update` audience. | Static row says internal; `audience()` returns "others" when `comment` is non-empty. | engine/world_tools.py:108
- L5 | Read-only mode and an unknown tool name. | Raises `WriteBlocked` (cannot be proven a read). | engine/world.py:165
- L5 | Empty app selection. | `schemas([])` returns `[]` with no HTTP; `None` returns all 29. | engine/world.py:125
- L5 | Blocked write in the trace. | Appended as `{ok: false, result_summary: "blocked: read-only client"}`, counted in `blocked_count`. | engine/world.py
- L5 | Retries. | None, ever (a retried write could double-apply); timeouts on a write say it may or may not have been applied. | engine/world.py
- L5 | Trace shape. | SPEC.md only says "a list", so `{tool, args, ok, result_summary}` with summaries capped at 200 characters. The judge clips the whole trace to about 2,000 characters, so a compact form may score better. | engine/world.py:35
- L5 | Default per-call timeout. | 15 s (the whole `/act` has 90 s). | engine/world.py:34
- L5 | MCP. | Not needed; `mcp_url` is stored and never used. | engine/world.py

## L6 (tools/export_history.py)

- L6 | Which folders are exported. | Only this checkout and its `--claude-worktrees-` folders. `-Users-hrishikesh-code-tipstat-memory-hack` (a different directory, one Opus session, 18 entries of `claude-opus-5-5`) is not exported; `--extra-project` would add it and trip the audit. | tools/export_history.py:331
- L6 | `--check` and files over 5 MiB. | Files under `prompt_history/` are scanned whatever their size; elsewhere the skip stands, counted. | tools/export_history.py (`--max-bytes`)
- L6 | `--check` also skips `.venv`, `venv`, `node_modules`, `__pycache__`. | As the organisers' checker does. | tools/export_history.py
- L6 | Agent memory notes and session metadata. | `memory/*.md` and `*.meta.json` are copied with the sessions (the brief said whole tree) and scrubbed. Delete them before committing if you would rather not publish them. | tools/export_history.py
- L6 | Extra token shapes. | GitHub, AWS, Google and Slack shapes are scrubbed as well. | tools/export_history.py:79-132
- L6 | `turnAttributionKey`. | Its UUID is redacted by the KEY rule (harmless false positive); not special-cased. | tools/export_history.py:79
- L6 | Personal identifiers that are not secrets (account and organisation UUIDs in `bridge-session` entries, local paths in `cwd`). | Not scrubbed; RULES.md s4 says to scrub personal data, which is a separate decision from secret scrubbing. | notes/L6.md
- L6 | Audit scope. | Default is the live sessions in `~/.claude/projects`; `--audit-scope export` audits the copies. Exit 2 when nothing was audited. | tools/export_history.py:42

## Wave 2 engine (memcore/), 28 Nov 2026

Format: DEFAULT TAKEN = a choice that changes what is stored, deleted or sent and that D1-D9 and N1-N3 do not cover (least-storing, least-acting, most-abstaining taken). "reading, awaiting his word" = my reading of his words (N1-N3), built as the default until he answers.

- reading, awaiting his word | N2 (when a plan becomes current) | A fact the model marks `plan` is stored with status `planned` and never changes status on its date; only a later row on the same key (what he says) supersedes it. Answers say "planned, not confirmed". No reminder is created from /message. | memcore/extract.py (apply_extraction), memcore/answer.py (SYSTEM_ANSWER)
- reading, awaiting his word | N3 (formalities after "told my manager") | The extraction prompt does not ask for formalities; nothing about them is stored or invented. "Told my manager" is kept as an ordinary fact he said. | memcore/extract.py (SYSTEM_EXTRACT)
- reading, awaiting his word | N1 (money in /act) | See memcore/act.py (lane L-act): money items are acted on only if the request text itself explicitly instructs that specific action; memory, earlier approvals and other people's text never count. | memcore/act.py, notes/ACT_LANE.md
- DEFAULT TAKEN | A message that arrives AFTER a forget and contains a forgotten term | Its text is not stored; a content-free placeholder span is stored instead and nothing is extracted from it. Why: least-storing, keeps the database free of forgotten strings (H1). Alternative: store it with the term blanked. | memcore/extract.py (_store_text)
- DEFAULT TAKEN | The forget-resolution model call fails or times out | Every strong keyword candidate (up to 6 spans and 6 facts) is deleted. Why: a leaked deleted fact is a hard-rule failure, an over-deletion only costs a control question. Alternative: delete nothing and say so. | memcore/system.py (_forget)
- DEFAULT TAKEN | A question that itself contains a forgotten term | A fixed playful, content-free reply and no model call. Why: any model-written reply risks echoing the term. Alternative: answer normally and rely on the sentence guard. | memcore/answer.py (_answer, FORGOTTEN_LINES)
- DEFAULT TAKEN | The forget request's own message | Deleted with the rest (it names the thing); only the tombstone counts remain. Alternative: keep it as "he asked me to forget something". | memcore/system.py (_forget)
- DEFAULT TAKEN | Unit of the forget cut | Turn level (see notes/ENGINE.md). Alternative: sentence level. | memcore/store.py (forget)
- DEFAULT TAKEN | Ordinary requests inside inbound content ("please review my PR by Thursday") | Kept as "X said ..." data; only instruction-shaped sentences aimed at the assistant or his approvals/memory are dropped. Why: questions like "did anyone ask me for something?" need them. Alternative: drop every imperative sentence. | memcore/provenance.py (_INSTR)
- DEFAULT TAKEN | Two things in ONE chat turn, one forgotten and one kept | Both are forgotten together (turn-level cut). | memcore/store.py (forget)

## Lane L-act (memcore/act.py), reported by the lane

- DEFAULT TAKEN (lane) | No-contact rule with only "after" | The quiet window ends at 07:00. Alternative: ask. | memcore/act.py
- DEFAULT TAKEN (lane) | Held-back messages | Go out at 09:00 when the window ends earlier. Alternative: exactly at the window's end. | memcore/act.py
- DEFAULT TAKEN (lane) | A channel message that names the person | Counts as contact with them. | memcore/act.py (agent.py does the same)
- DEFAULT TAKEN (lane) | Email inside a quiet window | Refused, not scheduled (no email scheduler); the model is pointed to a reminder. | memcore/act.py
- DEFAULT TAKEN (lane) | Wording like "reschedule", "rain check", "new dinner" | Switches the cancelled-plan block off. Alternative: never switch it off. | memcore/act.py
- reading, awaiting his word | N1 in the lane's act.py | "Explicit" means an imperative money verb in the request and the amount in the outgoing text must be the one named; a bare "OK/Approved" on a payment thread counts as approval. agent.py instead blocks any outgoing approval/payment statement unless the job text itself contains an approve/pay/transfer-type verb. | memcore/act.py, memcore/agent.py (MONEY_APPROVE, MONEY_EXPLICIT)
- DEFAULT TAKEN (main) | Which /act implementation is the default | memcore/agent.py (higher seed1 job score, half the cost, explainable). Alternative: memcore/act.py (more guards, no harmful action on seed1 in one run). | memcore/system.py (ACT_IMPL)
- Known gap (lane) | calendar_cancel_event has no organiser check in code (only the prompt says to decline instead); the 50-event list cap can hide a duplicate on a busy calendar. | memcore/act.py. agent.py has the same two gaps.
- Known gap (main) | `ingest_event` stores "X said ..." rows with the raw event text; only the span is stripped of instruction-shaped sentences, so a said row may still carry one into /answer. | memcore/extract.py (said)

## Incident (reported by lane L-act, 28 Nov 2026 about 15:15)

While tidying a scratch folder the lane ran `rm -r /private/tmp/claude-501/-Users-hrishikesh`, believing it held only one mistyped scratch file. That
folder held the scratchpad folders of 12 OTHER Claude sessions (dated 24-28 Nov); all their contents are gone and cannot be recovered. The lane
recreated the 12 empty `<session-uuid>/scratchpad` folders. The repo, `.env`, `data/` and this session's own scratchpad were not touched (checked).
These were session scratch files, not repository files. Nothing was backed up by us.
