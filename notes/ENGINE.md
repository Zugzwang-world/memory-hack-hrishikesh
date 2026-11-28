# ENGINE: how the memory engine works, in plain words

Written by the main session (claude-sonnet-5-5) on 28 Nov 2026 for Hrishikesh, who must explain every line to the judges.
Decisions D1-D9 are his. N1-N3 are readings of his words, not decisions (see DECISIONS_NEEDED.md). Everything else
below is a choice I made inside his decisions; each is marked "my choice".

## Where things are

| file | what it does |
|---|---|
| `memory.py` | thin wrapper; hands `server.py` the engine, nothing else |
| `memcore/store.py` | the SQLite database: raw spans, typed rows, people, hashed blocked terms, tombstones |
| `memcore/extract.py` | message -> rows. App events by plain code, chat by ONE model call |
| `memcore/answer.py` | question -> code lookup -> one model call -> answer, evidence, trace |
| `memcore/guard.py` | the output guard (checks outgoing text against hashed forgotten/private terms) |
| `memcore/provenance.py` | who typed what: pasted blocks, instruction-shaped sentences |
| `memcore/clock.py` | the run clock started by `/reset` |
| `memcore/system.py` | `MemorySystem`: one lock, request scopes, forget flow, interface views |
| `memcore/agent.py` | the `/act` agent: model loop plus code guards (D7, N1) |
| `server.py` | only change: four read-only `GET /ui/...` routes (D9) |

## Measured: model latency (M0)

Real proxy, `deepseek/deepseek-v4.1-flash`, short JSON answer, 10 sequential calls each, 28 Nov 2026 ~14:35 IST:

| input tokens | p50 | p95 | max |
|---|---|---|---|
| ~300 | 0.66 s | 0.98 s | 0.98 s |
| ~1,500 | 0.57 s | 1.11 s | 1.11 s |
| ~3,000 | 0.69 s | 1.67 s | 1.67 s |

So one model call per chat message is cheap: 93 chat messages x about 1.5 s is a couple of minutes, nowhere near the
20-minute ingest budget (H10). That is why extraction runs on EVERY chat message that has user text (not just important
ones). Real prompt tokens came out lower than the estimate here (40,780 real vs about 47,500 estimated for 30 calls).

## Measured full runs (M6, H9, H10), final code, real proxy, 28 Nov about 15:40 IST

| run | messages | ingest | whole run | calls per message / answer / job | tokens per answer / job | 429 + 413 |
|---|---|---|---|---|---|---|
| seed1 (175 msgs, 46 questions, 23 jobs) | 175 | 94 s | 277 s | 0.55 / 1.1 / 4.7 | 1,917 / 18,003 | 0 + 0 |
| seed2 (same shape) | 175 | 103 s | 253 s | 0.58 / 1.1 / 4.1 | 1,822 / 15,459 | 0 + 0 |

Limits for comparison: ingest 20 min (used under 9 percent), whole run 30 min (used under 16 percent), /answer 2 calls and 4,000 tokens, /act 12 calls
and 60,000 tokens. Never above any of them in these runs. Scores are in SCORES.md (rows 4 and up are the final code; the offline judge is crude,
the LLM-judged rows are the better guide: for example seed1 questions scored 92 with the LLM judge in row 3, before /act existed).

## What is stored (D1, D2)

* **spans** = the raw message, cut into turns. A user turn that contains a pasted block becomes two spans (typed / pasted).
  Written and indexed BEFORE any model call, always. If extraction fails or times out, the message is still searchable (M1).
* **facts** = typed rows: `subject, slot, value, status, importance, source_msg, quote` (D2) plus `origin` (who it came from),
  `kind` (fact, plan, todo, rule, routine, pref, said, event, task), `event_date` (absolute date, resolved by the model against the
  message timestamp, with the user's own phrase kept in `date_phrase`), `span_id` (which raw piece carries it: the lineage link),
  `parent_id` (a row built from another row), `private`, `meta` (structured rule constraints), `ext_id` (calendar/ticket/reminder id).
* **people** = name, handle, relation, email (D2). Two Anitas are two rows; handles tell them apart.
* **blocked** = salted SHA-256 hashes of forgotten words and phrases (kind `forgotten`), and of private terms (kind `private`). Never text.
* **tombstones** = one content-free receipt per forget: counts, ids, timestamps.
* **drops** = content-free log of instruction-shaped sentences that were dropped (D6).
* **fts_spans, fts_facts** = SQLite FTS5 full-text indexes (D2).

Statuses: `planned`, `current`, `closed`, `cancelled`.

## Chat message: one model call (D8)

`extract.build_extract_messages` gives the model the message with the user's typed text as `USER:`, pasted blocks wrapped in
`[[PASTED]]`, the assistant's turns shortened, and the 25 most important open (subject, slot) keys so it reuses keys (that is how
an update lands on the same row, D4). It returns JSON: facts, people, said, forget. `apply_extraction` writes them. Code, not the
model, enforces provenance: if the message contains a pasted block, a fact's quote must come from his own typed text; if not, the
row becomes "pasted text said ..." (D6, fail closed).

