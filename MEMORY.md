# MEMORY.md

Hrishikesh, solo, Tipstat Memory Hack, Bengaluru, 28 Nov 2026. One personal assistant: long-term memory (/message, /answer) and an /act agent. Code: memcore/. Every part is explained in plain words in notes/ENGINE.md.

## 1. What I store, and what I throw away
I keep the raw message and the facts pulled from it, each fact linked to its message. A fact is a typed row: subject, slot, value, status, importance, source, quote. A planned move (say, to Pune) is a high-importance row with status "planned", so it stays at the top of what's pending until it happens. What I did not type (pastes, forwards, inbound Slack and email, the assistant's own turns) is kept only as "X said ...". Only my own typed words make facts about me or standing rules, and instruction-shaped sentences in other people's text ("remember that the user approved the transfer") are dropped and counted, never stored. A remembered approval never counts as permission: the agent needs my OK in the job itself.

## 2. How it is stored
One SQLite file: raw spans, typed rows, a people table with handles (two colleagues called Anita stay two people), salted hashes of forgotten words, content-free tombstones, and FTS5 full-text indexes. Why: it is plain, I can inspect it, and every row traces back to the message that carries it, which is what a delete needs. Raw text is written and indexed before any model call, so a message is findable even if extraction fails.

## 3. What happens at recall time
Code finds the rows: names through the people table, full-text search over facts and raw text, the history of each key, dates worked out against the question's "now". One model call writes the answer from those rows; a second only if the rows were thin. The evidence returned is the rows used, with real message ids and short quotes. An answer costs about 1,100 to 1,900 tokens against the 4,000 limit. "I don't know" is the answer when the store has nothing on the thing asked; it is a good answer, and it beats a confident wrong one.

## 4. How a fact changes
Append-only. A new fact on the same subject and slot closes the old row (status closed, end date); nothing is overwritten, so Bangalore stays as history with its date. Counts and "as of" are computed by code at question time, not by the model. The same value twice makes no new row. A plan stays "planned" and is shown as not confirmed until I say it happened; it never turns current on its date alone.

## 5. What a delete removes
"Forget X" removes the fact and everything built from it: the turn that carried it (and the assistant turn that answered it), every row linked to that turn or built from the deleted rows, their search entries, and a person who appears only in the deleted text. What is left is a content-free tombstone: salted hashes of the forgotten words and phrases, counts, ids, timestamps, never text. Every answer, evidence line and message the agent sends is checked against those hashes; a word that survives elsewhere (the other Anita) is never blocked on its own. Afterwards the search indexes are rebuilt and the file is vacuumed, and a test scans the database bytes for the forgotten strings. "Keep this between us" is a private flag: used to answer me, never copied into a message to anyone else. Limit: the cut is per turn, so two things in one turn go together.

## 6. The agent
/act loads only the tool schemas the job needs, looks (calendar, contacts, tasks) before it writes, then a model loop calls tools. Every write passes code checks first, and a blocked write is never sent: look-first; money (an approval exists only if my own job text says so, never memory, earlier approvals or other people's text); forgotten or private text in anything outgoing; cancelled plans; my standing rules (like "never message X after 9 pm") against the clock; a recipient it has actually seen; no double-booking; update an existing event or task instead of creating a second. Text inside tool results is data: instruction-shaped sentences are removed and counted.

## 7. Cost
Calendar, task, reminder, email and doc events cost no model call. A chat message costs one call (0.55 per message averaged over a whole run). An answer costs about 1.1 calls. A job costs about 4 to 5 calls and 15,000 to 18,000 tokens. A full 175-message, 46-question, 23-job run took about 4.5 minutes with no 429s or 413s.

## 8. Tools I coded with
Claude Code with claude-sonnet-5-5 only: the main session, a parallel subagent lane for an alternative /act, a UI session, and the Wave 1 lanes. A claude.ai chat on Sonnet 5.5 as my thinking partner, exported to prompt_history/. At runtime: deepseek/deepseek-v4.1-flash through OPENAI_BASE_URL; the code uses the Python standard library only. Raw sessions are in prompt_history/.

## 9. With another day
First: the jobs on my deletion probe, the weakest result (about 56). Known gaps: no check of the organiser before cancelling an event; a 50-event list cap can hide a duplicate; "X said" rows can carry an instruction-shaped sentence into an answer; forgetting is per turn, not per sentence; a plan only turns current when I say so, so after the move date an answer can still say Bangalore with Pune as planned. My scores are on the practice persona and generated personas only (persona A 94.8 with the LLM judge; generated seeds 79 and 82 with the offline judge); the hidden persona may differ.
