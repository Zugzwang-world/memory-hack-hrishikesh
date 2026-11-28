---
name: hackathon-setup-state
description: "Memory-hackathon setup state, updated 2026-11-28 12:30 IST - .env in place, baseline row 0 pushed, arm64 container OK, repo-local noreply git email (GH007 fix), Docker gotchas"
metadata:
  node_type: memory
  type: project
  originSessionId: 5ab7255c-2325-46cb-8720-a3b71385c70d
  modified: 2026-11-28T06:57:11.196Z
---

Setup of /Users/hrishikesh/code/memory-hack-hrishikesh on 2026-11-28 (setup only, no memory design or code yet).

- `.claude/settings.local.json` pins the coding model to claude-sonnet-5-5 (model, availableModels allowlist, alias and subagent env vars, advisor off). Written from the official docs; not live-tested because headless `claude -p` has an expired CLI login.
- `.venv` is uv CPython 3.12.3 with mcp 2.3.0; requirements.txt holds only comments. Run scripts with `.venv/bin/python`.
- `scripts/smoke_test.py` passes 17/17. `--llm` also says ALL PASSED but skips its LLM section (no reference/agent.py in this kit), so the LLM path is unverified.
- `.env` exists since ~12:15 IST: the user saved the organisers' key file as ~/Downloads/env (no leading dot; left in place, mode 644); I copied it to the repo `.env` (mode 600, git- and docker-ignored) and added OPENAI_BASE_URL / OPENAI_API_KEY / MODEL lines like .env.example. It is the $10 OpenRouter key: runtime and own testing only (RULES.md section 5), not coding; coding runs on the user's own Claude (claude-sonnet-5-5). Gotcha: `docker compose` reads `.env`, so a plain `docker compose up` passes the real key into the container; override with OPENAI_BASE_URL=http://host.docker.internal:8787/v1 OPENAI_API_KEY=x, as the evaluation does.
- Docker Desktop runs (engine 29.0.1, aarch64, 10 CPUs, 8092 MiB, just under 8 GiB). `docker` is not on PATH because /usr/local/bin/docker dangles to /Volumes/Docker; the real binary is /Applications/Docker.app/Contents/Resources/bin/docker. Eleven unrelated Supabase containers ("experiment" project) run on the same engine and will compete for CPU in timing checks.
- Verified 2026-11-28: the starter baseline (offline judge) scores 0.7/100 and is SCORES.md row 0; `docker compose up --build` builds linux/arm64 (47 MB) and `check_submission --live` shows exactly one FAIL (prompt_history). The proxy was run with `--host 127.0.0.1` (shared venue Wi-Fi); the runbook's plain command binds 0.0.0.0.
- Git identity: GitHub rejects pushes that carry the user's private proton email (GH007). Fixed ~12:30 IST by setting repo-local `user.email` to the Zugzwang-world noreply address 273130081+Zugzwang-world@users.noreply.github.com (public, from the initial commit; the global git email is untouched, and worktrees inherit the repo-local one) and re-authoring the two local commits. Pushed a00e51c (.claude/CLAUDE.md) and 079fce3 (SCORES.md); main was in sync with origin/main at 079fce3. `gh` is logged in as Zugzwang-world.

**Why:** the user pasted a two-part brief (standing rules file, then model audit, proxy proof, baseline, container check, SCORES.md, commit and push) and wants everything done fast so the build can start.
**How to apply:** use the full docker path until they fix the link; never put a Claude key in .env (runtime rules allow only deepseek/deepseek-v4.1-flash through OPENAI_BASE_URL and OPENAI_API_KEY). The key is now in `.env`; if another key box ever comes up, see [[explain-before-opening-key-box]].