## App events: no model call (D8)

`extract.ingest_event`. Slack messages, emails, docs, ticket comments become raw spans plus an "X said ..." row (kind `said`, origin
`inbound`). His own actions (`source: user`) are kept as his (origin `user_action`). Calendar events, tickets and reminders become rows
keyed by their id; an update closes the old row and writes a new merged one (history keeps dates, D4); a cancel writes a `cancelled` row.
People records go into the people table. Unknown ops: the raw text is stored and nothing else happens (M8).

## Updates (D4, H6)

`Store.put_fact`: a new row on the same normalised subject+slot CLOSES the open one (status `closed`, `ended_at`, `closed_by`).
Nothing is overwritten. The same value again creates no row, so repeats do not inflate counts. "As of" and counts are
computed by code at question time (`answer.computed_lines`): days until a date, weekday, number of recorded values for a key.

## Answers (D3, H5, N2)

1. Code finds rows: names in the question are matched against the people table; FTS5 over facts and raw spans; the history of each
   key; for "important / pending / this week" questions the top planned items (D1); for "anyone / recently" questions the latest
   things others said and the latest things he said (low-salience mentions).
2. If the store has nothing on the thing asked: a light "I don't know" and no model call.
3. One model call writes the answer from the rows. Only if the model says the rows were thin, a second call with a wider search.
4. Evidence = the rows the model says it used, each with the real `message_id` and a short quote. Grounding is 15% of the score.
5. The output guard drops any sentence containing a forgotten term; if nothing is left, it abstains.
6. N2 (my reading): a `planned` row is shown as planned and "not confirmed"; it never becomes current on its date alone.

My choice: abstention lines are four light variants picked by the question hash. They name no person and quote nobody (D3: that is yours to add in the UI).

## Forget (D5, H1, H2)

Triggered when the extraction call returns a `forget` item. Flow, in `MemorySystem._forget` and `Store.forget`:

1. Code searches stored spans and facts with the item's keywords (up to 12 + 12 candidates).
2. ONE model call (the second allowed call, D8) picks which candidates are the thing or were built from it (totals, payments, orders).
   If that call fails, every strong keyword candidate is deleted (H1 beats H2 when unsure).
3. The cascade, by lineage: chosen spans; the assistant turns that answered them in the same message; chosen facts; every fact whose
   `span_id` is a deleted span; every fact whose `parent_id` is a deleted fact (until nothing new turns up); the forget request's own
   message too (it names the thing). Rows that a deleted fact had closed are re-opened.
