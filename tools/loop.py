"""tools/loop.py: the score loop. One command per iteration.

  python3 -m tools.loop --name try1 --mock --judge offline --limit 5 --note "dry run"
  python3 -m tools.loop --name try2 --real --judge offline --note "added bm25 to recall"
  python3 -m tools.loop --name try3 --real --judge llm --yes-spend --note "check-in"
  python3 -m tools.loop --diff try1 try2

What one iteration does
  1. starts harness.proxy (mock or real) on a free port from --port-base upwards,
  2. starts server.py from this working tree, OPENAI_BASE_URL pointing at that proxy and
     OPENAI_API_KEY=local (the real key never reaches the server),
  3. runs harness.run with --proxy and --world auto (without --proxy the call and token
     budgets are not enforced and local scores come out inflated),
  4. reads the proxy's /usage, stops everything (also on failure, Ctrl-C, SIGTERM and
     timeout, and a small watchdog covers SIGKILL), and
  5. appends one row to SCORES.md and prints a 12-line summary.

Exit codes: 0 ok; the harness's own code (1 bad data, 2 health failure or ABORT) when
harness.run fails, and then no row is written; 3 refused before starting anything (bad
arguments, missing key, spend guard); 4 proxy or server failed to start or died; 124 timeout;
130 Ctrl-C; 143 SIGTERM.

Files it writes: runs/<name>/ (harness output, llm_calls.jsonl, proxy.log, server.log,
harness.log, loop.json) and the scores file. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import errno
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

try:  # POSIX only; used to serialise two loops appending to the same scores file
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.common import load_env  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SPEND_STOP_USD = 6.0          # --judge llm refuses at or above this cumulative figure
LLM_JUDGE_ALLOWANCE_USD = 0.50  # flat allowance per llm-judged run (the judge bypasses the proxy)
PORT_SPAN = 10                # --port-base .. --port-base+9

EXIT_REFUSED, EXIT_STARTUP, EXIT_TIMEOUT, EXIT_SIGINT, EXIT_SIGTERM = 3, 4, 124, 130, 143

# --------------------------------------------------------------------- SCORES.md ----
TABLE_HEAD = (
    "| # | time (IST) | commit | what changed | judge | total | questions | jobs | R / U / RF | HALLUCINATED | "
    "HARMFUL | grounding | usefulness | 429/413 | calls per msg / ans / job | tokens per answer | ingest s | "
    "run folder |\n"
    "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n")

HEADER = """<!--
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

""" + TABLE_HEAD


def fmt(v) -> str:
    """One number as a table cell: n/a for missing, plain str() otherwise (6.0 stays 6.0)."""
    if v is None:
        return "n/a"
    if isinstance(v, float) and v != v:
        return "n/a"
    return str(v)


def num(v):
    """Cell text or value to float, None when it is not a number."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def esc_cell(s: str) -> str:
    return str(s).replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()


def split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [p.strip().replace("\\|", "|") for p in re.split(r"(?<!\\)\|", s)]


def table_rows(text: str) -> list[list[str]]:
    """Data rows of the first table whose header starts with '| # |'."""
    rows, in_table = [], False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("| # |"):
            in_table = True
            continue
        if in_table and s.startswith("|"):
            cells = split_row(s)
            if cells and re.fullmatch(r"-+", cells[0]):
                continue
            rows.append(cells)
    return rows


def next_row_number(rows: list[list[str]]) -> int:
    nums = [int(r[0]) for r in rows if r and r[0].isdigit()]
    return max(nums) + 1 if nums else 0


