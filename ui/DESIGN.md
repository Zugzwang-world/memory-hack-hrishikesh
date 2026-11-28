# Twine design system

A small design system for the Twine demo page. It has only the pieces the hackathon demo needs:
talk to the assistant, ask it things, hand it jobs, and see what came back.

## Where it comes from

It is built from five reference screenshots of a consumer assistant app. They were shared in the
coding session and are **not in this repo** (`ui/reference/` stays empty and is git-ignored).
We took *structure, spacing rhythm, type-scale ratios and component patterns* from them. We took no
name, copy, logo, icon, illustration or colour. Everything visible is Twine's own.

| Label | Screenshot | What it showed |
|---|---|---|
| **A** | Home | Left rail with account chip, hero greeting, big composer card, "Connections" row |
| **B** | Meetings | Top toolbar, filter chips, dismissible banner, dashed empty state, grouped list |
| **C** | Routines | Two-column card grid: title, clipped description, footer with meta and app icons |
| **D** | Integrations | Filter chips, row of connected icon tiles, rows with a trailing action |
| **E** | Library | Dashed empty state with one call to action, "start with an idea" cards |

A sixth image (a Settings page) was in the chat. It is out of scope and was not used.

**Kept** only what maps to a Twine element: hero and composer; filter chips become the Tell | Ask | Do
toggle; the banner becomes the dismissible tour banner; cards become result cards; connector rows become
app tiles; empty states; the account chip becomes the user chip; and (added in the second pass) the routine
card and its "start from scratch" button become the Routines screen.
**Dropped:** Meetings, Library, Projects, the chat list, add-connector flows, routine schedules and the
routine library tabs, the model picker, the mic, search, and every illustration.

## Tokens

All colours were checked with the WCAG contrast formula. Text needs 4.5:1, borders and icons 3:1.

| Token | Value | Use | Check |
|---|---|---|---|
| `--canvas` | `#FFF8EE` | page background | ink on it 16.1:1 |
| `--surface` | `#FFFFFF` | cards, composer, dialogs | ink on it 17.0:1 |
| `--ink` | `#1E1A2B` | text, every 2px outline, shadows | |
| `--muted` | `#6A6479` | helper text, captions | 5.4:1 on canvas, 5.7:1 on surface |
| `--hairline` | `#E8DDCB` | decorative dividers only, never the only edge of a control | 1.3:1, so not relied on |
| `--tell` | `#FFC93C` | Tell: ink text | 11.0:1 |
| `--ask` | `#6D52F2` | Ask: white text | 5.1:1 |
| `--do` | `#FF7A59` | Do: ink text | 6.6:1 |
| `--tell-tint` `--ask-tint` `--do-tint` | `#FFF0C2` `#E9E4FF` `#FFE0D6` | quiet fills for chips and stickers | ink 13.6:1 or better |
| `--ok` `--warn` `--error` | `#1FB67A` `#F5A524` `#E5484D` | status dots and fills only | see below |
| `--ok-ink` `--warn-ink` `--error-ink` | `#0A6F4A` `#7A4B00` `#B3232A` | status text | 5.9:1, 7.0:1, 6.2:1 on canvas |
| `--ok-tint` `--warn-tint` `--error-tint` | `#DDF5EA` `#FFEBC7` `#FDE4E4` | status backgrounds | text on them 5.4:1 or better |

Two changes to the starting values, both for contrast:
- Ask grape moved from `#7B61FF` (white text 4.2:1, too low) to `#6D52F2` (5.1:1).
- The plain status colours fail 3:1 on the canvas, so a status dot always has a 2px ink ring (the ring
  gives it 16:1) **and** a text label next to it. Colour is never the only signal.

**Type.** System fonts only, so nothing is downloaded and it works offline.
- Display: `ui-rounded, "SF Pro Rounded", "Arial Rounded MT Bold", system-ui, sans-serif`, weight 700.
- Body: `system-ui, -apple-system, "Segoe UI", sans-serif`.
- Mono: `ui-monospace, "SF Mono", Menlo, monospace` (tool names, raw text).
- Scale from 15px at ratio 1.25: **12 / 15 / 19 / 24 / 30 / 38**. In A the greeting is about 2.5 times the
  body text, which is our 38 : 15. Line height 1.5 for body, 1.15 for display.

