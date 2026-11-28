"""Tests for tools/export_history.py. Fabricated transcripts only; no real sessions, no .env,
no model calls. Fake keys are built at runtime from parts so this file never holds a
key-shaped literal (the organisers' checker scans .py files).

Run: python3 -m unittest discover -s tests -t .
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tools import export_history as eh

REPO = Path(__file__).resolve().parents[1]


def fake_openrouter() -> str:
    return "sk" + "-or-" + "v1-" + "a1b2c3d4e5f6" * 5


def fake_anthropic() -> str:
    return "sk" + "-ant-" + "api03-" + "Zx9Qw8Er7Ty6" * 3


def fake_openai_project() -> str:
    return "sk" + "-proj-" + "Ab3dE6gH9jK2mN5pQ8" * 2


def fake_openai_classic() -> str:
    return "sk" + "-" + "Ab3dE6gH9jK2mN5pQ8sT1vW4yZ"


def fake_mixed(n: int = 40) -> str:
    return ("Q7x" + "mP2" + "vL9" + "kD4" + "tR8" + "wN5" + "zB3" + "cH6" + "yJ1" + "fG0" * 4)[:n]


ALL_FAKE_KEYS = (fake_openrouter, fake_anthropic, fake_openai_project, fake_openai_classic)


def write(path: Path, text: str = "", data: bytes = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if data is not None else text.encode("utf-8"))
    return path


def transcript(models=("claude-sonnet-5-5",), start="2026-11-28T05:06:00.000Z", extra_text="",
               bad_line=False) -> str:
    """A fabricated Claude Code transcript with one user entry and one assistant entry per model."""
    lines = [
        {"type": "queue-operation", "operation": "enqueue", "timestamp": start, "sessionId": "s1"},
        {"type": "user", "timestamp": start, "message": {"role": "user", "content": "hello " + extra_text}},
    ]
    for i, model in enumerate(models):
        lines.append({"type": "assistant", "timestamp": "2026-11-28T05:%02d:00.000Z" % (10 + i),
                      "message": {"model": model, "id": "msg_%d" % i, "role": "assistant",
                                  "content": [{"type": "text", "text": "ok"}]}})
        lines.append({"type": "assistant", "timestamp": "2026-11-28T05:%02d:30.000Z" % (10 + i),
                      "message": {"model": model, "id": "msg_%d" % i, "role": "assistant",
                                  "content": [{"type": "text", "text": "more"}]}})
    out = [json.dumps(x) for x in lines]
    if bad_line:
        out.append("{not json")
    return "\n".join(out) + "\n"


def run_main(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = eh.main(argv)
    return rc, buf.getvalue()


class TmpCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="l6-")
        self.tmp = Path(self._tmp).resolve()
        self.addCleanup(shutil.rmtree, self._tmp, True)

    def make_projects(self):
        """projects/ with the main checkout, a worktree, a look-alike and an unrelated folder."""
        self.main = self.tmp / "code" / "my-repo"
        self.main.mkdir(parents=True)
        self.projects = self.tmp / "projects"
        enc = eh.encode_project_path(str(self.main))
        self.enc = enc
        self.main_dir = self.projects / enc
        self.wt_dir = self.projects / (enc + "--claude-worktrees-lane-one-abc123")
        self.lookalike = self.projects / (enc + "2")
        self.unrelated = self.projects / "-Users-someone-else-project"
        self.secret = fake_openrouter()
        write(self.main_dir / "aaaa1111.jsonl", transcript(extra_text="note " + self.secret))
        write(self.main_dir / "aaaa1111" / "custom-title.json", '{"customTitle":"t"}')
        write(self.main_dir / "aaaa1111" / "subagents" / "agent-x1.jsonl", transcript())
        write(self.main_dir / "aaaa1111" / "subagents" / "agent-x1.meta.json", '{"agentType":"general-purpose"}')
        write(self.main_dir / "memory" / "MEMORY.md", "- note\n")
        write(self.wt_dir / "bbbb2222.jsonl", transcript(start="2026-11-28T07:00:00.000Z"))
        write(self.lookalike / "cccc.jsonl", transcript())
        write(self.unrelated / "dddd.jsonl", transcript())
        self.dest = self.tmp / "prompt_history"
        self.dest.mkdir()

    def export(self, **kw):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            counts = eh.export_sessions(self.projects, self.main, self.dest, **kw)
        return counts, buf.getvalue()


# --------------------------------------------------------------------------------------
class ScrubTests(unittest.TestCase):
    def test_prefix_keys_are_redacted(self):
        for make in ALL_FAKE_KEYS:
            key = make()
            text = ("before %s after" % key).encode()
            out, n = eh.scrub(text)
            self.assertEqual(out, b"before [REDACTED] after", make.__name__)
            self.assertEqual(n, 1)

    def test_json_stays_valid_and_value_is_replaced(self):
        key = fake_anthropic()
        line = json.dumps({"type": "user", "message": {"content": "OPENAI_API_KEY=%s then \"api_key\": \"%s\"" %
                                                       (fake_mixed(), key)}})
        out, n = eh.scrub(line.encode())
        obj = json.loads(out.decode())
        self.assertIn("[REDACTED]", obj["message"]["content"])
        self.assertNotIn(key, out.decode())
        self.assertNotIn(fake_mixed(), out.decode())
        self.assertGreaterEqual(n, 2)

    def test_assignments_and_bearer(self):
        v = fake_mixed()
        cases = [
            "OPENAI_API_KEY=%s" % v,
            "export MY_SECRET='%s'" % v,
            'token: "%s"' % v,
            '{"access_token": "%s"}' % v,
            "api_key = %s" % v,
            "Authorization: Bearer %s" % v,
            "curl -H 'Authorization: Bearer %s'" % v,
            "url?apikey=%s&x=1" % v,
        ]
        for case in cases:
            out, n = eh.scrub(case.encode())
            self.assertEqual(n, 1, case)
            self.assertNotIn(v, out.decode(), case)
            self.assertIn("[REDACTED]", out.decode(), case)

    def test_ordinary_text_and_placeholders_are_left_alone(self):
        benign = [
            "OPENAI_API_KEY=local",
            "OPENAI_API_KEY=",
            "OPENAI_API_KEY=[REDACTED]",
            "OPENAI_API_KEY=x",
            "OPENROUTER_API_KEY=paste-your-openrouter-key-here-0123456789",
            'api_key = os.environ.get("OPENAI_API_KEY")',
            'key = os.environ["OPENAI_API_KEY"]',
            "api_key = process.env.S3_SECRET_KEY",
            "secret = MY_SECRET_VALUE_2",
            "Authorization: Bearer ${OPENAI_API_KEY}",
            "Authorization: Bearer $TOKEN",
            "Bearer tokens are sent in a header",
            "max_tokens: 4096",
            '"input_tokens": 1234567890123456',
            "The key insight: use-small-focused-modules-2024-edition",
            "KEY_FILE = /Users/someone/.ssh/id_rsa_2024_backup",
            "We keep the secret: tomorrow at nine in the morning, quietly, with tea",
            "token = refresh_token_handler_v2_cache",
            "TOKEN=" + "A" * 40,
        ]
        for case in benign:
            out, n = eh.scrub(case.encode())
            self.assertEqual((out, n), (case.encode(), 0), case)

    def test_idempotent(self):
        text = ("a %s b OPENAI_API_KEY=%s c Bearer %s" % (fake_openrouter(), fake_mixed(), fake_mixed())).encode()
        once, _ = eh.scrub(text)
        twice, n = eh.scrub(once)
        self.assertEqual(once, twice)
        self.assertEqual(n, 0)

    def test_non_utf8_bytes_pass_through(self):
        blob = b"\xff\xfe\x00binary\x80 " + fake_openrouter().encode() + b" tail\xc3"
        out, n = eh.scrub(blob)
        self.assertEqual(out, b"\xff\xfe\x00binary\x80 [REDACTED] tail\xc3")
        self.assertEqual(n, 1)

    def test_long_lines_are_not_quadratic(self):
        started = time.time()
        eh.scrub(("Aa1Bb2Cc3" * 150000).encode())          # 1.3 MB with no separators
        eh.scrub((("key" * 3 + " ") * 100000).encode())     # many keywords, no assignments
        eh.scrub(("KEY" + "a" * 300000).encode())            # a keyword followed by a huge name
        self.assertLess(time.time() - started, 10)


class NotHardcodedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("check_submission", REPO / "scripts" / "check_submission.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls.hardcoded = mod.HARDCODED

    def test_sources_do_not_match_the_organisers_regex(self):
        for rel in ("tools/export_history.py", "tests/test_export_history.py"):
            text = (REPO / rel).read_text(encoding="utf-8")
            self.assertIsNone(self.hardcoded.search(text), rel)

    def test_pattern_strings_do_not_match_it(self):
        for name, pattern in eh.PREFIX_RULES:
            self.assertIsNone(self.hardcoded.search(pattern), name)

    def test_checker_script_is_quiet_about_our_files(self):
        work = self.tmp_copy()
        out = subprocess.run([sys.executable, str(REPO / "scripts" / "check_submission.py"), str(work)],
                             capture_output=True, text=True).stdout
        self.assertNotIn("hard-coded", out)

    def tmp_copy(self) -> Path:
        d = Path(tempfile.mkdtemp(prefix="l6-chk-"))
        self.addCleanup(shutil.rmtree, str(d), True)
        for rel in ("tools/export_history.py", "tests/test_export_history.py"):
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(str(REPO / rel), str(d / rel))
        return d

    def test_scrubber_covers_everything_the_organisers_regex_flags(self):
        for make in (fake_openrouter, fake_anthropic, fake_openai_project):
            sample = "x " + make() + " y"
            self.assertIsNotNone(self.hardcoded.search(sample), make.__name__)
            out, _ = eh.scrub(sample.encode())
            self.assertIsNone(self.hardcoded.search(out.decode()), make.__name__)


# --------------------------------------------------------------------------------------
class DiscoveryTests(TmpCase):
    def test_encoding_matches_real_claude_code_folder_names(self):
        self.assertEqual(
            eh.encode_project_path("/Users/hrishikesh/code/memory-hack-hrishikesh"),
            "-Users-hrishikesh-code-memory-hack-hrishikesh")
        self.assertEqual(
            eh.encode_project_path("/Users/hrishikesh/code/memory-hack-hrishikesh/.claude/worktrees/twine-demo-ui-b38c7b"),
            "-Users-hrishikesh-code-memory-hack-hrishikesh--claude-worktrees-twine-demo-ui-b38c7b")

    def test_main_checkout_from_a_worktree_path(self):
        main = self.tmp / "repo"
        wt = main / ".claude" / "worktrees" / "agent-abc"
        wt.mkdir(parents=True)
        self.assertEqual(eh.main_checkout(wt), main.resolve())
        self.assertEqual(eh.main_checkout(main), main.resolve())

    def test_main_checkout_for_a_worktree_outside_dot_claude(self):
        main = self.tmp / "main"
        other = self.tmp / "elsewhere"
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        try:
            for cmd, cwd in ((["git", "init", "-q", str(main)], self.tmp),
                              (["git", "commit", "-q", "--allow-empty", "-m", "init"], main),
                              (["git", "worktree", "add", "-q", str(other), "-b", "wt"], main)):
                subprocess.run(cmd, cwd=str(cwd), env=env, check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git unavailable")
        self.assertEqual(eh.main_checkout(other), main.resolve())

    def test_matches_main_and_worktrees_only(self):
        self.make_projects()
        found = [p.name for p in eh.find_project_dirs(self.projects, self.main)]
        self.assertEqual(found, sorted([self.main_dir.name, self.wt_dir.name]))

    def test_extra_project_is_exact(self):
        self.make_projects()
        found = [p.name for p in eh.find_project_dirs(self.projects, self.main, [self.unrelated.name])]
        self.assertIn(self.unrelated.name, found)
        self.assertNotIn(self.lookalike.name, found)

    def test_similar_folders_are_hinted_not_copied(self):
        main = self.tmp / "memory-hack-person"
        main.mkdir()
        projects = self.tmp / "projects"
        (projects / eh.encode_project_path(str(main))).mkdir(parents=True)
        (projects / "-Users-x-code-tipstat-memory-hack").mkdir()
        (projects / "-Users-x-code-other").mkdir()
        matched = eh.find_project_dirs(projects, main)
        self.assertEqual(eh.similar_unmatched(projects, main, matched), ["-Users-x-code-tipstat-memory-hack"])


# --------------------------------------------------------------------------------------
class ExportTests(TmpCase):
    def test_copies_whole_tree_with_relative_paths_and_scrubs_only_secrets(self):
        self.make_projects()
        counts, _ = self.export()
        base = self.dest / "claude-code"
        expect = [
            self.main_dir.name + "/aaaa1111.jsonl",
            self.main_dir.name + "/aaaa1111/custom-title.json",
            self.main_dir.name + "/aaaa1111/subagents/agent-x1.jsonl",
            self.main_dir.name + "/aaaa1111/subagents/agent-x1.meta.json",
            self.main_dir.name + "/memory/MEMORY.md",
            self.wt_dir.name + "/bbbb2222.jsonl",
        ]
        for rel in expect:
            self.assertTrue((base / rel).is_file(), rel)
        self.assertEqual(counts.new, len(expect))
        self.assertFalse((base / self.lookalike.name).exists())
        self.assertFalse((base / self.unrelated.name).exists())
        # secret-free files are byte identical
        for rel in expect[1:]:
            src = self.projects / rel
            self.assertEqual((base / rel).read_bytes(), src.read_bytes(), rel)
        # the transcript with a secret differs only by the replacement
        src_text = (self.projects / expect[0]).read_text()
        out_text = (base / expect[0]).read_text()
        self.assertEqual(out_text, src_text.replace(self.secret, "[REDACTED]"))
        for line in out_text.splitlines():
            json.loads(line)
        for f in base.rglob("*"):
            if f.is_file():
                self.assertNotIn(self.secret.encode(), f.read_bytes())

    def test_idempotent_and_never_deletes(self):
        self.make_projects()
        self.export()
        base = self.dest / "claude-code"
        snap = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in base.rglob("*") if p.is_file()}
        counts, _ = self.export()
        self.assertEqual((counts.new, counts.updated), (0, 0))
        self.assertEqual(counts.unchanged, len(snap))
        self.assertEqual(snap, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in base.rglob("*") if p.is_file()})
        # an extra file in the destination and a source that vanished are both left alone
        extra = write(base / "keep-me.txt", "mine")
        (self.projects / self.wt_dir.name / "bbbb2222.jsonl").unlink()
        self.export()
        self.assertTrue(extra.exists())
        self.assertTrue((base / self.wt_dir.name / "bbbb2222.jsonl").exists())

    def test_grown_session_is_updated(self):
        self.make_projects()
        self.export()
        src = self.main_dir / "aaaa1111.jsonl"
        src.write_text(src.read_text() + json.dumps({"type": "user", "timestamp": "2026-11-28T09:00:00.000Z",
                                                       "message": {"content": "later"}}) + "\n")
        counts, _ = self.export()
        self.assertEqual((counts.new, counts.updated), (0, 1))
        self.assertIn("later", (self.dest / "claude-code" / self.main_dir.name / "aaaa1111.jsonl").read_text())

    def test_dry_run_writes_nothing(self):
        self.make_projects()
        counts, out = self.export(dry_run=True)
        self.assertGreater(counts.new, 0)
        self.assertEqual(list(self.dest.rglob("*")), [])
        self.assertIn("new claude-code/", out)

    def test_env_files_are_skipped_and_never_opened(self):
        self.make_projects()
        write(self.main_dir / ".env", "OPENAI_API_KEY=%s\n" % fake_mixed())
        write(self.main_dir / ".env.local", "x")
        opened = []
        eh._OPEN_HOOK = opened.append
        self.addCleanup(setattr, eh, "_OPEN_HOOK", None)
        counts, _ = self.export()
        self.assertEqual(counts.skipped_env, 2)
        self.assertTrue(opened)
        self.assertFalse([p for p in opened if os.path.basename(p).startswith(".env")])
        self.assertFalse(list((self.dest / "claude-code").rglob(".env*")))

    def test_symlinks_are_not_followed(self):
        self.make_projects()
        outside = write(self.tmp / "outside.txt", "outside")
        try:
            os.symlink(str(outside), str(self.main_dir / "link.txt"))
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        counts, _ = self.export()
        self.assertEqual(counts.skipped_other, 1)
        self.assertFalse((self.dest / "claude-code" / self.main_dir.name / "link.txt").exists())


class ChatTests(TmpCase):
    def test_chat_files_are_copied_scrubbed_and_never_overwrite_each_other(self):
        secret = fake_anthropic()
        a = write(self.tmp / "one" / "chat.md", "hello %s\n" % secret)
        b = write(self.tmp / "two" / "chat.md", "other chat\n")
        write(self.tmp / "dir" / "x.json", '{"a": 1}')
        write(self.tmp / "dir" / "sub" / "y.txt", "plain")
        write(self.tmp / "dir" / "image.png", "not a chat", )
        write(self.tmp / "dir" / ".env", "SECRET=" + fake_mixed())
        opened = []
        eh._OPEN_HOOK = opened.append
        self.addCleanup(setattr, eh, "_OPEN_HOOK", None)
        dest = self.tmp / "ph"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            counts = eh.export_chats([str(a), str(b), str(self.tmp / "dir")], dest)
        chats = dest / "chats"
        self.assertTrue((chats / "chat.md").exists())
        collided = [p for p in chats.glob("chat.*.md")]
        self.assertEqual(len(collided), 1)
        self.assertEqual({(chats / "chat.md").read_text(), collided[0].read_text()},
                         {"hello [REDACTED]\n", "other chat\n"})
        self.assertTrue((chats / "dir" / "x.json").exists())
        self.assertTrue((chats / "dir" / "sub" / "y.txt").exists())
        self.assertFalse((chats / "dir" / "image.png").exists())
        self.assertEqual(counts.skipped_env, 1)
        self.assertFalse([p for p in opened if os.path.basename(p).startswith(".env")])
        self.assertNotIn(secret, "".join(p.read_text() for p in chats.rglob("*") if p.is_file()))


# --------------------------------------------------------------------------------------
class CheckTests(TmpCase):
    def build_tree(self):
        key = fake_openrouter()
        self.key = key
        t = self.tmp / "tree"
        write(t / "src" / "ok.py", "import os\nkey = os.environ.get('OPENAI_API_KEY')\nOPENAI_API_KEY = 'local'\n")
        write(t / "notes" / "leak.txt", "a\nb\ncarry %s on\nd\n" % key)
        write(t / "prompt_history" / "x.jsonl", "{}\n" + json.dumps({"c": "tok " + key}) + "\n")
        write(t / ".claude" / "settings.local.json", '{"k": "%s"}\n' % key)
        write(t / ".git" / "config", "leak %s\n" % key)
        write(t / "wt" / ".git", "gitdir: %s\n" % key)
        write(t / ".env", "OPENAI_API_KEY=%s\n" % key)
        write(t / ".env.local", "x=%s\n" % key)
        write(t / ".env.example", "OPENROUTER_API_KEY=paste-your-key-here-0123456789\n")
        write(t / "node_modules" / "m.js", "// %s\n" % key)
        write(t / "bin.dat", data=b"\x00\x01" + key.encode())
        write(t / "big.txt", "pad " * 700 + "\n" + key + "\n")
        write(t / "prompt_history" / "big.jsonl", "pad " * 700 + "\n" + key + "\n")
        return t

    def test_flags_file_and_line_only_and_never_the_match(self):
        t = self.build_tree()
        opened = []
        eh._OPEN_HOOK = opened.append
        self.addCleanup(setattr, eh, "_OPEN_HOOK", None)
        rc, out = run_main(["--check", "--root", str(t), "--max-bytes", "2000"])
        self.assertEqual(rc, 1)
        flags = sorted(l for l in out.splitlines() if l.startswith("FLAG "))
        self.assertEqual(flags, sorted([
            "FLAG .claude/settings.local.json:1",
            "FLAG notes/leak.txt:3",
            "FLAG prompt_history/big.jsonl:2",
            "FLAG prompt_history/x.jsonl:2",
        ]))
        self.assertNotIn(self.key, out)
        self.assertNotIn(self.key[:20], out)
        self.assertIn("skipped 3 .env-named file(s)", out)
        self.assertIn("1 binary", out)
        self.assertIn("1 over 2000 bytes", out)
        self.assertIn("1 file(s) over the size limit under prompt_history/ were scanned anyway", out)
        self.assertFalse([p for p in opened if os.path.basename(p).startswith(".env")])

    def test_clean_tree_passes(self):
        t = self.tmp / "clean"
        write(t / "a.py", "token = os.environ['X']\nOPENAI_API_KEY = 'local'\n")
        write(t / "prompt_history" / "t.jsonl", transcript())
        rc, out = run_main(["--check", "--root", str(t)])
        self.assertEqual(rc, 0, out)
        self.assertNotIn("FLAG", out)

    def test_benign_lines_are_not_flagged(self):
        t = self.tmp / "benign"
        write(t / "loop.py", 'OPENAI_API_KEY = "local"\nheaders = {"Authorization": "Bearer " + key}\n')
        write(t / "doc.md", "OPENAI_API_KEY=local\nOPENAI_API_KEY=[REDACTED]\nOPENAI_API_KEY=\n"
                            "SOME_TOKEN=paste-your-token-here-0123456789\n"
                            "Authorization: Bearer ${OPENAI_API_KEY}\nclient = Client(api_key=os.environ['K'])\n")
        rc, out = run_main(["--check", "--root", str(t)])
        self.assertEqual(rc, 0, out)

    def test_export_then_check_round_trip(self):
        proj = self
        self.make_projects()
        root = self.tmp / "work"
        dest = root / "prompt_history"
        dest.mkdir(parents=True)
        rc, _ = run_main(["--export", "--repo", str(proj.main), "--projects-dir", str(proj.projects),
                          "--dest", str(dest)])
        self.assertEqual(rc, 0)
        rc, out = run_main(["--check", "--root", str(root)])
        self.assertEqual(rc, 0, out)
        # an unscrubbed copy dropped into prompt_history is caught
        shutil.copy(str(proj.main_dir / "aaaa1111.jsonl"), str(dest / "raw.jsonl"))
        rc, out = run_main(["--check", "--root", str(root)])
        self.assertEqual(rc, 1)
        self.assertIn("FLAG prompt_history/raw.jsonl:2", out)
        self.assertNotIn(proj.secret, out)


# --------------------------------------------------------------------------------------
class AuditTests(TmpCase):
    def audit(self, files, scope="export"):
        base = self.tmp / "ph" / "claude-code"
        for name, text in files.items():
            write(base / name, text)
        return run_main(["--audit-models", "--audit-scope", scope, "--dest", str(self.tmp / "ph"),
                         "--projects-dir", str(self.tmp / "none"), "--repo", str(self.tmp)])

    def test_allow_list_is_the_single_constant(self):
        self.assertEqual(eh.ALLOWED_MODELS, frozenset({"claude-sonnet-5-5"}))

    def test_all_allowed_exits_zero(self):
        rc, out = self.audit({"p/a.jsonl": transcript(), "p/s/subagents/b.jsonl": transcript()})
        self.assertEqual(rc, 0, out)
        self.assertIn("claude-sonnet-5-5 entries=2 replies=1", out)
        self.assertNotIn("NOT ALLOWED", out)

    def test_any_other_id_exits_nonzero_and_is_listed_with_file_and_count(self):
        rc, out = self.audit({
            "p/a.jsonl": transcript(),
            "p/b.jsonl": transcript(models=("claude-sonnet-5-5", "<synthetic>")),
            "p/c.jsonl": transcript(models=("claude-opus-9-9", "claude-opus-9-9")),
        })
        self.assertEqual(rc, 1)
        self.assertIn("NOT ALLOWED id=<synthetic> file=export:p/b.jsonl entries=2 replies=1", out)
        self.assertIn("NOT ALLOWED id=claude-opus-9-9 file=export:p/c.jsonl entries=4 replies=2", out)
        self.assertNotIn("NOT ALLOWED id=claude-sonnet-5-5", out)
        self.assertIn("2 not-allowed id(s)", out)

    def test_assistant_entry_without_a_model_is_a_violation(self):
        line = json.dumps({"type": "assistant", "timestamp": "2026-11-28T05:00:00.000Z", "message": {"id": "m"}})
        rc, out = self.audit({"p/a.jsonl": line + "\n"})
        self.assertEqual(rc, 1)
        self.assertIn("NOT ALLOWED id=(none)", out)

    def test_unreadable_line_fails_closed(self):
        rc, out = self.audit({"p/a.jsonl": transcript(bad_line=True)})
        self.assertEqual(rc, 1)
        self.assertIn("UNREADABLE LINES file=export:p/a.jsonl count=1", out)

    def test_nothing_to_audit_is_not_a_pass(self):
        rc, out = run_main(["--audit-models", "--audit-scope", "export", "--dest", str(self.tmp / "empty"),
                            "--projects-dir", str(self.tmp / "none"), "--repo", str(self.tmp)])
        self.assertEqual(rc, 2)

    def test_audits_source_sessions_including_worktrees_and_subagents(self):
        self.make_projects()
        write(self.wt_dir / "bbbb2222.jsonl", transcript(models=("claude-sonnet-5-5", "claude-haiku-x")))
        rc, out = run_main(["--audit-models", "--projects-dir", str(self.projects), "--repo", str(self.main),
                            "--dest", str(self.dest)])
        self.assertEqual(rc, 1)
        self.assertIn("source:%s/aaaa1111/subagents/agent-x1.jsonl" % self.main_dir.name, out)
        self.assertIn("NOT ALLOWED id=claude-haiku-x file=source:%s/bbbb2222.jsonl" % self.wt_dir.name, out)
        self.assertNotIn(self.lookalike.name, out)
        self.assertNotIn(self.unrelated.name, out)

    def test_printed_ids_are_bounded_and_scrubbed(self):
        weird = fake_openrouter() + "\n\x1b[31m" + "x" * 500
        line = json.dumps({"type": "assistant", "message": {"model": weird, "id": "m"}})
        rc, out = self.audit({"p/a.jsonl": line + "\n"})
        self.assertEqual(rc, 1)
        self.assertNotIn(fake_openrouter(), out)
        self.assertNotIn("\x1b", out)
        self.assertLess(max(len(l) for l in out.splitlines()), 400)


# --------------------------------------------------------------------------------------
class IndexTests(TmpCase):
    def test_index_has_file_source_dates_count_and_models_and_is_idempotent(self):
        self.make_projects()
        write(self.projects / self.wt_dir.name / "bbbb2222.jsonl",
              transcript(models=("claude-sonnet-5-5", "other-model"), start="2026-11-28T07:00:00.000Z"))
        chat = write(self.tmp / "c" / "talk.md", "a chat\n")
        rc, _ = run_main(["--chat", str(chat), "--repo", str(self.main), "--projects-dir", str(self.projects),
                          "--dest", str(self.dest)])
        self.assertEqual(rc, 0)
        index = (self.dest / "INDEX.md").read_text()
        main_row = [l for l in index.splitlines() if "aaaa1111.jsonl" in l and "subagents" not in l][0]
        self.assertIn("main checkout, session aaaa1111", main_row)
        self.assertIn("2026-11-28T05:06:00.000Z", main_row)   # first
        self.assertIn("2026-11-28T05:10:30.000Z", main_row)   # last
        self.assertIn("| 3 |", main_row)                       # 1 user entry + 2 assistant entries
        self.assertIn("claude-sonnet-5-5 x2", main_row)
        wt_row = [l for l in index.splitlines() if "bbbb2222.jsonl" in l][0]
        self.assertIn("worktree lane-one-abc123, session bbbb2222", wt_row)
        self.assertIn("other-model x2", wt_row)
        self.assertTrue([l for l in index.splitlines() if "subagent agent-x1 of session aaaa1111" in l])
        self.assertTrue([l for l in index.splitlines() if "chats/talk.md" in l and "chat export" in l])
        self.assertNotIn("README", index)
        before = (self.dest / "INDEX.md").read_bytes()
        rc, out = run_main(["--index", "--repo", str(self.main), "--projects-dir", str(self.projects),
                            "--dest", str(self.dest)])
        self.assertEqual(rc, 0)
        self.assertIn("unchanged", out)
        self.assertEqual(before, (self.dest / "INDEX.md").read_bytes())

    def test_index_survives_a_second_full_export(self):
        self.make_projects()
        args = ["--repo", str(self.main), "--projects-dir", str(self.projects), "--dest", str(self.dest)]
        run_main(args)
        first = (self.dest / "INDEX.md").read_bytes()
        rc, out = run_main(args)
        self.assertEqual(rc, 0)
        self.assertEqual(first, (self.dest / "INDEX.md").read_bytes())
        self.assertIn("index: INDEX.md unchanged", out)


class CliTests(TmpCase):
    def test_default_action_exports_from_a_worktree_path(self):
        self.make_projects()
        wt = self.main / ".claude" / "worktrees" / "agent-zzz"
        wt.mkdir(parents=True)
        rc, out = run_main(["--repo", str(wt), "--projects-dir", str(self.projects), "--dest", str(self.dest)])
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.dest / "claude-code" / self.main_dir.name / "aaaa1111.jsonl").exists())
        self.assertTrue((self.dest / "INDEX.md").exists())
        self.assertNotIn(self.secret, out)

    def test_missing_projects_dir_is_reported(self):
        rc, out = run_main(["--projects-dir", str(self.tmp / "nope"), "--dest", str(self.tmp / "ph"),
                            "--repo", str(self.tmp)])
        self.assertEqual(rc, 2)
        self.assertIn("not found", out)


if __name__ == "__main__":
    unittest.main()
