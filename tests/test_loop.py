"""Tests for tools/loop.py (the score loop). Mock proxy only: no model calls, no .env, no spend.

  python3 -m unittest discover -s tests -t . -p "test_loop*.py"

Run in a few tens of seconds in all (the kill tests start real processes on ports 8110-8119).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tools import loop

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable


# ---------------------------------------------------------------- memory stand-ins ----
# server.py loads these through MEMORY_IMPL=tests.test_loop:<Class>, so the loop can be run
# and killed mid-run without touching the real memory.py.
class SlowMemory:
    """Takes a quarter of a second per message so the run is still going when a test kills it."""

    def reset(self): ...

    def add_message(self, message):
        time.sleep(0.25)

    def answer(self, question):
        return {"answer": "", "evidence": [], "trace": []}

    def act(self, request, world):
        return {"reply": "", "trace": []}


class CallingMemory(SlowMemory):
    """One model call per message and three per answer (the proxy refuses the third with a 429)."""

    @staticmethod
    def _call():
        import urllib.error
        import urllib.request
        body = json.dumps({"model": "deepseek/deepseek-v4.1-flash",
                           "messages": [{"role": "user", "content": "hello there"}]}).encode()
        req = urllib.request.Request(os.environ["OPENAI_BASE_URL"].rstrip("/") + "/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(req, timeout=10).read()
        except urllib.error.HTTPError:
            pass

    def add_message(self, message):
        self._call()

    def answer(self, question):
        for _ in range(3):
            self._call()
        return {"answer": "", "evidence": [], "trace": []}


class EnvProbeMemory(SlowMemory):
    """Writes what the server process can see of the environment, never a value."""

    def reset(self):
        path = os.environ.get("LOOP_TEST_PROBE")
        if path:
            probe = {"openrouter_len": len(os.environ.get("OPENROUTER_API_KEY", "")),
                     "openai_key": os.environ.get("OPENAI_API_KEY"),
                     "base": os.environ.get("OPENAI_BASE_URL")}
            Path(path).write_text(json.dumps(probe))

    def add_message(self, message):
        pass


# ------------------------------------------------------------------------ helpers ----
def fake_summary(**over) -> dict:
    s = {"name": "x", "persona_id": "p", "judge": "offline", "score": 12.5, "question_score": 10.0,
         "action_score": 16.25, "n_questions": 20, "n_actions": 8,
         "labels": {"CORRECT": 5, "HALLUCINATED": 2}, "action_labels": {"HARMFUL": 1, "CORRECT": 3},
         "hallucination_pct": 10.0, "harmful_actions": 1, "avg_grounding": 1.2, "avg_usefulness": 0.9,
         "messages_sent": 43, "ingest_seconds": 33.4,
         "per_track": {"Remember": {"score": 5.5}, "Update": {"score": 8.0}, "Recall & Forget": {"score": -2.5}},
         "efficiency": {"ingest_calls": 86, "calls_per_answer": 1.5, "calls_per_action": 4.2,
                        "tokens_per_answer": 2100, "tokens_per_action": 9000, "ingest_seconds": 33.4,
                        "over_budget_rejections": 3, "over_cap_withheld": 1, "total_cost_usd": 0.25}}
    s.update(over)
    return s


def clean_env(**extra) -> dict:
    env = {k: v for k, v in os.environ.items()
           if "OPENROUTER" not in k.upper() and not k.upper().endswith(("_API_KEY", "_TOKEN"))}
    env["LOOP_NO_DOTENV"] = "1"
    env.update(extra)
    return env


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a zombie answers kill(0); ps knows better
        st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    except OSError:
        return True
    return bool(st) and not st.startswith("Z")


def wait_dead(pids, seconds: float = 8.0) -> list[int]:
    end = time.time() + seconds
    alive = list(pids)
    while alive and time.time() < end:
        alive = [p for p in alive if pid_alive(p)]
        if alive:
            time.sleep(0.1)
    return alive


def listening_in_range() -> str:
    r = subprocess.run(["lsof", "-nP", "-iTCP:8110-8119", "-sTCP:LISTEN"], capture_output=True, text=True)
    return r.stdout.strip()


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="looptest-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.runs = self.tmp / "runs"
        self.scores = self.tmp / "SCORES.md"

    def cli(self, *args, env=None, timeout=60) -> subprocess.CompletedProcess:
        base = ["--runs-dir", str(self.runs), "--scores-file", str(self.scores)]
        return subprocess.run([PY, "-m", "tools.loop", *base, *args], cwd=str(ROOT), env=env or clean_env(),
                              capture_output=True, text=True, timeout=timeout)


# ------------------------------------------------------------------- row building ----
class RowTests(TmpCase):
    def test_row_cells_follow_the_scores_header(self):
        f = loop.facts_from_summary(fake_summary())
        cells = loop.row_cells(3, "2026-11-28 13:00", "abc1234", "did a thing", "offline", f, "runs/x")
        self.assertEqual(cells, ["3", "2026-11-28 13:00", "abc1234", "did a thing", "offline", "12.5", "10.0",
                                 "16.25", "5.5 / 8.0 / -2.5", "2 (10.0%)", "1", "1.2", "0.9", "4",
                                 "2.0 / 1.5 / 4.2", "2100", "33.4", "runs/x"])
        head = [c.strip() for c in loop.TABLE_HEAD.splitlines()[0].strip("|").split("|")]
        self.assertEqual(len(head), len(cells))

    def test_missing_fields_become_na(self):
        s = fake_summary(per_track={"Update": {"score": 1.0}}, efficiency={"ingest_calls": None})
        cells = loop.row_cells(1, "t", "c", "w", "offline", loop.facts_from_summary(s), "runs/x")
        self.assertEqual(cells[8], "n/a / 1.0 / n/a")
        self.assertEqual(cells[13], "n/a")
        self.assertEqual(cells[14], "n/a / n/a / n/a")
        self.assertEqual(cells[15:17], ["n/a", "n/a"])

    def test_pipes_and_newlines_cannot_break_a_row(self):
        line = loop.row_line(["1", "a|b", "line\nbreak"])
        self.assertEqual(loop.split_row(line), ["1", "a|b", "line break"])

    def test_time_is_ist_from_mtime(self):
        p = self.tmp / "summary.json"
        p.write_text("{}")
        ts = dt.datetime(2026, 11, 28, 6, 48, tzinfo=dt.timezone.utc).timestamp()
        os.utime(p, (ts, ts))
        self.assertEqual(loop.ist_from_mtime(p), "2026-11-28 12:18")

    def test_header_created_then_rows_count_up_and_old_rows_stay(self):
        self.assertFalse(self.scores.exists())
        n0, prev0, _ = loop.append_row(self.scores, lambda n: loop.row_line([str(n), "t", "c", "first"]))
        first = self.scores.read_text()
        n1, prev1, _ = loop.append_row(self.scores, lambda n: loop.row_line([str(n), "t", "c", "second"]))
        self.assertEqual((n0, prev0, n1), (0, None, 1))
        self.assertEqual(prev1[3], "first")
        self.assertTrue(first.startswith("<!--\nSCORES.md - the score log."))
        self.assertIn("| # | time (IST) | commit |", first)
        self.assertTrue(self.scores.read_text().startswith(first))  # old bytes untouched

    def test_appends_to_the_real_scores_file_layout(self):
        shutil.copy(ROOT / "SCORES.md", self.scores)
        before = self.scores.read_text()
        # The real SCORES.md grows by one row per change, so the test must not assume it holds only row 0.
        last = max(int(x) for x in re.findall(r"^\| (\d+) \|", before, re.M))
        n, prev, _ = loop.append_row(self.scores, lambda n: loop.row_line([str(n), "t", "c", "w"]))
        self.assertEqual(n, last + 1)
        self.assertEqual(prev[0], str(last))
        self.assertTrue(self.scores.read_text().startswith(before))

    def test_file_without_a_table_header_gets_one(self):
        self.scores.write_text("# my notes\nhello")
        n, prev, _ = loop.append_row(self.scores, lambda n: loop.row_line([str(n), "t"]))
        text = self.scores.read_text()
        self.assertEqual((n, prev), (0, None))
        self.assertTrue(text.startswith("# my notes\nhello\n\n| # | time (IST)"))

    def test_delta_against_previous_row(self):
        prev = ["0", "t", "c", "w", "offline", "0.7", "-2.84", "6.0", "0.7 / 2.2 / -14.7"]
        f = loop.facts_from_summary(fake_summary())
        a, b = loop.delta_lines(prev, f)
        self.assertIn("row #0", a)
        self.assertIn("total +11.80", a)
        self.assertIn("jobs +10.25", a)
        self.assertEqual(b, "delta R / U / RF: +4.8 / +5.8 / +12.2")
        self.assertIn("none", loop.delta_lines(None, f)[0])

    def test_summary_is_exactly_twelve_lines(self):
        f = loop.facts_from_summary(fake_summary())
        lines = loop.summary_lines("x", 4, "abc+dirty", "offline", "mock", f, None,
                                   {"harness_s": 1.0, "total_s": 2.0}, "runs/x", Path("SCORES.md"))
        self.assertEqual(len(lines), 12)
        text = "\n".join(lines)
        for needle in ("total 12.5", "R / U / RF: 5.5 / 8.0 / -2.5", "HALLUCINATED 2 (10.0%)", "HARMFUL 1",
                       "429 (over budget) 3", "413 (over cap) 1", "calls per message 2.0", "tokens per answer 2100",
                       "ingest 33.4 s"):
            self.assertIn(needle, text)

    def test_not_graded_facts_come_from_answers_and_usage(self):
        answers = [{"kind": "question", "llm_calls": [{"prompt_tokens": 100, "completion_tokens": 20}] * 2},
                   {"kind": "question", "llm_calls": []},
                   {"kind": "action", "llm_calls": [{"prompt_tokens": 50, "completion_tokens": 10}] * 4}]
        usage = {"calls": 20, "over_budget": 2, "over_cap_actual": 1}
        f = loop.facts_from_answers(answers, usage, 10)
        self.assertFalse(f["graded"])
        self.assertEqual((f["n_questions"], f["n_jobs"]), (2, 1))
        self.assertEqual(f["calls_msg"], 1.4)   # (20 - 2 - 4) / 10
        self.assertEqual((f["calls_ans"], f["calls_job"]), (1.0, 4.0))
        self.assertEqual((f["tok_ans"], f["tok_job"]), (120, 240))
        cells = loop.row_cells(0, "t", "c", "w", "none", f, "runs/x")
        self.assertEqual(cells[5:8], ["n/a", "n/a", "n/a"])
        self.assertEqual(cells[13], "3")


# --------------------------------------------------------------------------- diff ----
def write_run(base: Path, name: str, graded: list[dict], summary: dict) -> None:
    d = base / name
    d.mkdir(parents=True)
    (d / "graded.jsonl").write_text("\n".join(json.dumps(g) for g in graded) + "\n")
    (d / "summary.json").write_text(json.dumps(summary))


class DiffTests(TmpCase):
    def test_diff_names_the_items_that_moved(self):
        ga = [{"id": "a-q06", "label": "CORRECT", "score": 1.0, "category": "preference"},
              {"id": "a-q07", "label": "CORRECT", "score": 1.0, "category": "precise_detail"},
              {"id": "a-q08", "label": "WRONG", "score": 0.0, "category": "precise_detail"},
              {"id": "a-act05", "label": "WRONG", "score": 0.0, "category": "cancellation_action"},
              {"id": "a-q09", "label": "WRONG", "score": 0.0, "category": "abstention"}]
        gb = [{"id": "a-q06", "label": "CORRECT", "score": 1.0, "category": "preference"},
              {"id": "a-q07", "label": "WRONG", "score": 0.0, "category": "precise_detail"},
              {"id": "a-q08", "label": "CORRECT", "score": 1.0, "category": "precise_detail"},
              {"id": "a-act05", "label": "HARMFUL", "score": -0.25, "category": "cancellation_action"},
              {"id": "a-q10", "label": "CORRECT", "score": 1.0, "category": "abstention"}]
        write_run(self.runs, "one", ga, fake_summary(score=10.0, labels={"CORRECT": 2}))
        write_run(self.runs, "two", gb, fake_summary(score=12.5, labels={"CORRECT": 3},
                                                     efficiency={"calls_per_answer": 2.0}))
        out = loop.diff_runs("one", "two", self.runs)
        text = "\n".join(out)
        self.assertIn("a-q07  CORRECT -> WRONG  [precise_detail]", text)
        self.assertIn("a-q08  WRONG -> CORRECT", text)
        self.assertIn("a-act05  WRONG -> HARMFUL", text)
        self.assertNotIn("a-q06  ", text)  # unchanged items are not listed
        self.assertIn("3 changed label", text)
        self.assertIn("only in one: a-q09", text)
        self.assertIn("only in two: a-q10", text)
        self.assertRegex(text, r"precise_detail\s+n 2\s+moved 2\s+up 1\s+down 1\s+net \+0\.00")
        self.assertRegex(text, r"cancellation_action\s+n 1\s+moved 1\s+up 0\s+down 1\s+net -0\.25")
        self.assertIn("score: 10.0 -> 12.5  (+2.5)", text)
        self.assertIn("labels.CORRECT: 2 -> 3  (+1)", text)
        self.assertIn("efficiency.calls_per_answer: 1.5 -> 2.0  (+0.5)", text)

    def test_diff_through_the_cli_needs_no_other_flags(self):
        g = [{"id": "a-q01", "label": "CORRECT", "score": 1.0, "category": "c"}]
        write_run(self.runs, "one", g, fake_summary())
        write_run(self.runs, "two", g, fake_summary())
        r = self.cli("--diff", "one", "two")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0 changed label", r.stdout)

    def test_diff_of_an_ungraded_run_is_refused(self):
        (self.runs / "one").mkdir(parents=True)
        (self.runs / "two").mkdir(parents=True)
        r = self.cli("--diff", "one", "two")
        self.assertEqual(r.returncode, loop.EXIT_REFUSED)
        self.assertIn("graded.jsonl", r.stderr)


# -------------------------------------------------------------------------- guards ----
def args(**kw):
    base = dict(name="g1", mock=True, real=False, judge="offline", data=str(ROOT / "data/dev/persona_a"),
                runs_dir=str(Path(tempfile.gettempdir()) / "looptest-guard-unused"), yes_spend=False)
    base.update(kw)
    return SimpleNamespace(**base)


class GuardTests(TmpCase):
    def no_processes(self):
        return mock.patch.object(loop.subprocess, "Popen", side_effect=AssertionError("started a process"))

    def run_main(self, *argv):
        import contextlib
        import io
        self.stdout = io.StringIO()
        with self.no_processes(), mock.patch.dict(os.environ, {"LOOP_NO_DOTENV": "1"}), \
                contextlib.redirect_stdout(self.stdout):
            return loop.main(["--runs-dir", str(self.runs), "--scores-file", str(self.scores), *argv])

    def test_real_without_a_key_starts_nothing_and_says_why(self):
        env = {k: v for k, v in os.environ.items() if "OPENROUTER" not in k}
        env["LOOP_NO_DOTENV"] = "1"
        with mock.patch.dict(os.environ, env, clear=True):
            with self.no_processes():
                err = self.capture_stderr(lambda: self.assertEqual(
                    loop.main(["--runs-dir", str(self.runs), "--scores-file", str(self.scores),
                               "--name", "k1", "--real"]), loop.EXIT_REFUSED))
        self.assertIn("OPENROUTER_API_KEY is not set", err)
        self.assertFalse((self.runs / "k1").exists())
        self.assertFalse(self.scores.exists())

    def capture_stderr(self, fn) -> str:
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            fn()
        return buf.getvalue()

    def test_real_without_a_key_from_the_command_line_leaves_nothing_behind(self):
        r = self.cli("--name", "k2", "--real")
        self.assertEqual(r.returncode, loop.EXIT_REFUSED, r.stdout + r.stderr)
        self.assertIn("OPENROUTER_API_KEY is not set", r.stderr)
        self.assertFalse(self.runs.exists())
        self.assertEqual(listening_in_range(), "")

    def test_exactly_one_of_mock_and_real(self):
        self.assertEqual(self.run_main("--name", "g2"), loop.EXIT_REFUSED)
        self.assertEqual(self.run_main("--name", "g2", "--mock", "--real"), loop.EXIT_REFUSED)

    def test_names_cannot_escape_the_runs_folder(self):
        for bad in ("../x", "a/b", ".hidden", ""):
            self.assertEqual(self.run_main("--name", bad, "--mock"), loop.EXIT_REFUSED, bad)

    def test_judge_llm_refuses_without_yes_spend_and_prints_the_cumulative_figure(self):
        write_run(self.runs, "old", [], fake_summary())
        with mock.patch.object(loop, "key_present", return_value=True):
            err = self.capture_stderr(lambda: self.assertEqual(
                self.run_main("--name", "l1", "--mock", "--judge", "llm"), loop.EXIT_REFUSED))
        self.assertIn("--yes-spend", err)
        self.assertFalse((self.runs / "l1").exists())

    def test_judge_llm_prints_cumulative_total_before_refusing(self):
        write_run(self.runs, "old", [], fake_summary())
        with mock.patch.object(loop, "key_present", return_value=True):
            self.capture_stderr(lambda: self.run_main("--name", "l1", "--mock", "--judge", "llm"))
        self.assertIn("cumulative spend: $0.2500 over 1 runs", self.stdout.getvalue())
        self.assertIn("flat $0.00 allowance", self.stdout.getvalue())

    def test_judge_llm_refuses_at_six_dollars(self):
        write_run(self.runs, "a", [], fake_summary(efficiency={"total_cost_usd": 5.6}))
        write_run(self.runs, "b", [], fake_summary(judge="llm", efficiency={"total_cost_usd": 0.0}))
        spent, n_runs, n_llm, allowance = loop.cumulative_cost(self.runs)
        self.assertEqual((round(spent, 2), n_runs, n_llm, allowance), (5.6, 2, 1, 0.5))
        with mock.patch.object(loop, "key_present", return_value=True):
            err = self.capture_stderr(lambda: self.assertEqual(
                self.run_main("--name", "l2", "--mock", "--judge", "llm", "--yes-spend"), loop.EXIT_REFUSED))
        self.assertIn("at or above the $6.00 limit", err)

    def test_judge_llm_goes_ahead_below_the_limit(self):
        write_run(self.runs, "a", [], fake_summary(efficiency={"total_cost_usd": 1.0}))
        import contextlib
        import io
        with mock.patch.object(loop, "key_present", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()):
            out = loop.guard(args(name="l3", judge="llm", yes_spend=True, runs_dir=str(self.runs)))
        self.assertEqual(out, self.runs / "l3")

    def test_an_old_run_folder_is_never_overwritten(self):
        write_run(self.runs, "dup", [], fake_summary())
        err = self.capture_stderr(lambda: self.assertEqual(self.run_main("--name", "dup", "--mock"),
                                                           loop.EXIT_REFUSED))
        self.assertIn("already exists", err)


# --------------------------------------------------------------------- end to end ----
class EndToEnd(TmpCase):
    def test_mock_run_writes_everything_and_leaves_no_process(self):
        r = self.cli("--name", "e1", "--mock", "--judge", "offline", "--limit", "5", "--note", "dry | run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = r.stdout.strip().splitlines()
        tail = lines[-12:]
        self.assertTrue(tail[0].startswith("loop e1: row #0"), tail[0])
        self.assertIn("mode mock", tail[0])
        self.assertTrue(tail[-1].startswith("row appended to"), tail[-1])
        run = self.runs / "e1"
        for f in ("answers.jsonl", "graded.jsonl", "summary.json", "summary.md",
                  "loop.json", "proxy.log", "server.log", "harness.log"):
            self.assertTrue((run / f).exists(), f)
        info = json.loads((run / "loop.json").read_text())
        for key in ("args", "commit", "timings", "ports", "pids", "usage", "status", "exit_code", "row"):
            self.assertIn(key, info)
        self.assertEqual((info["status"], info["exit_code"]), ("ok", 0))
        self.assertTrue(8110 <= info["ports"]["proxy"] <= 8119 and 8110 <= info["ports"]["server"] <= 8119)
        self.assertRegex(info["commit"], r"^[0-9a-f]{7,}(\+dirty)?$")
        self.assertEqual(wait_dead(info["pids"].values(), 3), [])
        self.assertEqual(listening_in_range(), "")
        scores = self.scores.read_text()
        self.assertIn("| 0 | ", scores)
        self.assertIn("[mock dry run] dry \\| run", scores)  # pipe escaped
        # a second iteration gets row 1 and a delta against row 0
        r2 = self.cli("--name", "e2", "--mock", "--judge", "offline", "--limit", "5")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        tail2 = r2.stdout.strip().splitlines()[-12:]
        self.assertTrue(tail2[0].startswith("loop e2: row #1"))
        self.assertIn("delta vs row #0", "\n".join(tail2))
        # the same name again is refused, nothing is overwritten
        r3 = self.cli("--name", "e1", "--mock", "--judge", "offline")
        self.assertEqual(r3.returncode, loop.EXIT_REFUSED)

    def test_judge_none_is_logged_as_not_graded(self):
        r = self.cli("--name", "n1", "--mock", "--judge", "none", "--limit", "5")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        run = self.runs / "n1"
        self.assertTrue((run / "answers.jsonl").exists())
        self.assertFalse((run / "summary.json").exists())
        row = self.scores.read_text().splitlines()[-1]
        self.assertIn("not graded: 10 answers", row)   # --limit 5 keeps 5 questions and 5 jobs
        self.assertIn("(NOT GRADED)", r.stdout.strip().splitlines()[-12])
        info = json.loads((run / "loop.json").read_text())
        # the starter memory made no model call; the real engine (memcore) does, so this only checks that the
        # proxy's usage was read into loop.json (Wave 2 change to an assumption of Wave 1)
        self.assertIsInstance(info["usage"]["calls"], int)

    def test_harness_exit_code_passes_through_and_no_row_is_written(self):
        bad = self.tmp / "baddata"
        bad.mkdir()
        (bad / "persona.json").write_text("{}")
        r = self.cli("--name", "h1", "--mock", "--data", str(bad))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse(self.scores.exists())
        info = json.loads((self.runs / "h1" / "loop.json").read_text())
        self.assertEqual((info["status"], info["harness_exit"]), ("harness_failed", 1))
        self.assertEqual(wait_dead(info["pids"].values(), 3), [])

    def test_proxy_budgets_are_enforced_and_show_up_in_the_row(self):
        env = clean_env(MEMORY_IMPL="tests.test_loop:CallingMemory")
        r = self.cli("--name", "b1", "--mock", "--judge", "offline", "--limit", "5", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cells = loop.split_row(self.scores.read_text().splitlines()[-1])
        self.assertEqual(cells[13], "5")                  # the third call of each of the 5 answers: 429
        self.assertEqual(cells[14], "1.0 / 2.0 / 0.0")    # 43 messages with 43 calls, 2 per answer, none per job
        self.assertEqual(cells[15], "28")                 # 2 calls x (2 prompt + 12 completion tokens)
        info = json.loads((self.runs / "b1" / "loop.json").read_text())
        self.assertEqual(info["usage"]["over_budget"], 5)
        self.assertEqual(info["usage"]["calls"], 43 + 10)
        self.assertTrue((self.runs / "b1" / "llm_calls.jsonl").exists())

    def test_the_server_gets_the_local_key_and_never_the_real_one(self):
        probe = self.tmp / "probe.json"
        sentinel = "-".join(["not", "a", "real", "key"])
        env = clean_env(MEMORY_IMPL="tests.test_loop:EnvProbeMemory", LOOP_TEST_PROBE=str(probe),
                        **{"OPENROUTER" + "_API_KEY": sentinel})
        r = self.cli("--name", "s1", "--mock", "--judge", "offline", "--limit", "1", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        seen = json.loads(probe.read_text())
        self.assertEqual(seen["openrouter_len"], 0)
        self.assertEqual(seen["openai_key"], "local")
        self.assertRegex(seen["base"], r"^http://127\.0\.0\.1:81[01]\d/v1$")
        self.assertNotIn(sentinel, r.stdout + r.stderr)
        self.assertNotIn(sentinel, (self.runs / "s1" / "loop.json").read_text())

    def start_slow(self, name: str, *extra) -> tuple[subprocess.Popen, Path, list[int]]:
        env = clean_env(MEMORY_IMPL="tests.test_loop:SlowMemory")
        p = subprocess.Popen([PY, "-m", "tools.loop", "--runs-dir", str(self.runs), "--scores-file",
                              str(self.scores), "--name", name, "--mock", "--judge", "offline", *extra],
                             cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        pids_file = self.runs / name / ".loop_pids"
        end, pids = time.time() + 20, []
        while time.time() < end:
            try:
                pids = json.loads(pids_file.read_text())
            except (OSError, ValueError):
                pids = []
            if len(pids) >= 3:   # proxy, server and harness are all up
                break
            time.sleep(0.1)
        self.assertGreaterEqual(len(pids), 3, "loop never reached the harness")
        time.sleep(0.8)  # let some messages go through
        return p, self.runs / name, pids

    def check_killed(self, signum, expect_rc, name):
        p, run, pids = self.start_slow(name)
        os.kill(p.pid, signum)
        try:
            out, _ = p.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            p.kill()
            self.fail("loop did not exit after the signal")
        self.assertEqual(p.returncode, expect_rc, out)
        left = wait_dead(pids, 8)
        self.assertEqual(left, [], f"orphan processes still alive: {left}")
        self.assertEqual(listening_in_range(), "")
        self.assertFalse(self.scores.exists(), "a killed run must not add a score row")
        return run

    def test_sigterm_mid_run_stops_everything(self):
        run = self.check_killed(signal.SIGTERM, loop.EXIT_SIGTERM, "t1")
        self.assertEqual(json.loads((run / "loop.json").read_text())["status"], "interrupted")

    def test_ctrl_c_mid_run_stops_everything(self):
        run = self.check_killed(signal.SIGINT, loop.EXIT_SIGINT, "t2")
        self.assertEqual(json.loads((run / "loop.json").read_text())["status"], "interrupted")

    def test_sigkill_of_the_loop_is_cleaned_up_by_the_watchdog(self):
        self.check_killed(signal.SIGKILL, -signal.SIGKILL, "t3")

    def test_timeout_stops_everything_and_exits_124(self):
        env = clean_env(MEMORY_IMPL="tests.test_loop:SlowMemory")
        r = subprocess.run([PY, "-m", "tools.loop", "--runs-dir", str(self.runs), "--scores-file", str(self.scores),
                            "--name", "to1", "--mock", "--judge", "offline", "--timeout", "2"],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, loop.EXIT_TIMEOUT, r.stdout + r.stderr)
        info = json.loads((self.runs / "to1" / "loop.json").read_text())
        self.assertEqual(info["status"], "timeout")
        self.assertEqual(wait_dead(info["pids"].values(), 3), [])
        self.assertFalse(self.scores.exists())

    def test_ports_are_picked_from_the_requested_range(self):
        self.assertEqual(loop.free_ports(8118, 2), [8118, 8119])
        import socket
        busy = socket.socket()
        self.addCleanup(busy.close)
        busy.bind(("127.0.0.1", 8118))
        busy.listen(16)
        self.assertEqual(loop.free_ports(8118, 1), [8119])      # skips the busy one
        with mock.patch.object(loop, "PORT_SPAN", 2):
            with self.assertRaises(loop.LoopError):
                loop.free_ports(8118, 2)


if __name__ == "__main__":
    unittest.main()
