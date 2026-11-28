# DECLARED

Every library, API, model and any pre-written code used by this repo. One row each.
All project code is written on 2026-11-28, after kickoff. No code was brought in from before the event.

| name | version | where used | why |
|---|---|---|---|
| Python standard library | 3.12 (container), 3.9 and 3.12 (dev) | engine/, tools/, tests/ | the only dependency of Wave 1 code (urllib, json, http.server, unittest) |
| deepseek/deepseek-v4.1-flash | n/a | runtime, through OPENAI_BASE_URL only (engine/llm.py) | the one allowed runtime model |
| Claude Sonnet 5.5 (claude-sonnet-5-5) | n/a | coding assistant and its subagents | allowed coding model (RULES.md section 4) |
| Organisers' starter kit (harness/, world/, scripts/, server.py, memory.py starter, Dockerfile, docker-compose.yml, data/dev/persona_a) | as shipped | evaluation, mock world, packaging | provided by the organisers, unmodified |
| OpenRouter | n/a | local development only: the organisers' harness/proxy.py forwards to it, and harness/judge.py calls it for --judge llm | runs outside the container; never reached at evaluation |
