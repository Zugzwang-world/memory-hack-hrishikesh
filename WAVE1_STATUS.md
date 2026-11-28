# WAVE1_STATUS

Wave 1 start: 2026-11-28 13:03 IST (60-minute box, so the box ends about 14:03 IST).
Orchestrator: claude-sonnet-5-5, main checkout. Scaffolding SHA: 4b8ae6b1c0d3807512f2196d68b1bc5efdbd0236 (pushed to origin/main).
Lanes launched 13:07 IST, six subagents (general-purpose, worktree isolation, effort xhigh). Lane clock: stop new work 35 min, hard stop 40 min.
All six returned between 13:12 and 13:30 and all six reported model claude-sonnet-5-5.

Python: `python3` is 3.9.6 on this Mac; `.venv/bin/python` is 3.12.3 and is what the runbook uses. Code must run on both, and the gates ran on both.

| lane | branch | status | lane head SHA | merge SHA |
|---|---|---|---|---|
| L4 llm | wave1/L4-llm | MERGED (G1 green) | d418ac2 | e8e0794 |
| L5 world | wave1/L5-world | MERGED (G1 green) | bc0d9c7 | 7f5f0f4 |
| L1 loop | wave1/L1-loop | MERGED (G1 green, loop smoke green) | a6f5d7f | 71f5d76 |
| L3 scale | wave1/L3-scale | MERGED (G1 green) | 03b6b8b | 3b24492 |
| L2 probes | wave1/L2-probes | MERGED (G1 green, 5/5 packs valid) | 60de725 | 59a5ff4 |
| L6 export | wave1/L6-export | MERGED (G1 green) | 748a91a | c880692 |

Step 4 (notes folded, token parity test added) pushed 2ea0f82 at 13:35 IST.
Step 5 (G2, export, report) done about 13:50 IST; see WAVE1_REPORT.md.
Orchestrator additions beyond the brief: tools/redact_private.py (+ test), a .gitignore line for prompt_history/**/tool-results/, and a fix to tests/test_loop.py.
