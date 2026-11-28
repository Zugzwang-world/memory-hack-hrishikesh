# Standing rules (set by the repo owner, Tipstat Memory Hack, 28 Nov 2026)

- What we build: the complete memory and /act agent of a personal assistant, covering all three tracks (Remember, Update, Recall & Forget) end to end, plus a human-friendly interface with striking visual design on top. The harness sees only the five endpoints; the interface is for people and must never change how those endpoints behave.
- Design decisions are mine. If a task needs a design choice my brief does not make, stop and ask me.
- Never edit Dockerfile, docker-compose.yml, harness/, world/, scripts/, RULES.md, AGENTS.md or CLAUDE.md. Never special-case the practice data.
- Runtime calls go only through OPENAI_BASE_URL with deepseek/deepseek-v4.1-flash. Embedding models are local and downloaded in build.sh.
- Score loop: after every change to memory.py or the agent, run the harness on data/dev/persona_a through the local proxy so the real caps and budgets apply; --judge offline for every run, --judge llm at check-ins and before freeze; one new SCORES.md row per change, never editing old rows.
- Keep the container honest: docker compose up --build, then scripts/check_submission.py --live, after each major change.
- Parallel lanes run as subagents on claude-sonnet-5-5 in worktrees inside this folder; the main session merges them.
- My deadline is 16:00 for everything submittable; 16:00 to 17:00 is buffer.
- Small commits pushed to main, real timestamps, plain messages; .env never committed.
- After each change, explain in plain words what the code now does.

## Runbook (mechanical)
- Python: always `.venv/bin/python` (the harness needs 3.10+).
- docker is not on PATH. No sudo, never touch /usr/local/bin. Prefix every docker command with `PATH=/Applications/Docker.app/Contents/Resources/bin:$PATH`.
- Secrets: never read, print or echo `.env` or any key, and never ask me to paste one into chat. Test only whether a variable is set and print `set` or `missing`.
- Local loop (proxy 8787, dev server 8010, container 8000):
    .venv/bin/python -m harness.proxy --port 8787
    PORT=8010 OPENAI_BASE_URL=http://localhost:8787/v1 OPENAI_API_KEY=x .venv/bin/python server.py
    .venv/bin/python -m harness.run --system http://localhost:8010 --data data/dev/persona_a --world auto --judge offline --proxy http://localhost:8787 --out runs/<name>
  The proxy needs OPENROUTER_API_KEY in .env; --mock is for dry runs only.
- Container timing checks: `docker update --cpus 4 --memory 6g --memory-swap 6g <container>` (the evaluation box is 4 CPU, 6 GB).
- Models: Hawk Eye records the model of every reply. Lanes and subagents run on claude-sonnet-5-5 only. If anything reports another model, stop and tell me.
- Lanes do not touch SCORES.md and do not push. The main session merges them, runs the score loop, adds the row and pushes.
- Git: .claude/settings.local.json and .claude/worktrees/ stay untracked (check with git check-ignore; if not ignored, add them to .git/info/exclude). Before every push, confirm nothing staged contains a key.
- prompt_history: at export, include every transcript for this repo, worktree folders too, after scanning them for keys.
- SCORES.md: columns and their summary.json sources are in the file's header comment.
