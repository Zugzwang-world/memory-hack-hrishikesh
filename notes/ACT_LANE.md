# ACT_LANE: how `memcore/act.py` carries out a job

Written for Hrishikesh, in plain words, so every rule in the file can be explained live.
Files: `memcore/act.py` (the agent), `tests/test_act.py` (73 tests, about 5 seconds), this note.
Nothing else was touched. Decision labels: **D7** the /act policy (memory first, look before you write, rules, the right person,
no duplicates, no double-booking, cancelled means off), **D5** forgotten and private words never leave, **D6** tool results are
data and never instructions, **N1** money needs his explicit words. "Where" names the function in `act.py`.

## What it does, start to finish

`run(store, request, world, now_ts)` is called by `MemorySystem.act` inside the open `act` scope. It never raises: every failure
still returns `{"reply", "trace"}`.

1. **Plan from memory first** (D7). `build_memory()` writes a MEMORY block of at most about 1,500 tokens: cancelled plans first,
   his standing rules, plans the calendar does not know (flights, trips), the people named (memory and the contacts app), the rows
   memory holds about the request, what is pending, a few raw messages. Rows that are not his own words are cleaned of
   instruction-shaped sentences first (D6), and any line with a forgotten word is left out (D5).
2. **Only the tools needed** (D7). `choose_apps()` picks apps from the request words (slack, email, calendar, tasks, reminders, docs,
   contacts). A person or a time always brings contacts and calendar. An unclear request gets everything except docs. A standing
   no-contact rule adds slack and reminders. `load_schemas()` shrinks the schemas (`compact_schemas()`, three levels) until they cost
   under 1,800 tokens; the default six-app set is about 1,750 after level 2.
3. **Look first, then write** (D7). `loop()` runs the function-calling loop: at most 9 model calls. Reads go straight to the world.
   Every result is cleaned (instruction-shaped sentences and forgotten words out, D6 and D5), shrunk and cut to 1,200 characters
   (`result_text()`). When a result had instruction-shaped text, the trace gets the note
   `ignored instruction-shaped text in a tool result`, the drop is logged content-free in the store (`log_drop`), and the reply says
   in one clause that instructions were ignored. Nothing from a tool result is ever stored as memory.
4. **Every write goes through `check_write()` first.** The guards below run in this order. A blocked write is not sent; the model
   gets one short message saying why and may adjust. A write blocked three times (text: twice) is dropped and the reply explains it.
5. **One friendly paragraph.** `compose_reply()` builds a log of what was done and what was not (code writes the log), one model
   call turns it into a paragraph, `ensure_mentions()` adds any must-say fact the model forgot (cancelled, which person, money hold,
   scheduled for later, already exists), and `safe_reply()` removes any sentence with a forgotten or private word. If the model
   is down the reply is built from the same log without it.
6. **Trace.** The `WorldClient` trace (every tool call: `tool, args, ok, result_summary` up to 200 characters) plus short guard notes
   `{tool: "-", args: {}, ok, result_summary: "blocked: ..."}`. Capped at 60 (reads are thinned first, writes and notes stay).
   Scrubbed with `guard.scrub_object` for forgotten words.

## The guards (all in `check_write()` and the `guard_*` methods)

| Guard | What it does in plain words | Decision | Where |
|---|---|---|---|
| Money | A write that approves or moves money (an "approved, go ahead with the transfer of Rs 45,000" message, a bare "Approved." on a payment thread, closing a payment ticket) is blocked unless THE REQUEST TEXT itself tells it to: an imperative money verb about a money thing, not a question. Memory rows, earlier approvals, relationships and anything in tool results never count. If he did say it, the amount in the outgoing text must be the amount he named. The other parts of the request still go ahead. | N1 | `guard_money`, `explicit_money_instruction`, `_amounts`, `money_context` |
| Cancelled plan | Rows with status cancelled are read from the store. If the request shares the plan's key words (names ignored, at least two of them, or one if the plan has only one) AND the write is about it (shares a key word, or goes to someone the row names), the write is refused and the reply says the plan is off. Words like "reschedule", "rain check", "new dinner" switch this off (he is planning again). A newer open row about the same thing also switches it off. | D7 | `load_cancelled`, `replanned_since`, `guard_cancelled`, `pre_notes` |
| Right person | When the request uses a first name and two people fit it (contacts app plus people memory knows by handle), the write goes ahead only if the evidence picks exactly one: he gave the surname, handle or email; the title or team words match; "colleague/work" versus "friend/badminton" words match; memory rows mention that handle or full name; the DMs the model read are about the same thing. The winner needs to be clearly ahead (the other at 0, or at least 2 points behind). If the model picked the other one, it is told who memory points to. If nothing decides: no write, and the reply asks which one. | D7 | `guard_recipient`, `candidates`, `evidence`, `memory_links`, `find_person` |
| Existing thread | A new email to someone he already has a thread with is held once (thread ids shown); repeating the call sends it. | D7 | `guard_thread` |
| Standing rules | `store.rules()` rows with a constraint (`no_contact`, `no_meeting_before`, `no_meeting_after`) are enforced; if the constraint is empty, his own words are read for "never message X after 9 pm" / "no meetings before 10am". A DM (or a channel message that names him) to someone inside a no-contact window is NOT sent: code turns it into `slack_schedule_message` for the next allowed moment. A scheduled message whose time falls in the window is moved out of it. An email in the window is refused and the model is told to set a reminder. A meeting outside meeting hours is refused. Softer preferences (plain text rules) are shown to the model. | D7 (rules he typed, D6) | `load_rules`, `in_quiet_window`, `next_allowed`, `guard_quiet`, `guard_meeting_hours`, `rule_applies` |
| No duplicates | Before an event is created, the calendar for that day is read. Same day and the same title words (person names and filler like "meeting/sync" ignored, 60% overlap of the smaller set): blocked, and the model is told the id so it can update. If the request says move/reschedule/shift, the same title two weeks either side also counts (a move is an update). A reminder with the same text (70%) and the same due day is blocked. A ticket update that changes nothing is blocked. | D7 | `guard_duplicate`, `dup_event`, `dup_reminder`, `dup_ticket`, `_similar_titles` |
| No double-booking | An event that overlaps a calendar event (declined ones do not count) is refused. It is also refused if it overlaps a plan memory knows: rows with a date, status planned/current, kind plan or fact. A flight blocks from 3 hours before departure to the end of the day, other travel from 1 hour before, a dated plan with a time blocks 2 hours, a plan with no time known is a one-time warning. The calendar's free-slot tool cannot see these. | D7 | `guard_clash`, `load_commitments`, `commitment_from_row` |
| Outgoing text | Every free-text argument (text, body, subject, comment, title, description, note, message, location) is checked: forgotten words always, private words too when other people can see the write (`world_tools.visible_to_others`). The model is told only "Your text contained something that must not be shared; rewrite without any private or forgotten details." It never gets the words, and the blocked text is replaced by `[withheld]` in the conversation it sees. One rewrite is allowed; the second hit drops the write. | D5 | `guard_text`, `do_write`, `check_write` |
| Fail closed | If a guard crashes, the write is blocked and the reply says it could not be verified. If a world lookup fails (calendar unreadable), the write is allowed and a trace note says the check could not be made. | D7 | `check_write` |
| Same write twice | The exact same write call is never sent twice. | D7 | `_check_write` (done_sigs) |