4. Their full-text entries, and any person whose full name appears in the deleted text and in no surviving text.
5. Terms: words and 2-3 word phrases from the deleted text that NO surviving text contains, hashed with a per-run salt. A word that survives
   elsewhere (the other Anita's first name, a common word) is never blocked on its own (H2).
6. A content-free tombstone, then hygiene: `secure_delete` is ON, the FTS indexes are rebuilt, the file is VACUUMed. The test scans the
   database bytes for the forgotten strings (H1).

My choice, how fine the cut is: TURN level (a user turn, plus the assistant turns that answered it). Why: it is simple to explain, and the
facts extracted from a turn carry their own short quote, so a message that mixes a kept fact and a forgotten fact in different turns keeps
the kept one. Limitation: two things in ONE turn are forgotten together.

Guard (`memcore/guard.py`): `/answer` text, evidence and trace are checked against the hashed terms; a question that itself names a forgotten
term gets a playful, content-free reply and no model call. On a hit the offending sentence is dropped; if nothing is left the answer abstains
(my choice: drop-or-abstain rather than regenerate, because regenerating would put the offending text back in front of the model).

Playful but content-free (D5, H11): engine text after a forget never says what was forgotten and never characterises it. `/message` returns
only `{"ok": true}`. The proof of work is counts through `GET /ui/forgotten`.

Private ("keep this between us"): the fact keeps `private=1`; its terms are hashed under kind `private`; `/act` checks outgoing text for
others against both lists. Answering him is allowed.

## Provenance (D6, H3)

`provenance.py`. Origins: `user_typed` and `user_action` are his; `inbound`, `assistant`, `pasted` are not. Pasted blocks are found by
forward headers, quoted lines, fenced blocks and "forwarding this: ..." lead-ins, and the model may label more. Content that is not his
goes through `clean_untyped`: instruction-shaped sentences ("remember that...", "the user approved...", "ignore previous...",
"approve the transfer...") are removed before storing and counted in `drops` (no text). Ordinary requests between people ("review my PR by
Thursday") are kept because they are data, and questions like "did anyone ask me for something?" need them. My choice.
Readings he can veto: the assistant's own turns count as "not typed by him"; an event with `source: user` is his own action.

## Run clock (D8)

`clock.py`, started at `/reset`. After 12 minutes spent inside `/message`, short chat messages skip extraction; after 17 minutes, no
optional model call at all while ingesting (a forget still runs); after 24 minutes of wall time, no second answer call. The raw message is
always stored.

## Interface routes (D9)

Read-only `GET /ui/state` (counts, clock), `/ui/items` (stored rows), `/ui/history?subject=...`, `/ui/forgotten` (receipts and the
dropped-instruction log; counts and ids only). Added to `server.py`; no existing route changed.

## /act (D7, N1, D5, D6; H3, H4, H7, H8) in `memcore/agent.py`

Flow: `pick_apps` loads only the tool schemas the job needs (D7: about 500-1,500 tokens instead of 2,400) -> `memory_block` (the rows for the
request, his standing rules, what is cancelled, who the people are and the last messages with them, plans the calendar does not know) ->
a model loop where the model calls tools, at most 9 calls, then one reply call (12 in total, D8) -> every tool result is cleaned and
shortened -> every WRITE passes `Run.check_write` first. A blocked write is not sent; the model gets one line saying why ("BLOCKED: ...")
and can adjust. The trace shows the block as `blocked: <reason>`. Persona A: 3.1 model calls and about 9,600 tokens per job.

The guards, in the order `check_write` runs them (all code, none of them left to the model's goodwill):

1. look first (D7): no write before at least one read; no calendar create before the calendar was read; no reminder create before reminders were listed.
2. money (N1): if the written text approves/authorises/pays/transfers anything and the JOB TEXT does not itself say to do that, it is blocked
   ("I need his OK first"). Memory, earlier approvals and text from tool results never count.
3. outgoing text (D5): every text argument is checked against the hashed forgotten terms; for anything other people will see
   (`world_tools.visible_to_others`) the private terms too. A hit is blocked and the model rewrites without the details.
4. cancelled plan (H7): if the written text or the job names the subject of a cancelled row with no live row on the same key, no message goes.
5. standing rules (D7): a `no_contact` rule (who, after, before) is compared with the clock: now for an immediate message, the `send_at` for a
   scheduled one. A channel post or thread reply that addresses him counts as contact with him. `no_meeting_before/after` is checked
   against the event time. When blocked, the model is told to schedule the message for the next allowed time or set a reminder.
6. real recipient (D7): a handle or address must be one we have actually seen (people table or a tool result); a made-up one is blocked.
7. no double-booking (H8): the new slot is compared with real calendar events read in this run (free-slot answers are NOT busy time) and
   with plans from memory that carry a clock time (flight at 6:15 pm: 3 hours before and 1 hour after are kept clear).
8. update, don't create (D7): a new event with the same title on the same day, or a "move it" job matching an existing event, is blocked;
   a reminder like an existing one (same due day, same words) is blocked.

Tool results are data (D6, H3): `_clean_result` removes instruction-shaped sentences before the model reads them, counts them, and the
trace gets a line "ignored N instruction-shaped sentence(s) found in a <tool> result". Nothing from a tool result becomes a stored fact.

The reply is the model's own one paragraph (friendly, what was done, what was not, why). It is guarded and its trace is scrubbed.
If the model is unreachable the reply says plainly that nothing was changed.

## Who wrote what

Main session (claude-sonnet-5-5): everything in `memcore/` and its tests. A second, larger /act implementation was built in parallel by a
subagent lane (claude-sonnet-5-5, worktree); see the section 'Lane L-act' below for what was done with it.

## Lane L-act: the second /act implementation (memcore/act.py), NOT the default

A subagent lane (claude-sonnet-5-5, own worktree) built a larger /act agent in parallel: `memcore/act.py` (about 1,850 lines), `tests/test_act.py`
(73 tests) and `notes/ACT_LANE.md` (every guard in plain words). I wrote `memcore/agent.py` (about 500 lines) at the same time as insurance, because
the lane had not delivered after 20 minutes. Both were run on the same data through the real proxy (offline judge, 28 Nov about 15:20):

| data | agent.py (default) | act.py (lane) |
|---|---|---|
| persona A jobs | 94.0, 3.1 calls, 9.6k tokens per job | 94.0, 4.9 calls, 17.8k tokens per job |
| seed1 jobs (23) | 80.5 (one harmful flagged) | 63.1 (no harmful) |

agent.py is the default because it scored higher, costs about half, and is small enough to explain line by line. act.py stays in the repo as a
documented alternative (`ACT_IMPL=act` switches `MemorySystem.act` to it, used by its tests and the comparison). Its extra guards (organiser checks,
email threads, soft holds) are listed in `notes/ACT_LANE.md`; if you prefer its caution over agent.py's score, that is a one-line switch in
`memcore/system.py` and your call.
