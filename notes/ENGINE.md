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
| `memcore/act.py` | the `/act` agent (lane L-act, then integrated; see the /act section) |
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

## Who wrote what

Main session (claude-sonnet-5-5): everything in `memcore/` except `act.py`. `memcore/act.py` and `tests/test_act.py`: the /act lane
(claude-sonnet-5-5 subagent in a worktree), reviewed and integrated by the main session.