**Space** 4 / 8 / 12 / 16 / 24 / 32 / 48. Sections are 24 or 32 apart, controls 8 or 12, as in A and D.
**Radius** cards 20, inputs 16, pills 999, dialogs 24.
**Outline** 2px ink on every control and card.
**Shadow** hard offset `0 3px 0 ink` on buttons and cards (the "sticker"). Pressed: move down 2px and
shrink to `0 1px 0 ink`.
**Motion** 120 to 180 ms. Springy (slight overshoot) on the toggle and when a bubble pops in. All of it is
switched off under `prefers-reduced-motion`.
**Focus** a 3px ink ring with a 3px offset on every control, shown on keyboard focus.

## Layout

- **Shell** (A to E): rail on the left, one big panel on the right. Rail is **208px**. Under 720px the
  rail shrinks to icons.
- **Top bar** (B): right-aligned pills. Twine has the demo clock, the health pill and the "..." menu.
- **Chat column** is at most **760px** wide and centred (A's composer is about this share of the panel).
- **Empty state** (A): greeting, composer in the middle, the Try-it strip, a one-row apps summary.
  After the first send the composer docks to the bottom and the thread takes the column.

## Components

For each: where it came from and what changed.

| Component | From | Kept | Changed |
|---|---|---|---|
| **Rail + nav item** | A to E | Logo top, icon + label rows, active row filled | Only Chat and Apps. Active row is a sticker (white, 2px outline, shadow). No search, no lists, no "More" |
| **User chip** | A (bottom of the rail) | Initials circle, name, presence dot | Name and org come from config. The dot is the engine's health, with an ink ring |
| **Status pill + clock** | B (toolbar), A (corner) | Compact right-aligned controls | Shows the demo clock and a plain health word. Hint: "Demo time follows the mock workspace" |
| **Hero greeting** | A | Big centred greeting above the composer | Rounded display type: "Hi Hrishikesh. What should Twine hold on to?" |
| **Composer** | A | Large rounded card, round send button at the bottom right | No plus, folder, model picker or mic. The mode toggle sits on top, a helper line sits under it |
| **Mode toggle** | B, C, D (filter chips) | Pill group, active chip filled | Bigger. Three modes, each with its own colour and icon. Radio inputs, so arrow keys work |
| **Starter chips** | D (filter chips) | Small pills | "Change something" and "Forget something" appear in Tell mode and fill the box |
| **Try-it strip** | E ("start with an idea" cards) | Icon, title, one-line description on a card | Five cards. They set the mode and fill the box. They never send |
| **Tour banner** | B (banner with Not now / Turn on) | Wide card, dismiss on the right | No illustration: Twine's small knot, a title, one line of help and a "Got it" button |
| **Apps summary row** | A (Connections), D (connected icons) | A single row of small icon tiles with a count | Seven glyph tiles and a link to the Apps screen |
| **User bubble** | none | | Tinted in the mode colour. Right-aligned |
| **Result card** | C (routine card) | Title, clipped body, footer row with meta and small icons | Answer or reply in the body; the time taken is a stat tile in the work panel |
| **Sent sticker** | B (chips) | Small pill | A check, "Sent", the time and the milliseconds. It says nothing more than that |
| **Show my work panel** | D (connected icon tiles) + B (list rows) | Icon tiles, titled rows, muted detail | One panel under every answer and reply: stat tiles, sources, a timeline of steps, "Behind the scenes", "Show raw". Open by default |
| **Stat tile** | D (icon tile) | Small outlined tile with an icon | A number and a word ("4 steps", "1 worked"). Green or red tint only when it means something |
| **Source card** ("Where I got this") | D (icon tile + text) | Icon tile beside text | Shows the message id in mono, the quote (clipped at about 160 characters, click to expand), and who and when if this page sent it. Dashed "I couldn't point to a source" when empty |
| **Timeline step card** ("What I did") | B (list rows with icon tile, title, detail) | Icon tile, title, muted detail | A numbered node on a dashed line, an app tile, "Looked" or "Did", a "Worked" / "Didn't work" badge, arguments and a result line. A failed step turns red |
| **Forget receipt** | B (dashed empty state), D (icon tiles) | Dashed outline, small icon tiles | A dashed card under the "Sent" sticker with the assistant's counts only. A playful line shows only when something was removed |
| **"Forgotten" placeholder** | B (dashed empty state) | Dashed outline | Where a forgotten message was: just "Forgotten" and its id, never words |
| **Memory item** | D (rows with a trailing status) | Icon-free row: title, value, status | Subject · slot, the value, a status badge, the source message id and who said it. Read-only: no buttons |
| **Brief card** | C (routine card) | Title bar, body | A coloured header with the routine's name and time, the reply, then the same work panel |
| **Routine card + form** | C (routine card, "Start from scratch") | Title, clipped description, actions | Name, instruction in plain words, Run now / Edit / Delete. The form is "Make your own". No schedule |
| **App tile** | D (rows with a trailing action) | Icon, name, one-line description, trailing control | Plus a usage line, a reachability dot, and a "Try" button that never sends |
| **Empty state** | B, E | Dashed outline, icon, short title and text | Dashed outline is 2px ink |
| **Buttons** | A to E | Pill buttons, filled for the main action, outlined for the rest | Sticker shadow. Main button is ink on white text |
| **Menu "..."** | C (card menu), A (corner icon) | Small icon button that opens a short list | Three items: Start fresh, Practice week, Connection check |
| **Dialog** | none in A to E | | Same card style as results. Used for confirms and the connection check |

## Icons

Hand-written inline SVG in `web/icons.js`. 24px grid, 2px stroke, round caps and joins, `currentColor`.
No brand logos. The set: send, Tell, Ask, Do, the seven app glyphs (Slack: speech bubble with a hash;
Calendar; Email; Docs; Tasks; Reminders: bell; Contacts), check, clock, chevron, reset, replay, warning,
plus small helpers (close, dots, chat, apps, plug, and repeat for Routines).

**Logo.** A knot drawn with a 2px stroke. It is generated from a trefoil curve: three strands that pass over
and under each other, with a small gap at each under-pass so it reads at 20px. Its meaning ties to the
product: tie it (remember), re-tie it (update), untie it (forget).

## Voice

Casual, the way a friend would say it, never mechanical. The assistant speaks as "I" and to "you".
Short sentences, contractions, no stiff labels.

| Instead of | The page says |
|---|---|
| "Hi Hrishikesh. What should Twine hold on to?" | "Hey Hrishikesh, what should I hold on to?" |
| "Thinking... 0:07" | "Let me think… 0:07" |
| "Working in your apps..." | "On it, working in your apps…" |
| "That did not work" | "Oops, that didn't go through" |
| "No source found" | "I couldn't point to a source for this." |
| "Connection check" | "Are we connected?" |
| "Cancel" | "Never mind" |

Rules:
- The words "endpoint", "evidence", "trace", "payload" and "JSON" never appear in what people read, except
  behind the "Show raw" button. `ui/dev/smoke.py` checks this.
- At most one emoji per screen and none inside results (so far: none at all).
- Friendly is not fake. No canned or invented assistant text anywhere: every word the assistant "says"
  came from the assistant. "Sent" only ever means the message call returned ok. Nothing claims the assistant
  remembered, updated or forgot anything.
- Errors say what happened in plain words and keep the raw cause one click away ("What happened?").

## Show my work

One panel, under every answer and every job reply (and every routine brief). It is how the demo shows what
is going on under the hood, in a structured way:

1. **Stat tiles:** sources, steps, how many looked and how many did, how many worked and how many didn't,
   and how long it took.
2. **Where I got this** (Ask only): one card per source, with the message id and the quote.
3. **What I did:** a timeline with one card per step. A step is drawn from whatever shape the assistant
   sends: a string, a list of strings, or objects (the engine records `{tool, args, ok, result_summary}`).
   Unknown shapes are still shown, never dropped, and never crash the page. Tools that start with a verb like
   send, create, update, cancel, reply, schedule, comment, respond or complete are tagged "Did"; the rest are "Looked".
4. **Behind the scenes:** what this page did around the call (how it was sent, the demo time, and for a job the
   workspace clock and address it handed over).
5. **Show raw:** exactly what came back, untouched.

The reading rules live in `ui/web/work.js` and are tested by `ui/dev/work_test.js`.

## Routines

A routine is a saved instruction in plain words ("Evening brief": sum up my day, what's still pending, what
changed, what to remember for tomorrow). A routine runs as an **Ask** (the default: Run now sends the instruction as a
question and shows a brief card) or as a **Do** (it is sent as a job and shows a job card with the apps used). The Evening brief
is always an Ask. Routines live in the browser only (localStorage); there is no scheduler.

## Accessibility

- Every control reachable by keyboard, with a visible focus ring.
- Results appear in a polite live region. Ticking timers are hidden from screen readers.
- Text contrast 4.5:1 or better, borders and icons 3:1 or better (table above).
- Mode shortcuts: Cmd or Ctrl + 1, 2, 3 (Alt + 1, 2, 3 too, because some browsers keep Cmd/Ctrl + number for tabs).
- Reduced motion switches off every animation.

## Responsive

- 720px and below: rail becomes an icon strip; the user chip shows the avatar and dot only; the clock hint is hidden.
- 520px and below: the Try-it strip becomes one column, the top bar wraps, the greeting shrinks to 24px.
- Short windows: the empty screen scrolls from the top instead of clipping.