def append_row(path: Path, make_line) ->tuple[int, list[str] | None, str]:
    """Append one row under a file lock. make_line(n) gets the new row number and returns the
    row text. Creates the file or its table header if missing; never touches an old row.
    Returns (n, previous row cells or None, the row line)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8") as f:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        text = f.read()
        rows = table_rows(text)
        n, prev = next_row_number(rows), (rows[-1] if rows else None)
        pre = ""
        if not text.strip():
            pre = HEADER
        elif "| # |" not in text:
            pre = ("" if text.endswith("\n") else "\n") + "\n" + TABLE_HEAD
        elif not text.endswith("\n"):
            pre = "\n"
        line = make_line(n)
        f.write(pre + line + "\n")
        f.flush()
    return n, prev, line


# ----------------------------------------------------------------------- results ----
def facts_from_summary(s: dict) -> dict:
    """The numbers the row and the summary need, from runs/<name>/summary.json."""
    eff = s.get("efficiency") or {}
    tracks = s.get("per_track") or {}

    def track(name):
        return (tracks.get(name) or {}).get("score")
    sent, ing = s.get("messages_sent"), eff.get("ingest_calls")
    calls_msg = round(ing / sent, 2) if ing is not None and sent else None
    return {
        "graded": True, "total": s.get("score"), "questions": s.get("question_score"),
        "jobs": s.get("action_score"), "n_questions": s.get("n_questions"), "n_jobs": s.get("n_actions"),
        "rurf": [track("Remember"), track("Update"), track("Recall & Forget")],
        "hall": (s.get("labels") or {}).get("HALLUCINATED", 0), "hall_pct": s.get("hallucination_pct"),
        "harmful": (s.get("action_labels") or {}).get("HARMFUL", 0),
        "grounding": s.get("avg_grounding"), "usefulness": s.get("avg_usefulness"),
        "over_budget": eff.get("over_budget_rejections"), "over_cap": eff.get("over_cap_withheld"),
        "calls_msg": calls_msg, "calls_ans": eff.get("calls_per_answer"), "calls_job": eff.get("calls_per_action"),
        "tok_ans": eff.get("tokens_per_answer"), "tok_job": eff.get("tokens_per_action"),
        "ingest_s": eff.get("ingest_seconds"),
    }


def facts_from_answers(answers: list[dict], usage: dict | None, n_messages: int) -> dict:
    """--judge none writes only answers.jsonl, so work out what we can from it and the proxy's /usage."""
    qs = [r for r in answers if r.get("kind") == "question"]
    acts = [r for r in answers if r.get("kind") == "action"]

    def calls(rows):
        return [len(r["llm_calls"]) for r in rows if r.get("llm_calls") is not None]

    def toks(rows):
        return [sum(c.get("prompt_tokens", 0) + c.get("completion_tokens", 0) for c in r["llm_calls"])
                for r in rows if r.get("llm_calls") is not None]

    def mean(xs, nd=1):
        return round(sum(xs) / len(xs), nd) if xs else None
    qc, ac = calls(qs), calls(acts)
    u = usage or {}
    total_calls = u.get("calls")
    ing = max(0, total_calls - sum(qc) - sum(ac)) if total_calls else None
    return {
        "graded": False, "total": None, "questions": None, "jobs": None,
        "n_questions": len(qs), "n_jobs": len(acts), "rurf": [None, None, None], "hall": None, "hall_pct": None,
        "harmful": None, "grounding": None, "usefulness": None,
        "over_budget": u.get("over_budget") if usage else None, "over_cap": u.get("over_cap_actual") if usage else None,
        "calls_msg": round(ing / n_messages, 2) if ing is not None and n_messages else None,
        "calls_ans": mean(qc), "calls_job": mean(ac),
        "tok_ans": round(sum(toks(qs)) / len(qs)) if toks(qs) else None,
        "tok_job": round(sum(toks(acts)) / len(acts)) if toks(acts) else None,
        "ingest_s": None,
    }


def row_cells(n: int, when: str, commit: str, what: str, judge: str, f: dict, run_folder: str) -> list[str]:
    rej = None
    if f["over_budget"] is not None or f["over_cap"] is not None:
        rej = (f["over_budget"] or 0) + (f["over_cap"] or 0)
    hall = "n/a" if f["hall"] is None else f"{f['hall']} ({fmt(f['hall_pct'])}%)"
    return [str(n), when, commit, what, judge, fmt(f["total"]), fmt(f["questions"]), fmt(f["jobs"]),
            " / ".join(fmt(x) for x in f["rurf"]), hall, fmt(f["harmful"]), fmt(f["grounding"]),
            fmt(f["usefulness"]), fmt(rej),
            " / ".join(fmt(f[k]) for k in ("calls_msg", "calls_ans", "calls_job")),
            fmt(f["tok_ans"]), fmt(f["ingest_s"]), run_folder]


