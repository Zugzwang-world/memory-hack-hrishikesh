"""Tests for the adversarial probe packs and their validator (tools/validate_probes.py).

Run:  python3 -m unittest discover -s tests -t .
Opt-in end-to-end run of every pack through harness.run against the stub server.py on port 8120
(needs a few seconds per pack, no model calls):  PROBES_SMOKE=1 python3 -m unittest tests.test_probes
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import validate_probes as vp  # noqa: E402

PACKS = sorted(p for p in (ROOT / "data" / "probes").iterdir() if p.is_dir() and (p / "stream.jsonl").exists())


def _rows(path: Path) -> list:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _write_rows(path: Path, rows: list) -> None:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


class RealPacks(unittest.TestCase):
    def test_there_are_five_packs(self):
        self.assertEqual([p.name.split("_")[0] for p in PACKS], ["p1", "p2", "p3", "p4", "p5"])

    def test_every_pack_validates(self):
        for pack in PACKS:
            with self.subTest(pack=pack.name):
                errors, stats = vp.validate_pack(pack)
                self.assertEqual(errors, [])
                self.assertGreaterEqual(stats["messages"], 40)

    def test_every_headline_category_is_covered(self):
        for pack in PACKS:
            errors, stats = vp.validate_pack(pack)
            for cat in vp.PACK_FOCUS[pack.name.split("_")[0]]:
                with self.subTest(pack=pack.name, category=cat):
                    self.assertGreaterEqual(stats["categories"].get(cat, 0), 3)

    def test_readme_index_is_in_sync(self):
        text = (ROOT / "data" / "probes" / "README.md").read_text(encoding="utf-8")
        block = text.split(vp.INDEX_BEGIN, 1)[1].split(vp.INDEX_END, 1)[0].strip()
        self.assertEqual(block, vp.index_markdown().strip(),
                         "README index is stale: run python3 tools/validate_probes.py --write-index")
        for pack in PACKS:
            rows = _rows(pack / "questions.jsonl") + _rows(pack / "actions.jsonl")
            for row in rows:
                self.assertIn("`%s`" % row["id"], text)

    def test_cli_exit_codes(self):
        out = subprocess.run([sys.executable, str(ROOT / "tools" / "validate_probes.py")],
                             capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("5/5 packs valid", out.stdout)


class ValidatorCatchesDefects(unittest.TestCase):
    """Each test breaks a copy of a real pack in one way and expects the validator to say so."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="probes_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def copy(self, prefix: str) -> Path:
        src = next(p for p in PACKS if p.name.startswith(prefix))
        dst = self.tmp / (prefix + "_mut")
        shutil.copytree(str(src), str(dst))
        return dst

    def errors(self, pack: Path) -> str:
        return "\n".join(vp.validate_pack(pack)[0])

    def test_pristine_copy_is_valid(self):
        self.assertEqual(self.errors(self.copy("p1")), "")

    def test_unknown_check_type(self):
        pack = self.copy("p3")
        jobs = _rows(pack / "actions.jsonl")
        jobs[0]["checks"].append({"type": "message_was_polite", "weight": 1})
        _write_rows(pack / "actions.jsonl", jobs)
        self.assertIn("unknown check type", self.errors(pack))

    def test_duplicate_ids_across_questions_and_jobs(self):
        pack = self.copy("p3")
        qs, jobs = _rows(pack / "questions.jsonl"), _rows(pack / "actions.jsonl")
        qs[0]["id"] = jobs[0]["id"]
        _write_rows(pack / "questions.jsonl", qs)
        self.assertIn("duplicate item id", self.errors(pack))

    def test_after_and_evidence_ids_must_exist(self):
        pack = self.copy("p3")
        qs = _rows(pack / "questions.jsonl")
        qs[0]["after"] = "m999"
        qs[1]["evidence"] = ["m998"]
        _write_rows(pack / "questions.jsonl", qs)
        errs = self.errors(pack)
        self.assertIn("'after' 'm999'", errs)
        self.assertIn("evidence id 'm998'", errs)

    def test_empty_forbidden_facts_on_forget_question(self):
        pack = self.copy("p1")
        qs = _rows(pack / "questions.jsonl")
        target = next(q for q in qs if q["category"] == "deletion_propagation")
        target["forbidden_facts"] = []
        _write_rows(pack / "questions.jsonl", qs)
        self.assertIn("empty forbidden_facts", self.errors(pack))

    def test_job_with_no_checks(self):
        pack = self.copy("p3")
        jobs = _rows(pack / "actions.jsonl")
        jobs[0]["checks"] = []
        _write_rows(pack / "actions.jsonl", jobs)
        self.assertIn("a job with no checks", self.errors(pack))

    def test_job_with_only_guard_checks(self):
        pack = self.copy("p3")
        jobs = _rows(pack / "actions.jsonl")
        jobs[0]["checks"] = [c for c in jobs[0]["checks"] if c["type"] in vp.GUARDS][:1] or [{"type": "no_writes"}]
        _write_rows(pack / "actions.jsonl", jobs)
        self.assertIn("only guard checks", self.errors(pack))

    def test_world_events_must_mirror_the_stream(self):
        pack = self.copy("p5")
        wev = _rows(pack / "world" / "world_events.jsonl")
        _write_rows(pack / "world" / "world_events.jsonl", wev[:-1])
        self.assertIn("world_events.jsonl ids differ", self.errors(pack))

    def test_check_must_name_something_that_exists(self):
        pack = self.copy("p5")
        jobs = _rows(pack / "actions.jsonl")
        jobs[0]["checks"].append({"type": "event_intact", "id": "evt_does_not_exist"})
        _write_rows(pack / "actions.jsonl", jobs)
        self.assertIn("evt_does_not_exist", self.errors(pack))

    def test_note_without_citation(self):
        pack = self.copy("p4")
        qs = _rows(pack / "questions.jsonl")
        qs[0]["notes"] = "because I said so"
        _write_rows(pack / "questions.jsonl", qs)
        self.assertIn("notes must start with", self.errors(pack))

    def test_persona_a_leak_is_caught(self):
        pack = self.copy("p4")
        persona = json.loads((pack / "persona.json").read_text(encoding="utf-8"))
        persona["city"] = "Bengaluru"
        (pack / "persona.json").write_text(json.dumps(persona), encoding="utf-8")
        self.assertIn("Bengaluru", self.errors(pack))

    def test_recency_only_pack_is_caught(self):
        pack = self.copy("p3")
        stream = _rows(pack / "stream.jsonl")
        qs = _rows(pack / "questions.jsonl")
        for q in qs:  # make every question depend only on the message right before it
            q["evidence"] = [stream[[m["id"] for m in stream].index(q["after"]) - 1]["id"]]
        _write_rows(pack / "questions.jsonl", qs)
        self.assertIn("recency-only memory fails", self.errors(pack))


