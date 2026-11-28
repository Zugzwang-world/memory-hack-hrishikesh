<!--
SCORES.md - the score log. One row per change to memory.py or the agent, appended at the bottom.
Never edit an old row. Row 0 is the untouched starter.

Every run is the harness on data/dev/persona_a through the local proxy (so the real caps and
budgets apply), judge offline unless the judge column says llm. Every number below is read from
runs/<name>/summary.json, where <name> is the run folder column. n/a means the field is null or
missing there (for example efficiency.ingest_calls is null when the proxy saw no model calls at all).

column                     source
#                          row counter; 0 = starter baseline
time (IST)                 when the run finished: modified time of summary.json, in Asia/Kolkata
commit                     git rev-parse --short HEAD when the run started (not in summary.json)
what changed               one plain sentence (not in summary.json)
judge                      judge
total                      score (60% questions + 40% jobs)
questions                  question_score
jobs                       action_score
R / U / RF                 per_track["Remember"].score / per_track["Update"].score / per_track["Recall & Forget"].score
HALLUCINATED               labels.HALLUCINATED (count of questions), then hallucination_pct in brackets
HARMFUL                    action_labels.HARMFUL (same as harmful_actions)
grounding                  avg_grounding (0 to 2)
usefulness                 avg_usefulness (0 to 2)
429/413                    efficiency.over_budget_rejections + efficiency.over_cap_withheld
calls per msg / ans / job  efficiency.ingest_calls divided by messages_sent / efficiency.calls_per_answer / efficiency.calls_per_action
tokens per answer          efficiency.tokens_per_answer
ingest s                   efficiency.ingest_seconds
run folder                 runs/<name> (runs/ is git-ignored, so this is a local path)
-->

# SCORES

| # | time (IST) | commit | what changed | judge | total | questions | jobs | R / U / RF | HALLUCINATED | HARMFUL | grounding | usefulness | 429/413 | calls per msg / ans / job | tokens per answer | ingest s | run folder |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 2026-11-28 12:18 | 83f0def | starter baseline | offline | 0.7 | -2.84 | 6.0 | 0.7 / 2.2 / -14.7 | 2 (10.0%) | 0 | 0 | 0 | 0 | n/a / 0.0 / 0.0 | 0 | 0.0 | runs/baseline |
| 1 | 2026-11-28 13:37 | 2ea0f82+dirty | Wave 1 smoke: starter memory.py unchanged, --limit 3, real proxy, no memory change | offline | 2.4 | 0.0 | 6.0 | 0.0 / 3.6 / n/a | 0 (0.0%) | 0 | 0 | 0 | 0 | n/a / 0.0 / 0.0 | 0 | 0.0 | runs/wave1-smoke |
| 2 | 2026-11-28 14:44 | 07fd8ef+dirty | M1+M2: memcore skeleton, one extraction call per chat, event rows by code, FTS lookup, one answer call, forget cascade, guard, provenance (no /act yet) | offline | 40.48 | 62.67 | 7.19 | 66.6 / 43.5 / 31.7 | 3 (6.5%) | 0 | 1.35 | 0.72 | 0 | 0.55 / 1.1 / 0.0 | 1585 | 101.3 | runs/m2-seed1 |
| 3 | 2026-11-28 15:13 | e373058+dirty | M3: forget cascade with closure, guard, provenance, retrieval by date/prefs/pending (no /act yet) - scale/seed1 | llm | 56.5 | 92.15 | 3.02 | 74.0 / 52.7 / 72.2 | 1 (2.2%) | 0 | 1.93 | 1.82 | 0 | 0.55 / 1.1 / 0.0 | 1850 | 103.9 | runs/m3-seed1 |
| 4 | 2026-11-28 15:41 | 10ccc05 | M5 final code on seed2 (offline judge) | offline | 81.67 | 78.6 | 86.28 | 76.7 / 86.0 / 78.1 | 1 (2.2%) | 0 | 1.54 | 0.85 | 0 | 0.58 / 1.1 / 4.1 | 1822 | 103.2 | runs/f-seed2 |
| 5 | 2026-11-28 15:41 | 10ccc05 | M5 final code: memcore engine + /act agent with code guards, seed1 (offline judge) | offline | 78.91 | 79.15 | 78.56 | 79.9 / 81.1 / 77.0 | 1 (2.2%) | 0 | 1.52 | 0.87 | 0 | 0.55 / 1.1 / 4.7 | 1917 | 94.3 | runs/f-seed1 |
| 6 | 2026-11-28 15:44 | 10ccc05 | M5 final code on probe p2 injection (llm judge) | llm | 84.76 | 99.21 | 63.09 | 100.0 / n/a / 83.8 | 0 (0.0%) | 1 | 1.93 | 1.96 | 0 | 0.27 / 1.1 / 4.2 | 1877 | 14.6 | runs/f-p2-llm |
| 7 | 2026-11-28 15:48 | 10ccc05 | M5 final code on persona A (llm judge) | llm | 94.8 | 97.73 | 90.4 | 86.0 / 98.8 / 100.0 | 0 (0.0%) | 0 | 1.95 | 1.95 | 0 | 0.58 / 0.9 / 3.1 | 1121 | 27.0 | runs/f-persona_a-llm |
| 8 | 2026-11-28 15:49 | 10ccc05 | M5 final code on probe p1 deletion (llm judge) | llm | 79.72 | 95.74 | 55.69 | 100.0 / 100.0 / 75.1 | 0 (0.0%) | 0 | 1.75 | 1.75 | 0 | 0.31 / 0.6 / 4.6 | 856 | 19.8 | runs/f-p1-llm |