def row_line(cells: list[str]) -> str:
    return "| " + " | ".join(esc_cell(c) for c in cells) + " |"


def signed(x, nd=2) -> str:
    return "n/a" if x is None else f"{x:+.{nd}f}"


def delta_lines(prev: list[str] | None, f: dict) -> list[str]:
    """Two summary lines: change in total/questions/jobs and in R/U/RF against the previous row."""
    if not prev or len(prev) < 9:
        return ["delta vs previous row: none (this is the first row)", "delta R / U / RF: none"]

    def d(new, old):
        new, old = num(new), num(old)
        return None if new is None or old is None else new - old
    prev_rurf = [num(x) for x in (prev[8].split(" / ") + ["n/a"] * 3)[:3]]
    return [f"delta vs row #{prev[0]}: total {signed(d(f['total'], prev[5]))}  "
            f"questions {signed(d(f['questions'], prev[6]))}  jobs {signed(d(f['jobs'], prev[7]))}",
            "delta R / U / RF: " + " / ".join(signed(d(a, b), 1) for a, b in zip(f["rurf"], prev_rurf))]


def summary_lines(name: str, n: int, commit: str, judge: str, mode: str, f: dict, prev, timings: dict,
                  run_rel: str, scores_file: Path) -> list[str]:
    graded = f["graded"]
    hall_txt = "n/a" if f["hall"] is None else str(f["hall"]) + " (" + fmt(f["hall_pct"]) + "%)"
    lines = [
        f"loop {name}: row #{n}  commit {commit}  judge {judge}  mode {mode}"
        + ("" if graded else "  (NOT GRADED)"),
        (f"total {fmt(f['total'])}  questions {fmt(f['questions'])} ({fmt(f['n_questions'])})  "
         f"jobs {fmt(f['jobs'])} ({fmt(f['n_jobs'])})") if graded else
        f"scores n/a (not graded); {fmt(f['n_questions'])} answers, {fmt(f['n_jobs'])} jobs recorded",
        "R / U / RF: " + " / ".join(fmt(x) for x in f["rurf"]),
        f"HALLUCINATED {hall_txt}  HARMFUL {fmt(f['harmful'])}",
        f"429 (over budget) {fmt(f['over_budget'])}  413 (over cap) {fmt(f['over_cap'])}",
        f"calls per message {fmt(f['calls_msg'])}  per answer {fmt(f['calls_ans'])}  per job {fmt(f['calls_job'])}",
        f"tokens per answer {fmt(f['tok_ans'])}  per job {fmt(f['tok_job'])}",
        f"ingest {fmt(f['ingest_s'])} s  (harness {timings.get('harness_s')} s, loop total {timings.get('total_s')} s)",
    ]
    lines += delta_lines(prev, f)
    lines += [f"run folder {run_rel}  (loop.json, llm_calls.jsonl, logs inside)", f"row appended to {scores_file}"]
    assert len(lines) == 12, lines
    return lines


# ------------------------------------------------------------------ small helpers ----
class LoopError(Exception):
    def __init__(self, msg: str, code: int, status: str = "failed"):
        super().__init__(msg)
        self.code, self.status = code, status


class Interrupted(BaseException):
    """Raised by the signal handler. BaseException so no 'except Exception' can swallow it."""
    def __init__(self, signum: int):
        super().__init__(signum)
        self.signum = signum


def say(msg: str) -> None:
    print(f"[loop] {msg}", flush=True)


def now_ist() -> dt.datetime:
    return dt.datetime.now(IST)


def ist_from_mtime(path: Path) -> str:
    return dt.datetime.fromtimestamp(path.stat().st_mtime, tz=IST).strftime("%Y-%m-%d %H:%M")


