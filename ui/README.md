# Twine: the demo page

A small web page for judges (and for us) to try the assistant by hand, in a casual, friendly voice. Three things to do:

- **Tell** it something (it goes to `/message`),
- **Ask** it something (`/answer`),
- **Do**: hand it a job in the organisers' mock apps (`/act`),

plus **Routines**: saved instructions you can run again with one tap (the ready-made one is the *Evening brief*).

Under every answer and every job reply there is a **Show my work** panel: where the answer came from, what the
assistant did step by step, what this page did around the call, and exactly what came back. The page never changes
how the assistant behaves: it only uses the five calls in `SPEC.md`.

## For the demo: open it in a minute

What it is: a small web page, served from this folder, where you Tell the assistant things, Ask it things and hand it jobs, and
see under every reply where it came from and what it did. It talks to the assistant on port 8000 and nothing else.

1. Make sure the assistant is running. `http://localhost:8000/health` should show `{"ok": true}`.
2. In Finder, open the project folder, then `ui`, and **double-click `start.command`**. A Terminal window opens by itself and starts the
   page; you type nothing. Leave that window open. (First time only: if macOS says it can't open the file, right-click it, choose Open, then Open.)
3. Your browser opens **http://localhost:8080** (if it doesn't, open that address yourself). The pill at the top right should say "All good".
4. For a clean slate, use the "..." menu, then Start fresh. **That wipes the assistant's memory**, so skip it if you want to keep what it holds.
5. To stop: press Ctrl+C in that Terminal window (or just close it).

It needs a Mac with `python3` (3.9 or newer) and nothing else installed. It needs this from the assistant on :8000:
- `GET /health`, `POST /reset`, `POST /message`, `POST /answer`, `POST /act`, exactly as in `SPEC.md`.
- Optionally the read-only `GET /ui/state`, `/ui/items` and `/ui/forgotten`, for the Memory screen and the forget receipts. Without them
  those two things say so and everything else still works.
- The assistant (in Docker) must be able to reach the mock workspace the page starts on port 8801, at `http://host.docker.internal:8801`.
- The page makes no model calls and uses no keys.

## Screenshots (captured from the real engine)

Captured 2026-11-28 at about 16:20 IST, from the real engine on :8000, with the mock workspace's data. Images are JPEG (the capture is
JPEG, and PNG copies were over 300 KB). They are unedited. The page shows the display name and organisation from `config.json`.
Everything below is what was typed and what the engine returned, exactly as captured.

| Image | Typed | What the engine returned | What it shows |
|---|---|---|---|
| `screenshots/01-start.jpg` | nothing | nothing yet | the start screen with the five Try-it cards |
| `screenshots/02-tell.jpg` | `My cat is called Biscuit and she is scared of the vacuum cleaner.` | `{"ok": true}` | a Tell, and only "Sent": the page claims nothing more |
| `screenshots/03-ask.jpg` | `What is my cat called?` | "Your cat is called Biscuit." with two sources, both message `u0001` (a short quote and the full sentence) | recall, with where it came from and the Show my work panel |
| `screenshots/04-change.jpg` | `Actually, I renamed my cat. She is called Waffles now.`, then `What is my cat called?` | "Waffles — you renamed her from Biscuit on 14 November 2026." | an update, then recall of the new value |
| `screenshots/05-forget.jpg` | `Please forget that my cat was ever called Biscuit.` | a receipt: 2 lines, 3 facts, 0 built from them, 5 search entries, 0 people, 12 guards up | forgetting as counts, not text; the request itself shows as "Forgotten · u0003". Older chat messages are not hidden: the receipt names only the request |
| `screenshots/06-memory.jpg` | (opened Memory) | 2 held now, 1 forget receipt: "Renamed his cat; she is now called Waffles." and "Waffles · name: Waffles" | what the assistant holds, read-only, with no sign of the forgotten name |
| `screenshots/07-do.jpg` | `Remind me tomorrow at 9 am to call the bank.` | "Done — I set a reminder for tomorrow (Sunday 15 November) at 9:00 am to call the bank, ..." with 5 steps: 3 worked, 2 didn't (two create attempts failed before the last one worked) | an action through the workspace's tools; the workspace then held one open reminder "Call the bank" due 2026-11-15T09:00:00+05:30 |
| `screenshots/08-brief.jpg` | Run now on the Evening brief | "I don't have a day's worth of stuff to sum up — the only thing in my notes for today is that you renamed your cat to Waffles. Nothing pending, nothing else changed, and nothing noted for tomorrow." | a saved routine sent as a question, with its sources. It says nothing is pending although the reminder in 07 had just been created in the workspace |

The full JSON the engine returned is in `ui/dev/real_engine_notes.md`.

## Start it

Start the assistant first (for example `docker compose up --build`, which listens on port 8000). Then:

```bash
python3 ui/serve.py --open
```

That opens http://localhost:8080. The page starts the organisers' mock workspace by itself (port 8801) and
stops it when you stop the page. Press Ctrl+C to stop. On a Mac you can instead double-click `ui/start.command`,
which does the same thing. It needs Python 3.9 or newer (`python3`).

