"""Replace private strings (an email address, a handle) in the exported copies under prompt_history/.

  python3 tools/redact_private.py            # rewrite the copies, print counts only
  python3 tools/redact_private.py --check    # exit 1 if any term is still present (file counts only)

The terms live OUTSIDE the repo, one per line, in ~/.config/memory-hack/private_terms.txt
(or --terms FILE; blank lines and lines starting with # are ignored). The file is never read
from or written into the repo, and a term is never printed. Matching is case-insensitive.

Run it after tools/export_history.py every time: the exporter copies the sources again, so the
terms come back until this runs. Exit codes: 0 ok; 1 a term is still present (--check) or a file
could not be rewritten; 2 no terms file or no terms (fails closed: nothing was redacted).

Standard library only.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import List, Optional, Pattern

REPO = Path(__file__).resolve().parent.parent
DEFAULT_TERMS = Path.home() / ".config" / "memory-hack" / "private_terms.txt"
REPLACEMENT = b"[REDACTED-PRIVATE]"


def load_terms(path: Path) -> List[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [x.strip() for x in lines if x.strip() and not x.lstrip().startswith("#")]


def compile_terms(terms: List[str]) -> Optional[Pattern[bytes]]:
    if not terms:
        return None
    # longest first, so an address is replaced whole before its local part is looked at
    ordered = sorted(set(terms), key=len, reverse=True)
    return re.compile(b"|".join(re.escape(t.encode("utf-8")) for t in ordered), re.IGNORECASE)


def walk(root: Path):
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            p = Path(dirpath) / name
            if p.is_symlink() or not p.is_file():
                continue
            yield p


def run(root: Path, rx: Pattern[bytes], check_only: bool) -> dict:
    scanned = rewritten = holding = errors = 0
    for p in walk(root):
        scanned += 1
        try:
            data = p.read_bytes()
        except OSError:
            errors += 1
            continue
        if not rx.search(data):
            continue
        holding += 1
        if check_only:
            continue
        try:
            p.write_bytes(rx.sub(REPLACEMENT, data))
            rewritten += 1
        except OSError:
            errors += 1
    return {"scanned": scanned, "holding": holding, "rewritten": rewritten, "errors": errors}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(REPO / "prompt_history"), help="folder to rewrite (default prompt_history/)")
    ap.add_argument("--terms", default=str(DEFAULT_TERMS), help="file with one private term per line")
    ap.add_argument("--check", action="store_true", help="only look: exit 1 if any term is present")
    a = ap.parse_args(argv)

    terms = load_terms(Path(a.terms).expanduser())
    rx = compile_terms(terms)
    if rx is None:
        print("redact_private: no terms (file missing or empty), nothing was redacted; "
              "create the terms file outside the repo first", file=sys.stderr)
        return 2
    root = Path(a.root)
    if not root.is_dir():
        print(f"redact_private: {root} is not a folder", file=sys.stderr)
        return 2
    r = run(root, rx, a.check)
    mode = "check" if a.check else "rewrite"
    print(f"redact_private ({mode}): {len(set(terms))} term(s), scanned {r['scanned']} file(s), "
          f"{r['holding']} held a term, {r['rewritten']} rewritten, {r['errors']} error(s)")
    if a.check:
        return 1 if r["holding"] or r["errors"] else 0
    after = run(root, rx, True)
    return 1 if after["holding"] or r["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
