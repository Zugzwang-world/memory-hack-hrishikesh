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
