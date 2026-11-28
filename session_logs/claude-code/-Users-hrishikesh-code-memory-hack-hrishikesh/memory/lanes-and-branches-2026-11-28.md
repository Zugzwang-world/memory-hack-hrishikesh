---
name: lanes-and-branches-2026-11-28
description: "Where the hackathon work lives on 28 Nov afternoon - product name Twine, engine and UI sessions, memcore/, flow one-pager merged into local main (unpushed), open decisions"
metadata:
  node_type: memory
  type: project
  originSessionId: 71a2d39e-37c1-4390-84f6-bc2dfb6a56d3
  modified: 2026-11-28T10:11:50.986Z
---

State as of 15:41 IST on 2026-11-28. Re-check `git worktree list` and `git log --all` for anything newer.

- The product is called Twine. The UI session works in the worktree /Users/hrishikesh/code/memory-hack-hrishikesh/.claude/worktrees/twine-demo-ui-b38c7b (branch claude/twine-demo-ui-b38c7b; ui/DESIGN.md, ui/web/app.css and app.js hold the tokens and the voice). The engine session commits to `main` live in the main checkout, and its uncommitted edits show up there. The memory core is `memcore/` (store, extract, answer, guard, provenance, agent, system, clock, textutil) behind a thin memory.py, with the one model door in engine/llm.py. The default /act is memcore/agent.py; ACT_IMPL=act switches to the second implementation memcore/act.py, only for head-to-head tests.
- One-pager lane (brief: the user flow and the architecture as one HTML page, 60 minutes): built 15:06 to 15:33 by a Sonnet 5.5 subagent in .claude/worktrees/agent-a1b22edd61f08f0a6, branch worktree-agent-a1b22edd61f08f0a6, commits a55564b and 30ba72d, files ui/flow.html and ui/flow-notes.md only. Its claims are pinned to main 6aedc83 (the notes' line numbers for agent.py, store.py and system.py have drifted since the engine's 10ccc05). I checked it: fits 1920x1080, 1440x900 and 1366x768 with no scroll, becomes one tall page under about 900 px, makes no network calls, logs no console errors, and its tokens matched the UI at 15:34.
- Merged into local main at 15:41 IST as merge commit 6dd449b (main had moved to 10ccc05, so no fast-forward). NOT pushed: origin/main was still e373058 with 5 local commits ahead (the engine session's two M5 commits 6aedc83 and 10ccc05, the lane's two, and the merge), so a push would publish the engine's work too. The lane branch and worktree still exist; nothing was deleted.
- Brief-versus-code differences the user still has to decide (the page follows the code): only a delete has a second model call; there are extra "I don't know" paths; the engine returns playful lines from /answer and builds the receipt sentence itself; the GET routes carry state, not the trace; two Anitas stay apart only with different handles; money "never saved" holds only because no approval store exists.

**Why:** the user runs the engine, the UI and the one-pager as separate lanes and expects the main session to merge them, so this is the map of who is where.
**How to apply:** before merging, pushing or citing code, run `git worktree list`, check `git rev-parse --short main` and `git rev-list --count origin/main..main`, and re-read the UI tokens (the UI was still being edited).