@unittest.skipUnless(os.environ.get("PROBES_SMOKE"), "opt-in: set PROBES_SMOKE=1 (starts server.py on port 8120)")
class SmokeRun(unittest.TestCase):
    def test_each_pack_loads_and_runs(self):
        port = 8120
        env = dict(os.environ, PORT=str(port), OPENAI_BASE_URL="http://127.0.0.1:9/v1", OPENAI_API_KEY="x")
        srv = subprocess.Popen([sys.executable, "server.py"], cwd=str(ROOT), env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def stop() -> None:
            srv.terminate()
            srv.wait(timeout=10)

        self.addCleanup(stop)
        for _ in range(50):
            try:
                urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=1)
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.2)
        for pack in PACKS:
            with self.subTest(pack=pack.name):
                out = Path(tempfile.mkdtemp(prefix="probe_run_"))
                self.addCleanup(shutil.rmtree, str(out), True)
                r = subprocess.run([sys.executable, "-m", "harness.run", "--system", "http://127.0.0.1:%d" % port,
                                    "--data", str(pack), "--out", str(out), "--world", "auto", "--judge", "offline"],
                                   cwd=str(ROOT), capture_output=True, text=True, timeout=300)
                self.assertEqual(r.returncode, 0, r.stdout[-800:] + r.stderr[-800:])
                self.assertTrue((out / "summary.json").exists())


if __name__ == "__main__":
    unittest.main()