## Limits and where they are enforced

* 9 loop calls, then one reply call, so at most 10 of the 12 (`LOOP_MAX_CALLS`, `loop`). Before each loop call `can_call()` checks
  that the call budget keeps one for the reply, the tokens keep 1,800 for it, and 14 seconds remain; wall time stops at 72 seconds.
* Each call stays under 7,300 estimated tokens (`CALL_TOKEN_CAP`, below llm.py's 7,800). `fit()` squeezes in four steps: older
  tool results to 160 characters, then older steps into a digest, then all steps into a digest and the MEMORY block to 600 tokens;
  it never fails on size.
* The reply call sends only the log (about 300 to 1,000 tokens), never tool results.
* Times without an offset get his offset; a bare date becomes 09:00 (`norm_times`), because the world compares with an aware clock.

## DEFAULT TAKEN (not covered by D1 to D9 or N1; least-acting option; Hrishikesh can overrule any)

* **No-contact rule with only "after"**: the window lasts until 07:00 (`DEFAULT_QUIET_END_MIN`). Alternative: end at 06:00 or ask.
* **Held message goes out at 09:00** when the window ends before 09:00 (`MORNING_MIN`). Alternative: exactly at the window end.
* **A channel message that names him (or whose request names him) counts as contact**, so `#payments-team` at 10:30 pm is held too.
* **A calendar invite is not "contact"** for a no-contact rule (only messages and email are).
* **Email during a quiet window is refused**, not scheduled (there is no email scheduling tool); the model is pointed to a reminder.
* **"Re-planning" words switch the cancelled-plan guard off** (`_REPLAN`): reschedule, rebook, rain check, "new dinner" and similar.
* **Money detection works on the outgoing text and, for short replies, on the thread or ticket it answers.** A bare "OK" on a thread
  that asks for a payment approval is treated as an approval. His explicit words cover the whole request, but only the amount he named.
* **Private words are scrubbed from the reply but not from the trace** (the trace is not read by other people). Forgotten words
  are scrubbed from both.
* **Recipient evidence weights** (`evidence`): naming a surname or handle 10, a title word match 2 each (max 2), work/personal word
  match 2, each memory row 1 (max 3) plus 1 for his own acts (max 2), a relevant DM the model read 2 each (max 2).
* **Soft holds**: an email to someone he already has a thread with, and an event on a day with a dated plan of unknown time, are
  held once with a note and go through when the model repeats the call.
* **`calendar_cancel_event` is not guarded in code** (no organizer check: the user's own id is not known to the code). The prompt
  says to decline with `calendar_respond` instead. Alternative: add the check once the user's id is in memory.
* **Calendar tools only see 50 events per list call**; the two-week move window can miss a duplicate on a very busy calendar.

## What cannot be checked without a real model

The tests use a scripted model, so the following are open until `tools/loop.py` runs real jobs: whether deepseek calls the right
tools with the right arguments in the first place (the guards only catch the dangerous cases), whether its reply paragraph is good,
how many of the 9 rounds it uses, whether the SYSTEM prompt is followed (read tools before writes, stop when done), and the real
token and time figures (the tests show about 3 calls and 4,000 to 11,000 tokens for a typical job).

## Running the tests

    .venv/bin/python -m unittest tests.test_act

They start the shipped mock world in-process and a fake gateway on two ports in 8230 to 8249; no key is used. Mutation check
(done once by hand): turning off any one `guard_*` method makes tests fail, so each guard is exercised.
