# prompt_history index

Written by `tools/export_history.py`; rewritten on every export. Messages = user + assistant entries in a JSONL transcript. Models = ids on assistant entries (one entry per content block, so a reply can span several). Times are UTC, from the entries themselves; chat exports show the file date.

| File | Source | First | Last | Messages | Models seen |
|---|---|---|---|---|---|
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/0c2046dc-e895-4490-9019-cbdfd58c7e9f.jsonl | main checkout, session 0c2046dc | 2026-11-28T05:31:28.532Z | 2026-11-28T05:31:30.497Z | 2 | <synthetic> x1 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/22393de2-cde5-4ced-bb43-41751426cf12.jsonl | main checkout, session 22393de2 | 2026-11-28T05:42:23.725Z | 2026-11-28T06:16:48.301Z | 54 | <synthetic> x1, claude-sonnet-5-5 x32 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf.jsonl | main checkout, session 257ac01a | 2026-11-28T07:33:03.274Z | 2026-11-28T08:12:35.599Z | 298 | claude-sonnet-5-5 x179 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/5ab7255c-2325-46cb-8720-a3b71385c70d.jsonl | main checkout, session 5ab7255c | 2026-11-28T05:06:00.509Z | 2026-11-28T05:33:25.776Z | 160 | <synthetic> x1, claude-sonnet-5-5 x97 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/71a2d39e-37c1-4390-84f6-bc2dfb6a56d3.jsonl | main checkout, session 71a2d39e | 2026-11-28T05:42:23.810Z | 2026-11-28T06:57:18.715Z | 199 | claude-sonnet-5-5 x122 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/7ace91b7-b4b9-4b13-854b-76456ba848a8.jsonl | main checkout, session 7ace91b7 | 2026-11-28T05:42:23.725Z | 2026-11-28T06:43:00.334Z | 82 | claude-sonnet-5-5 x48 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-a074733dfed9b6f29.jsonl | main checkout, subagent agent-a074733dfed9b6f29 of session 257ac01a | 2026-11-28T07:36:01.142Z | 2026-11-28T07:43:38.585Z | 77 | claude-sonnet-5-5 x47 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-a0cb0e31f27aa91ad.jsonl | main checkout, subagent agent-a0cb0e31f27aa91ad of session 257ac01a | 2026-11-28T07:36:01.142Z | 2026-11-28T07:45:06.648Z | 85 | claude-sonnet-5-5 x52 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-a1b060669721e138c.jsonl | main checkout, subagent agent-a1b060669721e138c of session 257ac01a | 2026-11-28T07:36:01.142Z | 2026-11-28T07:51:10.257Z | 103 | claude-sonnet-5-5 x63 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-a2f898e94a40f231d.jsonl | main checkout, subagent agent-a2f898e94a40f231d of session 257ac01a | 2026-11-28T07:36:01.142Z | 2026-11-28T07:45:10.215Z | 80 | claude-sonnet-5-5 x49 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-a56c1e9b3f385f3d2.jsonl | main checkout, subagent agent-a56c1e9b3f385f3d2 of session 257ac01a | 2026-11-28T07:36:01.142Z | 2026-11-28T07:50:45.910Z | 90 | claude-sonnet-5-5 x55 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-a713b86ad0c2ff35f.jsonl | main checkout, subagent agent-a713b86ad0c2ff35f of session 257ac01a | 2026-11-28T07:36:15.420Z | 2026-11-28T08:00:12.301Z | 279 | claude-sonnet-5-5 x166 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-a72872732df1fdb1d.jsonl | main checkout, subagent agent-a72872732df1fdb1d of session 257ac01a | 2026-11-28T07:35:14.068Z | 2026-11-28T07:46:02.178Z | 85 | claude-sonnet-5-5 x53 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-ab77c588b2e02bed2.jsonl | main checkout, subagent agent-ab77c588b2e02bed2 of session 257ac01a | 2026-11-28T07:35:45.535Z | 2026-11-28T07:45:45.115Z | 143 | claude-sonnet-5-5 x85 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-acc33ce01f29c1901.jsonl | main checkout, subagent agent-acc33ce01f29c1901 of session 257ac01a | 2026-11-28T07:35:28.664Z | 2026-11-28T07:41:32.734Z | 113 | claude-sonnet-5-5 x69 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-ad6c4f71a6dc70021.jsonl | main checkout, subagent agent-ad6c4f71a6dc70021 of session 257ac01a | 2026-11-28T07:36:29.490Z | 2026-11-28T07:48:40.170Z | 99 | claude-sonnet-5-5 x64 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh/257ac01a-f72a-437b-a15f-616bbccaeacf/subagents/agent-ae5821aec3aa68c03.jsonl | main checkout, subagent agent-ae5821aec3aa68c03 of session 257ac01a | 2026-11-28T07:36:01.142Z | 2026-11-28T07:56:10.445Z | 148 | claude-sonnet-5-5 x93 |
| claude-code/-Users-hrishikesh-code-memory-hack-hrishikesh--claude-worktrees-twine-demo-ui-b38c7b/ed700037-2b37-4879-b909-23fceaa4d0d3.jsonl | worktree twine-demo-ui-b38c7b, session ed700037 | 2026-11-28T07:35:16.392Z | 2026-11-28T08:04:30.161Z | 473 | claude-sonnet-5-5 x292 |

Model ids across all transcripts: <synthetic> x3, claude-sonnet-5-5 x1566

Also copied (not listed above): 3 memory notes file(s), 55 session titles and subagent metadata file(s).