Two ways to start it, both checked. Run them from the repo root. The first uses the system `python3` (3.9 on this Mac), the
second the project's virtual environment (3.12). Both work; the UI needs Python 3.9 or newer and nothing installed.

```bash
python3 ui/serve.py --engine http://localhost:8000 --open          # system Python
.venv/bin/python ui/serve.py --engine http://localhost:8000 --open  # the project's venv
```

When the assistant is the Docker container, do **not** add `--engine-local`: the page then hands the container the address
`http://host.docker.internal:8801` for the mock workspace. To record what the real assistant returns, start the page as above
and run `python3 ui/dev/real_run.py` (it writes `ui/dev/real_engine_notes.md`).

| Flag | What it does |
|---|---|
| `--open` | open the page in your browser |
| `--port N` | port for this page (default 8080) |
| `--engine URL` | where the assistant listens (default `http://localhost:8000`) |
| `--engine-local` | the assistant runs on this machine, not in Docker (it then reaches the workspace at `127.0.0.1`) |
| `--world-port N` | port for the mock workspace (default 8801) |
| `--no-world` | do not start a mock workspace (use one that is already running) |

Settings live in `ui/config.json`. Each key can also be set with an environment variable `UI_<KEY>`
(for example `UI_USER_NAME=Asha`). Keys: `user_name`, `user_org`, `brand`, `ui_port`, `engine_url`,
`world_port`, `world_url`, `world_public_url` (the address the *assistant* uses to reach the workspace; from
Docker that is `http://host.docker.internal:8801`), `start_world`, `demo_start`, `persona_dir`,
`world_admin_token`.

**Do not use this page while the score loop (`harness.run`) is running against the same assistant.** The page
sends its own messages and, on "Start fresh", wipes the assistant's memory.

**Ports.** This page only ever listens on 8080 and starts the mock workspace on 8801 (the fake assistant used for
development listens on 8001). It never listens on 8000 (the real assistant) or on 8100 to 8299.

## The screens

- **Chat.** A box with a Tell | Ask | Do switch (Cmd/Ctrl+1, 2, 3). Which one you pick decides which call is made; the page
  never guesses. "Sent" on a Tell only means the message call came back ok. The first screen has a "Not sure where to start?"
  row of five cards (Tell, Ask, Change something, Forget something, Do): each picks the mode and fills the box, and you press
  send. If a line ends in "?" outside Ask, the page offers to switch; it never switches for you.
- **Routines.** A routine is a name, an instruction in plain words, and how to run it: **Ask** (the default) or **Do**.
  **Run now** sends an Ask routine to `/answer` and shows the reply as a brief card with its sources and the Show my work
  panel; a Do routine goes to `/act` and shows a job card with the apps it used and the same panel. "Evening brief" is
  ready-made, and always an Ask: *Sum up my day
  for me: what's still pending, what changed, and what I should remember for tomorrow.* Make your own with the form; edit or
  delete any of them. Routines live in this browser only (localStorage). Nothing runs on a schedule and nothing runs on the
  server: you press Run now.
- **Memory.** A read-only look at what the assistant holds: counts, every stored fact (what it is, its status, which
  message it came from, who said it), and the forget receipts. It reads the assistant's own read-only views (`GET /ui/state`,
  `/ui/items`, `/ui/forgotten`). There is no edit or delete button anywhere, and no route to do either. If the assistant has no
  such views, the screen says so and shows nothing.
- **Apps.** The seven apps of the organisers' mock workspace (Slack, Calendar, Email, Docs, Tasks, Reminders, Contacts)
  with what the assistant can do in each, whether the workspace answers, and how often the app turned up in the steps of
  jobs run this session. Read-only: nothing to connect. "Try it" puts an example in the Do box; you press send.
- **The "..." menu** (top right):
  - *Start fresh* (asks first): wipes the assistant's memory, reloads the mock workspace, clears the chat and restarts the demo clock.
  - *Practice week* (asks first): starts fresh, then replays the sample persona's messages (`data/dev/persona_a/stream.jsonl`) one
    at a time with their own ids and times. A live ticker shows each one, the box is off until they are all in, and Stop ends
    it early. A message that fails is logged and skipped, never sent again.
  - *Are we connected?*: the assistant's and the workspace's addresses, whether each answers, the address the assistant uses to
    reach the workspace, the demo clock, the workspace's clock, and the time the assistant thinks it is.

### Forget receipts

After every Tell the page reads the assistant's delete log (`GET /ui/forgotten`). If it grew, the new receipt is shown under
the "Sent" sticker: **counts only**, in the assistant's own numbers, with a playful line only when something was actually
removed. The message that asked for the forget is then hidden everywhere this page keeps it (the thread, the page server's
ledger, the sources of earlier answers, what is stored in the tab) and stays only as a "Forgotten · id" placeholder. The page hides
exactly the message ids a receipt names; if a receipt ever lists more ids, those are hidden too. Today's receipts name only the
request, so an *older* message that held the forgotten fact stays visible in the thread; the assistant no longer returns it.

### Show my work

Every answer, job reply and brief has the same panel (open by default):

