"""tools/redact_private.py: rewrites private terms in copies, never prints them, fails closed with no terms."""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from tools import redact_private


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = redact_private.main(argv)
    return code, out.getvalue() + err.getvalue()


class RedactPrivateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        # fabricated terms, built from parts at runtime
        self.handle = "quill" + "fern" + "42"
        self.email = self.handle + "@" + "example" + ".test"
        self.terms = self.dir / "terms.txt"
        self.terms.write_text(f"# private\n{self.email}\n\n{self.handle}\n", encoding="utf-8")
        self.root = self.dir / "ph"
        (self.root / "sub").mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_rewrites_address_and_handle_case_insensitively_and_prints_no_term(self) -> None:
        a = self.root / "a.jsonl"
        b = self.root / "sub" / "b.md"
        c = self.root / "sub" / "c.txt"
        a.write_text(f'{{"x": "mail {self.email} and {self.handle.upper()}"}}\n', encoding="utf-8")
        b.write_text(f"handle {self.handle}", encoding="utf-8")
        c.write_text("nothing private here", encoding="utf-8")
        code, out = _run(["--root", str(self.root), "--terms", str(self.terms)])
        self.assertEqual(code, 0)
        self.assertNotIn(self.handle.lower(), out.lower())
        self.assertNotIn(self.email.lower(), out.lower())
        self.assertNotIn(self.handle.lower(), a.read_text().lower())
        self.assertNotIn(self.handle.lower(), b.read_text().lower())
        self.assertIn("[REDACTED-PRIVATE]", a.read_text())
        self.assertEqual(c.read_text(), "nothing private here")
        self.assertTrue(a.read_text().startswith('{"x": "mail [REDACTED-PRIVATE] and [REDACTED-PRIVATE]"}'))

    def test_check_mode_does_not_write_and_fails_while_a_term_is_present(self) -> None:
        a = self.root / "a.txt"
        a.write_text(f"hello {self.handle}", encoding="utf-8")
        code, out = _run(["--check", "--root", str(self.root), "--terms", str(self.terms)])
        self.assertEqual(code, 1)
        self.assertEqual(a.read_text(), f"hello {self.handle}")
        self.assertNotIn(self.handle.lower(), out.lower())
        _run(["--root", str(self.root), "--terms", str(self.terms)])
        code, _ = _run(["--check", "--root", str(self.root), "--terms", str(self.terms)])
        self.assertEqual(code, 0)

    def test_missing_or_empty_terms_fail_closed(self) -> None:
        code, _ = _run(["--root", str(self.root), "--terms", str(self.dir / "nope.txt")])
        self.assertEqual(code, 2)
        empty = self.dir / "empty.txt"
        empty.write_text("# only a comment\n\n", encoding="utf-8")
        code, _ = _run(["--root", str(self.root), "--terms", str(empty)])
        self.assertEqual(code, 2)

    def test_binary_files_are_rewritten_bytewise_and_symlinks_are_left_alone(self) -> None:
        blob = self.root / "blob.bin"
        blob.write_bytes(b"\x00\x01" + self.handle.encode() + b"\xff\xfe")
        target = self.dir / "outside.txt"
        target.write_text(f"outside {self.handle}", encoding="utf-8")
        link = self.root / "link.txt"
        link.symlink_to(target)
        code, _ = _run(["--root", str(self.root), "--terms", str(self.terms)])
        self.assertEqual(code, 0)
        self.assertEqual(blob.read_bytes(), b"\x00\x01[REDACTED-PRIVATE]\xff\xfe")
        self.assertEqual(target.read_text(), f"outside {self.handle}")


if __name__ == "__main__":
    unittest.main()