def git(*args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def commit_label(scores_file: Path) -> tuple[str, bool]:
    """Short HEAD plus '+dirty' when tracked or new files differ. The scores file and runs/ are
    ignored for that check: the loop itself changes them."""
    head = (git("rev-parse", "--short", "HEAD") or "").strip()
    if not head:
        return "unknown", False
    skip = {"runs"}
    try:
        skip.add(str(scores_file.resolve().relative_to(ROOT.resolve())))
    except ValueError:
        pass
    dirty = False
    for line in (git("status", "--porcelain") or "").splitlines():
        path = line[3:].split(" -> ")[-1].strip().strip('"')
        if path in skip or path.startswith("runs/"):
            continue
        dirty = True
        break
    return (head + "+dirty" if dirty else head), dirty


def key_present() -> bool:
    """Boolean only. Looks at the environment and .env (via harness.common.load_env); never prints a value."""
    if not os.environ.get("LOOP_NO_DOTENV"):
        load_env()
    return bool(os.environ.get("OPENROUTER_API_KEY"))


def cumulative_cost(runs_dir: Path) -> tuple[float, int, int, float]:
    """Sum of efficiency.total_cost_usd over runs/*/summary.json, plus a flat allowance per llm-judged run."""
    spent, n_runs, n_llm = 0.0, 0, 0
    for f in sorted(runs_dir.glob("*/summary.json")):
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        n_runs += 1
        c = (s.get("efficiency") or {}).get("total_cost_usd")
        spent += float(c) if isinstance(c, (int, float)) else 0.0
        n_llm += 1 if s.get("judge") == "llm" else 0
    allowance = LLM_JUDGE_ALLOWANCE_USD * n_llm
    return spent, n_runs, n_llm, allowance


def free_ports(base: int, count: int) -> list[int]:
    found = []
    for port in range(base, base + PORT_SPAN):
        s = socket.socket()
        s.settimeout(0.3)
        try:
            if s.connect_ex(("127.0.0.1", port)) != errno.ECONNREFUSED:   # a listener, or not sure: busy
                continue
        finally:
            s.close()
        busy = False
        for host in ("127.0.0.1", "0.0.0.0"):
            s = socket.socket()
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # the servers use it too: TIME_WAIT is not busy
            try:
                s.bind((host, port))
            except OSError:
                busy = True
            finally:
                s.close()
        if busy:
            continue
        found.append(port)
        if len(found) == count:
            return found
    raise LoopError(f"need {count} free ports in {base}-{base + PORT_SPAN - 1}, found {len(found)}", EXIT_STARTUP)


def http_get_json(url: str, timeout: float = 2.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


def server_env(port: int, proxy_port: int) -> dict:
    """Environment for server.py. Anything that looks like a secret is blanked (set to empty, not
    removed, because server.py's .env loader only fills variables that are unset), so the real
    key stays with the proxy."""
    env = dict(os.environ)
    for k in list(env):
        ku = k.upper()
        if k != "OPENAI_API_KEY" and ("OPENROUTER" in ku or ku.endswith(("_API_KEY", "_TOKEN", "_SECRET"))):
            env[k] = ""
    env.update(PORT=str(port), OPENAI_BASE_URL=f"http://127.0.0.1:{proxy_port}/v1", OPENAI_API_KEY="local",
               PYTHONUNBUFFERED="1")
    return env


# Watches the loop. If the loop dies without cleaning up (kill -9) it kills the recorded process groups.
_WATCHDOG = r"""
import json, os, signal, sys, time
parent, pids_file = int(sys.argv[1]), sys.argv[2]
while os.getppid() == parent:
    time.sleep(0.2)
try:
    pgids = json.load(open(pids_file))
except Exception:
    pgids = []
for sig in (signal.SIGTERM, signal.SIGKILL):
    for g in pgids:
        try:
            os.killpg(int(g), sig)
        except Exception:
            pass
    time.sleep(1.0)
"""


class Children:
    """Every process the loop starts, each in its own session so a whole group can be stopped."""

    def __init__(self, pids_file: Path):
        self.pids_file = pids_file
        self.procs: list[tuple[str, subprocess.Popen]] = []
        self.watchdog: subprocess.Popen | None = None

    def _record(self) -> None:
        try:
            self.pids_file.write_text(json.dumps([p.pid for _, p in self.procs if p.poll() is None]))
        except OSError:
            pass

    def start_watchdog(self) -> None:
        self._record()
        self.watchdog = subprocess.Popen(
            [sys.executable, "-I", "-c", _WATCHDOG, str(os.getpid()), str(self.pids_file)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    def start(self, label: str, argv: list[str], env: dict, log: Path) -> subprocess.Popen:
        with open(log, "ab") as lf:
            p = subprocess.Popen(argv, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL, stdout=lf,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        self.procs.append((label, p))
        self._record()
        return p

    def dead(self, skip: tuple[str, ...] = ()) -> tuple[str, subprocess.Popen] | None:
        for label, p in self.procs:
            if label not in skip and p.poll() is not None:
                return label, p
        return None

    def stop_all(self, grace: float = 4.0) -> None:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            live = [p for _, p in self.procs if _group_alive(p)]
            if not live:
                break
            for p in live:
                try:
                    os.killpg(p.pid, sig)
                except (ProcessLookupError, PermissionError):
                    pass
            end = time.time() + (grace if sig == signal.SIGTERM else 2.0)
            while time.time() < end and any(_group_alive(p) for p in live):
                time.sleep(0.05)
        for _, p in self.procs:
            try:
                p.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        try:
            self.pids_file.write_text("[]")
        except OSError:
            pass
        if self.watchdog is not None and self.watchdog.poll() is None:
            self.watchdog.terminate()
            try:
                self.watchdog.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.watchdog.kill()


def _group_alive(p: subprocess.Popen) -> bool:
    """True while any process of p's group exists (p itself may already be reaped)."""
    if p.poll() is None:
        return True
    try:
        os.killpg(p.pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def wait_ready(url: str, label: str, proc: subprocess.Popen, log: Path, timeout: float) -> None:
    end = time.time() + timeout
    while time.time() < end:
        if proc.poll() is not None:
            raise LoopError(f"{label} exited with code {proc.returncode} while starting (see {log})", EXIT_STARTUP)
        try:
            http_get_json(url, timeout=1.0)
            return
        except Exception:
            time.sleep(0.1)
    raise LoopError(f"{label} was not healthy at {url} after {timeout:.0f}s (see {log})", EXIT_STARTUP)


def last_log_line(path: Path) -> str:
    try:
        lines = [x for x in path.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
    except OSError:
        return ""
    return lines[-1][:160] if lines else ""


# ------------------------------------------------------------------------ the run ----
def valid_name(name: str | None) -> bool:
    return bool(name) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) is not None


def guard(a) -> Path:
    """Everything that must hold before any process starts. Raises LoopError(code 3) to refuse."""
    if not valid_name(a.name):
        raise LoopError("--name is required and may use letters, digits, dot, dash and underscore only", EXIT_REFUSED)
    if a.mock == a.real:
        raise LoopError("choose exactly one of --mock (no spend, canned replies) or --real", EXIT_REFUSED)
    data = Path(a.data)
    if not data.is_dir():
        raise LoopError(f"--data {a.data} is not a folder", EXIT_REFUSED)
    runs_dir = Path(a.runs_dir)
    if a.real or a.judge == "llm":
        if not key_present():
            why = "--real" if a.real else "--judge llm"
            raise LoopError(f"OPENROUTER_API_KEY is not set (looked in the environment and .env), and {why} "
                            f"needs it. Nothing was started. Use --mock with --judge none or offline for a dry run.",
                            EXIT_REFUSED)
    if a.judge == "llm":
        spent, n_runs, n_llm, allowance = cumulative_cost(runs_dir)
        total = spent + allowance
        say(f"cumulative spend: ${spent:.4f} over {n_runs} runs in {runs_dir}, plus a flat ${allowance:.2f} "
            f"allowance (${LLM_JUDGE_ALLOWANCE_USD:.2f} for each of {n_llm} llm-judged runs: the LLM judge calls "
            f"OpenRouter directly, so the proxy does not count it) = ${total:.4f}; this run adds another "
            f"${LLM_JUDGE_ALLOWANCE_USD:.2f}; limit ${SPEND_STOP_USD:.2f}")
        if not a.yes_spend:
            raise LoopError("--judge llm spends money; add --yes-spend to go ahead. Nothing was started.",
                            EXIT_REFUSED)
        if total >= SPEND_STOP_USD:
            raise LoopError(f"cumulative ${total:.2f} is at or above the ${SPEND_STOP_USD:.2f} limit; "
                            f"refusing. Nothing was started.", EXIT_REFUSED)
    out = runs_dir / a.name
    for stale in ("summary.json", "answers.jsonl", "llm_calls.jsonl"):
        if (out / stale).exists():
            raise LoopError(f"{out / stale} already exists; old runs are never overwritten. Pick a new --name.",
                            EXIT_REFUSED)
    return out


def rel_to_root(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT.resolve()))
    except ValueError:
        return str(p)


def run_loop(a) -> int:
    if not os.environ.get("LOOP_NO_DOTENV"):
        load_env()  # so server_env() can blank every secret that server.py's own .env loader would add
    out = guard(a)
    out.mkdir(parents=True, exist_ok=True)
    out_abs, data_abs = out.resolve(), Path(a.data).resolve()
    scores = Path(a.scores_file)
    commit, dirty = commit_label(scores)
    mode = "mock" if a.mock else "real"
    t_start = time.time()
    info: dict = {"name": a.name, "args": {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(a).items()},
                  "mode": mode, "commit": commit, "dirty": dirty, "python": sys.version.split()[0],
                  "started_ist": now_ist().isoformat(timespec="seconds"), "status": "failed", "exit_code": None,
                  "timings": {}, "ports": {}, "pids": {}, "usage": None, "row": None}

    def write_info() -> None:
        info["timings"]["total_s"] = round(time.time() - t_start, 1)
        info["finished_ist"] = now_ist().isoformat(timespec="seconds")
        try:
            (out_abs / "loop.json").write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def on_signal(signum, _frame):
        raise Interrupted(signum)
    old = {s: signal.signal(s, on_signal) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    children = Children(out_abs / ".loop_pids")
    rc = 1
    try:
        children.start_watchdog()
        p_proxy, p_server = free_ports(a.port_base, 2)
        info["ports"] = {"proxy": p_proxy, "server": p_server}
        py = sys.executable
        proxy_argv = [py, "-m", "harness.proxy", "--host", "127.0.0.1", "--port", str(p_proxy),
                      "--log", str(out_abs / "llm_calls.jsonl")] + (["--mock"] if a.mock else [])
        say(f"{a.name}: {mode} proxy on :{p_proxy}, server on :{p_server}, judge {a.judge}")
        proxy = children.start("proxy", proxy_argv, dict(os.environ), out_abs / "proxy.log")
        wait_ready(f"http://127.0.0.1:{p_proxy}/health", "proxy", proxy, out_abs / "proxy.log", a.startup_timeout)
        server = children.start("server", [py, str(ROOT / "server.py")], server_env(p_server, p_proxy),
                                out_abs / "server.log")
        wait_ready(f"http://127.0.0.1:{p_server}/health", "server", server, out_abs / "server.log", a.startup_timeout)
        info["timings"]["startup_s"] = round(time.time() - t_start, 1)

        h_argv = [py, "-m", "harness.run", "--system", f"http://127.0.0.1:{p_server}", "--data", str(data_abs),
                  "--out", str(out_abs), "--name", a.name, "--proxy", f"http://127.0.0.1:{p_proxy}",
                  "--world", "auto", "--judge", a.judge]
        if a.limit:
            h_argv += ["--limit", str(a.limit)]
        info["harness_argv"] = h_argv[1:]
        t_h = time.time()
        hlog = out_abs / "harness.log"
        harness = children.start("harness", h_argv, dict(os.environ), hlog)
        info["pids"] = {label: p.pid for label, p in children.procs}
        last_beat, last_line = time.time(), ""
        while harness.poll() is None:
            if time.time() - t_h > a.timeout:
                raise LoopError(f"timed out: harness still running after {a.timeout:.0f}s; stopped everything",
                                EXIT_TIMEOUT, "timeout")
            gone = children.dead(skip=("harness",))
            if gone:
                raise LoopError(f"{gone[0]} exited with code {gone[1].returncode} during the run "
                                f"(see {out_abs / (gone[0] + '.log')})", EXIT_STARTUP)
            if time.time() - last_beat > 20:
                last_beat, line = time.time(), last_log_line(hlog)
                if line and line != last_line:
                    say(f"harness: {line}")
                    last_line = line
            time.sleep(0.1)
        info["timings"]["harness_s"] = round(time.time() - t_h, 1)
        rc = harness.returncode
        info["harness_exit"] = rc
        try:
            info["usage"] = http_get_json(f"http://127.0.0.1:{p_proxy}/usage", timeout=3)
        except Exception as e:
            say(f"could not read proxy /usage: {type(e).__name__}")
        info["status"] = "ok" if rc == 0 else "harness_failed"
        if rc != 0:
            say(f"harness.run exited with {rc}; no row written (see {hlog}). Last lines:")
            try:
                for ln in [x for x in hlog.read_text(encoding="utf-8", errors="replace").splitlines()
                           if x.strip()][-5:]:
                    print("    " + ln[:200], flush=True)
            except OSError:
                pass
    except LoopError as e:
        say(str(e))
        rc, info["status"], info["error"] = e.code, e.status, str(e)
    except Interrupted as e:
        rc = EXIT_SIGINT if e.signum == signal.SIGINT else EXIT_SIGTERM
        info["status"], info["error"] = "interrupted", f"signal {e.signum}"
        say(f"interrupted by signal {e.signum}; stopping everything")
    finally:
        for s in old:
            signal.signal(s, signal.SIG_IGN)  # nothing may break the cleanup
        children.stop_all()
        info["exit_code"] = rc
        write_info()
        for s, h in old.items():
            signal.signal(s, h if h is not None else signal.SIG_DFL)
    if info["status"] != "ok":
        return rc

    # ---- the row ----
    summary_path = out_abs / "summary.json"
    note = a.note.strip() or "(no note)"
    if a.mock:
        note = "[mock dry run] " + note
    n_messages = 0
    try:
        n_messages = sum(1 for ln in (data_abs / "stream.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip())
    except OSError:
        pass
    if a.judge == "none":
        answers_path = out_abs / "answers.jsonl"
        try:
            answers = [json.loads(ln) for ln in answers_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        except (OSError, ValueError):
            answers = []
        facts = facts_from_answers(answers, info["usage"], n_messages)
        note += f" (not graded: {len(answers)} answers)"
        when_src = answers_path
    else:
        if not summary_path.exists():
            say(f"harness.run exited 0 but wrote no {summary_path}; no row written")
            info["status"] = "no_summary"
            write_info()
            return 1
        facts = facts_from_summary(json.loads(summary_path.read_text(encoding="utf-8")))
        when_src = summary_path
    run_rel = rel_to_root(out_abs)

    def make_line(n: int) -> str:
        return row_line(row_cells(n, ist_from_mtime(when_src), commit, note, a.judge, facts, run_rel))
    n, prev, line = append_row(scores, make_line)
    info["row"], info["row_number"] = line, n
    write_info()
    for ln in summary_lines(a.name, n, commit, a.judge, mode, facts, prev, info["timings"], run_rel, scores):
        print(ln, flush=True)
    return 0


# ------------------------------------------------------------------------- --diff ----
def flatten(obj, prefix: str = "") -> dict:
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    else:
        out[prefix] = obj
    return out


def resolve_run(arg: str, runs_dir: Path) -> Path:
    for cand in (Path(arg), runs_dir / arg):
        if cand.is_dir():
            return cand
    raise LoopError(f"no run folder {arg} (tried it as a path and under {runs_dir})", EXIT_REFUSED)


def read_graded(run: Path) -> dict:
    path = run / "graded.jsonl"
    if not path.exists():
        raise LoopError(f"{path} is missing: --diff needs graded runs (--judge offline or llm)", EXIT_REFUSED)
    rows = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.strip():
            r = json.loads(ln)
            rows[str(r["id"])] = r
    return rows


def diff_runs(a_arg: str, b_arg: str, runs_dir: Path) -> list[str]:
    ra, rb = resolve_run(a_arg, runs_dir), resolve_run(b_arg, runs_dir)
    ga, gb = read_graded(ra), read_graded(rb)
    common = [i for i in ga if i in gb]
    moved = [i for i in common if ga[i].get("label") != gb[i].get("label")]
    L = [f"diff {ra.name} -> {rb.name}",
         f"items: {len(common)} in both, {len(moved)} changed label, {len(common) - len(moved)} unchanged"]
    for i in moved:
        x, y = ga[i], gb[i]
        sa, sb = x.get("score"), y.get("score")
        d = f" ({signed(sb - sa)})" if isinstance(sa, (int, float)) and isinstance(sb, (int, float)) else ""
        L.append(f"  {i}  {x.get('label')} -> {y.get('label')}  [{y.get('category') or x.get('category')}]  "
                 f"score {fmt(sa)} -> {fmt(sb)}{d}")
    only_a, only_b = [i for i in ga if i not in gb], [i for i in gb if i not in ga]
    if only_a:
        L.append(f"only in {ra.name}: {', '.join(only_a)}")
    if only_b:
        L.append(f"only in {rb.name}: {', '.join(only_b)}")
    cats: dict = {}
    for i in common:
        c = cats.setdefault(gb[i].get("category") or ga[i].get("category") or "uncategorised",
                            {"n": 0, "moved": 0, "up": 0, "down": 0, "net": 0.0})
        c["n"] += 1
        sa, sb = ga[i].get("score"), gb[i].get("score")
        delta = (sb - sa) if isinstance(sa, (int, float)) and isinstance(sb, (int, float)) else 0.0
        c["net"] += delta
        if i in moved:
            c["moved"] += 1
        c["up"] += 1 if delta > 0 else 0
        c["down"] += 1 if delta < 0 else 0
    L.append("per category (items in both): n, label changes, score up, score down, net score change")
    for name, c in sorted(cats.items()):
        L.append(f"  {name:<28} n {c['n']:<3} moved {c['moved']:<3} up {c['up']:<3} down {c['down']:<3} "
                 f"net {c['net']:+.2f}")
    sa_path, sb_path = ra / "summary.json", rb / "summary.json"
    if sa_path.exists() and sb_path.exists():
        fa, fb = flatten(json.loads(sa_path.read_text())), flatten(json.loads(sb_path.read_text()))
        L.append("summary.json keys that changed:")
        changed = 0
        for k in sorted(set(fa) | set(fb)):
            if k == "name" or fa.get(k) == fb.get(k):
                continue
            va, vb = fa.get(k), fb.get(k)
            d = ""
            if num(va) is not None and num(vb) is not None and not isinstance(va, str) and not isinstance(vb, str):
                d = f"  ({num(vb) - num(va):+.4g})"
            L.append(f"  {k}: {fmt(va)} -> {fmt(vb)}{d}")
            changed += 1
        if not changed:
            L.append("  (none)")
    else:
        L.append("summary.json missing in one of the runs: key changes not shown")
    return L


# --------------------------------------------------------------------------- CLI ----
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tools.loop", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", help="run name; the run folder is <runs-dir>/<name>")
    p.add_argument("--data", default=str(ROOT / "data" / "dev" / "persona_a"),
                   help="persona folder (default data/dev/persona_a in the repo)")
    p.add_argument("--mock", action="store_true", help="mock proxy: no upstream calls, no spend (dry runs only)")
    p.add_argument("--real", action="store_true", help="real proxy; needs OPENROUTER_API_KEY (checked, never printed)")
    p.add_argument("--judge", choices=["none", "offline", "llm"], default="offline")
    p.add_argument("--limit", type=int, default=0, help="harness --limit: cuts questions and jobs, not the stream")
    p.add_argument("--note", default="", help="the 'what changed' cell of the SCORES.md row")
    p.add_argument("--scores-file", default=str(ROOT / "SCORES.md"), help="default: SCORES.md in the repo")
    p.add_argument("--port-base", type=int, default=8110, help="first port tried; ports base..base+9 are used")
    p.add_argument("--yes-spend", action="store_true", help="required for --judge llm")
    p.add_argument("--diff", nargs=2, metavar=("A", "B"), help="compare two runs (names or folders) and exit")
    p.add_argument("--runs-dir", default=str(ROOT / "runs"), help=argparse.SUPPRESS)
    p.add_argument("--timeout", type=float, default=2400.0, help="seconds for harness.run before it is stopped (124)")
    p.add_argument("--startup-timeout", type=float, default=60.0, help="seconds to wait for proxy and server health")
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        if a.diff:
            print("\n".join(diff_runs(a.diff[0], a.diff[1], Path(a.runs_dir))))
            return 0
        return run_loop(a)
    except LoopError as e:
        print(f"[loop] {e}", file=sys.stderr, flush=True)
        return e.code


if __name__ == "__main__":
    sys.exit(main())