1. Stat tiles: sources, steps, how many looked and did, how many worked and didn't, how long it took.
2. *Where I got this* (answers only): one card per source with the message id and the quote.
3. *What I did*: a timeline, one card per step. It reads a string, a list of strings, or a list of objects
   (the assistant's tool calls look like `{tool, args, ok, result_summary}`) and shows what it can of anything else. It never crashes
   on a shape it doesn't know.
4. *Behind the scenes*: what this page did (how it sent it, the demo time; for a job, the workspace clock it set and the address it
   handed over).
5. *Show raw*: exactly what came back, untouched.

## What it calls

Only these. The page itself talks to nothing but `ui/serve.py`.

**The assistant** (the engine, port 8000): `GET /health`, `POST /reset`, `POST /message`, `POST /answer`,
`POST /act`. Exactly as in `SPEC.md`. Questions and jobs are never sent to `/message`. A routine's Run now is an ordinary `/answer`.

**The assistant's read-only views** (only if it has them): `GET /ui/forgotten` after every message, and `GET /ui/state`, `/ui/items`
for the Memory screen. They never change anything.

**The mock workspace** (`python3 -m world.server`, started from the repo root with
`--port 8801 --persona data/dev/persona_a --date 2026-11-14 --clock 2026-11-14T20:00:00+05:30`):
- `GET /health`: is it up, and what is its clock.
- `POST /admin/clock`: before every job, set its clock to the latest message's time.
- `POST /admin/load`: only on "Start fresh". It wipes the workspace back to its starting state.

The assistant's jobs use the workspace's tools at the address the page hands it (`mcp_url` and `tools_url`).

## How time works

The assistant is only told what time it is by the timestamp on the latest message (`SPEC.md`). So:

- The demo clock starts at **14 Nov 2026, 20:00** (+05:30) and ticks in real time. It restarts on "Start fresh".
- Each Tell is stamped with the demo clock, or one second after the previous message if that is later.
- Before every job the workspace's clock is moved to the latest message's time, so both agree.
- Ask, Do and Run now need at least one Tell first. Until then the page says so.

## Safety

- The page server listens on `127.0.0.1` only, serves only `ui/web/`, and refuses calls from other websites.
- The mock workspace is started on `0.0.0.0` so that Docker can reach it, unless you pass `--engine-local`
  (then `127.0.0.1` only). Its admin calls are open unless you set `world_admin_token`.
- No keys, no `.env`, no model calls, nothing downloaded: all fonts are system fonts, all icons are inline.

## Third-party libraries

None. The server is Python's standard library. The page is plain HTML, CSS and JavaScript.

## Files

`serve.py` (the server), `config.json`, `web/` (`index.html`, `app.css`, `app.js`, `icons.js`, and `work.js`: the plain
logic for reading the assistant's steps and keeping routines), `dev/` (the fake assistant, `smoke.py`, `work_test.js`),
`start.command`, `DESIGN.md` (the look and the voice).

## Developing and testing

```bash
python3 ui/dev/fake_engine.py                                    # a fake assistant on :8001 (dev only)
python3 ui/serve.py --engine http://localhost:8001 --engine-local
python3 ui/dev/smoke.py                                          # checks the server, the step reader, routines and the wording
```

With the fake assistant the page shows a red "FAKE ENGINE - dev only" banner. The real server never does.
`smoke.py` starts its own copies on 8001, 8080 and 8801, so stop any dev copies first. It also runs
`node ui/dev/work_test.js` when node is installed (the step reader and the routine store); without node those checks are
skipped and it says so. Some browsers keep Cmd/Ctrl+1/2/3 for switching tabs; Alt+1/2/3 also work, and the toggle always
works with the mouse and arrow keys.

## Manual check (for a person, about five minutes)

1. Open the UI. The dot is green and the clock shows 14 Nov. The greeting sounds like a friend ("Hey ..., what should I hold on to?").
2. Tell "hello". A Sent sticker appears.
3. Ask something. An answer card with a **Show my work** panel: stat tiles, where it came from (message id and quote), a timeline.
4. Do something. A reply, Apps I used, and a timeline where each step says Looked or Did and Worked or Didn't work. Open **Show raw**.
5. Routines: open the screen. The Evening brief is there, ready-made (an Ask). Press **Run now**. A brief card comes back with its sources and the same panel.
   Make one with **Do** ("Remind me tomorrow at 9 am to stretch."), run it: a job card with Apps I used comes back.
6. Make your own routine (name and plain words), run it, edit it, delete it. Refresh: it is still there (and the Evening brief can be brought back).
7. Apps: seven tiles, the counters go up after a job.
8. Menu: Start fresh asks to confirm; Practice week asks to confirm and shows a live ticker.
8b. Memory: Tell "my cat is called Biscuit", then open Memory (the fact is listed, read-only). Tell "Please forget that my cat was called
   Biscuit." A receipt with counts appears under Sent, the request turns into "Forgotten · id", and Memory no longer lists the fact.
9. Stop the assistant. You get a friendly error, a "What happened?" button and a Try again button, and nothing crashes.
10. Refresh the page: the thread stays.
11. Hand it to someone who has not seen it. Can they Tell, Ask and Do without help?
