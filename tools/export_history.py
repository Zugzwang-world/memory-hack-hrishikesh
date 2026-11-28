#!/usr/bin/env python3
"""Export Claude Code session history into prompt_history/, and guard it.

  python3 tools/export_history.py                  export sessions (and write INDEX.md)
  python3 tools/export_history.py --chat PATH ...  also copy chat exports (md/json/txt)
  python3 tools/export_history.py --check          scan the working tree for secrets
  python3 tools/export_history.py --audit-models   count model ids on assistant turns
  python3 tools/export_history.py --index          rewrite prompt_history/INDEX.md only

Export copies every session file Claude Code saved for this repo (the main checkout's
folder and one folder per worktree under .claude/worktrees, subagent transcripts and
all) from ~/.claude/projects into prompt_history/claude-code/, keeping relative paths.
The only change made to a file is secret scrubbing (matches become [REDACTED]).
It is idempotent and never deletes anything.

--check scans the whole working tree, prompt_history/ and .claude/ included (not .git),
and prints "FLAG path:line" for each line that matches. It never prints the match.
It never opens .env or .env.* files.

--audit-models exits non-zero if any assistant turn names a model other than the ones in
ALLOWED_MODELS. Every offending id is printed with its file and a count; none is hidden.

Standard library only. Written to run on Python 3.9 and 3.12.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

REDACTED = "[REDACTED]"
REDACTED_B = REDACTED.encode("ascii")

# The only model id allowed on an assistant turn. A constant on purpose.
ALLOWED_MODELS = frozenset({"claude-sonnet-5-5"})

CHECK_MAX_BYTES = 5 * 1024 * 1024  # --check skips bigger files, except under prompt_history/
BINARY_SNIFF_BYTES = 8192
MIN_SECRET_LEN = 16  # shortest value the generic KEY/SECRET/TOKEN and Bearer rules redact
SKIP_DIRS = frozenset({".git", ".venv", "venv", "node_modules", "__pycache__"})
CHAT_SUFFIXES = (".md", ".json", ".txt")
WORKTREE_MARK = "--claude-worktrees-"
INDEX_NAME = "INDEX.md"
INDEX_SKIP = frozenset({INDEX_NAME, "README.md", ".gitkeep"})

# --------------------------------------------------------------------------------------
# Secret patterns. Built from parts so that this file never holds a literal the
# organisers' HARDCODED regex (scripts/check_submission.py) would match; a test proves it.
# Each prefix rule also matches everything HARDCODED's key alternatives match.
# --------------------------------------------------------------------------------------
_TAIL = r"[A-Za-z0-9_\-]"
PREFIX_RULES = (
    ("openrouter-key", "sk-" + "or-(?:v1-)?" + _TAIL + "{10,}"),
    ("anthropic-key", "sk-" + "ant-" + _TAIL + "{10,}"),
    ("openai-project-key", "sk-" + "(?:proj|svcacct|admin)-" + _TAIL + "{10,}"),
    ("openai-classic-key",
     r"(?<![A-Za-z0-9])sk-(?=[A-Za-z0-9_\-]*[0-9])(?=[A-Za-z0-9_\-]*[A-Za-z])" + _TAIL + "{20,}"),
    ("github-token", r"(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{30,}"),
    ("github-fine-grained", r"github_pat_[A-Za-z0-9_]{20,}"),
    ("aws-access-key", r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}(?![A-Za-z0-9])"),
    ("google-api-key", r"AIza[0-9A-Za-z_\-]{35}"),
    ("slack-token", r"xox[abprs]-[A-Za-z0-9\-]{10,}"),
)
_PREFIX_RX = tuple((name, re.compile(pat.encode("ascii"))) for name, pat in PREFIX_RULES)

# "Bearer <token>": the token must be long and secret-shaped (see looks_like_secret).
BEARER_RX = re.compile(rb"\bBearer[ \t]+(?P<v>[A-Za-z0-9._~+/=\-]{%d,})" % MIN_SECRET_LEN, re.IGNORECASE)

# NAME = value, where NAME contains KEY, SECRET or TOKEN. Anchored on the keyword (not on the
# start of the name) so a long run of letters cannot make the search quadratic. Handles
# NAME=v, NAME: v, "NAME": "v" and the same inside a JSON string (backslash-escaped quotes).
ASSIGN_RX = re.compile(
    rb"(?:KEY|SECRET|TOKEN)[A-Za-z0-9_]{0,64}(?:\\?[\"'])?[ \t]*[:=][ \t]*(?:\\?[\"'])?"
    rb"(?P<v>[A-Za-z0-9_\-.+/=~]+)", re.IGNORECASE)

# Cheap pre-filter: a line without any of these cannot match any rule.
_PREFILTER = re.compile(rb"sk-|gh[pousr]_|github_pat_|AKIA|AIza|xox[abprs]-|key|secret|token|bearer",
                        re.IGNORECASE)

_KEBAB = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
PLACEHOLDER_VALUES = frozenset({"local", "[redacted]"})


def _case_flips(value: str) -> int:
    return sum(1 for a, b in zip(value, value[1:]) if a.islower() and b.isupper())


def looks_like_secret(value: str) -> bool:
    """Shape test for the generic rules: long, no spaces (the callers' character class
    already excludes them), letters and digits mixed. Placeholders, paths, readable
    kebab-case phrases and variable names (code that reads a variable) do not qualify."""
    if len(value) < MIN_SECRET_LEN or value.lower() in PLACEHOLDER_VALUES:
        return False
    if value.startswith(("paste-", "/", ".", "~")):
        return False
    if not (any(c.isalpha() for c in value) and any(c.isdigit() for c in value)):
        return False
    if _KEBAB.fullmatch(value):
        return False
    if ("." in value or "_" in value) and _IDENT.fullmatch(value) and _case_flips(value) <= 3:
        return False  # os.environ.get, process.env.S3_KEY, MY_API_KEY_2, snake_case_name_2
    return True


def scrub_counted(data: bytes) -> "tuple[bytes, Counter]":
    """Replace secrets with [REDACTED]. Returns (new bytes, replacements per rule name).
    The replaced text never contains a quote or backslash, so JSON stays valid."""
    counts = Counter()
    for name, rx in _PREFIX_RX:
        data, n = rx.subn(REDACTED_B, data)
        if n:
            counts[name] += n

    def make(rule):
        def repl(m):
            value = m.group("v").decode("ascii")
            if not looks_like_secret(value):
                return m.group(0)
            counts[rule] += 1
            return m.group(0)[: m.start("v") - m.start()] + REDACTED_B
        return repl

    data = BEARER_RX.sub(make("bearer-token"), data)
    data = ASSIGN_RX.sub(make("key-secret-token-assignment"), data)
    return data, counts


def scrub(data: bytes) -> "tuple[bytes, int]":
    data, counts = scrub_counted(data)
    return data, sum(counts.values())


def line_has_secret(line: bytes) -> bool:
    if not _PREFILTER.search(line):
        return False
    return scrub(line)[1] > 0


# --------------------------------------------------------------------------------------
# File access. Every read of file contents goes through _read_bytes / _open_binary so a
# test can prove that .env files are never opened.
# --------------------------------------------------------------------------------------
_OPEN_HOOK = None  # tests set this to a callable(path) to record every content read


def _note_open(path) -> None:
    if _OPEN_HOOK is not None:
        _OPEN_HOOK(str(path))


def _read_bytes(path: Path) -> bytes:
    _note_open(path)
    with open(path, "rb") as f:
        return f.read()


def _open_binary(path: Path):
    _note_open(path)
    return open(path, "rb")


def is_env_name(name: str) -> bool:
    return name == ".env" or name.startswith(".env.")


def iter_files(root: Path):
    """Sorted recursive file listing; symlinked directories are not entered."""
    for dirpath, dirnames, filenames in os.walk(str(root), followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            yield Path(dirpath) / name


# --------------------------------------------------------------------------------------
# Where Claude Code keeps sessions
# --------------------------------------------------------------------------------------
def encode_project_path(path: str) -> str:
    """Claude Code names a project folder after its path: every character that is not a
    letter or digit becomes '-', so '/a/b-c/.d' becomes '-a-b-c--d'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def default_projects_dir() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    return Path(base) / "projects"


def main_checkout(repo: Path) -> Path:
    """The main checkout for a path that may be inside .claude/worktrees/<name>."""
    repo = Path(repo)
    resolved = repo.resolve()
    parts = resolved.parts
    for i in range(len(parts) - 1):
        if parts[i] == ".claude" and parts[i + 1] == "worktrees" and i > 0:
            return Path(*parts[:i])
    try:
        out = subprocess.run(["git", "-C", str(resolved), "rev-parse", "--git-common-dir"],
                             capture_output=True, text=True, timeout=15)
        if out.returncode == 0 and out.stdout.strip():
            common = Path(out.stdout.strip())
            common = (common if common.is_absolute() else resolved / common).resolve()
            if common.name == ".git":
                return common.parent
    except (OSError, subprocess.SubprocessError):
        pass
    return resolved


def _project_names(main: Path) -> "list[str]":
    names = []
    for p in (Path(main), Path(main).resolve()):
        enc = encode_project_path(str(p))
        if enc not in names:
            names.append(enc)
    return names


def find_project_dirs(projects_dir: Path, main: Path, extra: "list[str]" = ()) -> "list[Path]":
    """Folders under projects_dir that belong to this repo: the main checkout's folder
    and every worktree folder (<main>--claude-worktrees-<name>). Extra names are exact."""
    names = _project_names(main)
    found = []
    if not Path(projects_dir).is_dir():
        return found
    for child in sorted(Path(projects_dir).iterdir()):
        if not child.is_dir():
            continue
        n = child.name
        if n in names or any(n.startswith(base + WORKTREE_MARK) for base in names) or n in set(extra):
            found.append(child)
    return found


def similar_unmatched(projects_dir: Path, main: Path, matched: "list[Path]") -> "list[str]":
    """Folder names that look related (share two consecutive words with the checkout's
    name) but were not exported. A hint only; nothing is copied."""
    words = [w for w in re.split(r"[^a-z0-9]+", Path(main).name.lower()) if w]
    pairs = ["-".join(words[i:i + 2]) for i in range(len(words) - 1)]
    taken = {p.name for p in matched}
    out = []
    if not Path(projects_dir).is_dir():
        return out
    for child in sorted(Path(projects_dir).iterdir()):
        if child.is_dir() and child.name not in taken and any(p in child.name.lower() for p in pairs):
            out.append(child.name)
    return out


# --------------------------------------------------------------------------------------
# Export
# --------------------------------------------------------------------------------------
class Counts:
    def __init__(self):
        self.new = 0
        self.updated = 0
        self.unchanged = 0
        self.redactions = 0
        self.by_rule = Counter()
        self.skipped_env = 0
        self.skipped_other = 0

    def line(self, label: str) -> str:
        rules = ", ".join("%s=%d" % kv for kv in sorted(self.by_rule.items())) or "none"
        return ("%s: %d new, %d updated, %d unchanged, %d redaction(s) [%s]; skipped %d .env-named, %d other"
                % (label, self.new, self.updated, self.unchanged, self.redactions, rules,
                   self.skipped_env, self.skipped_other))


def _write_if_changed(src: Path, dst: Path, dry_run: bool, counts: Counts, label: str) -> None:
    data, by_rule = scrub_counted(_read_bytes(src))
    n = sum(by_rule.values())
    counts.redactions += n
    counts.by_rule.update(by_rule)
    if dst.exists():
        if _read_bytes(dst) == data:
            counts.unchanged += 1
            return
        status = "updated"
        counts.updated += 1
    else:
        status = "new"
        counts.new += 1
    note = (" (redacted: %s)" % ", ".join("%s=%d" % kv for kv in sorted(by_rule.items()))) if n else ""
    print("  %s %s%s" % (status, label, note))
    if dry_run:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".export-", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, str(dst))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    try:
        st = src.stat()
        os.utime(str(dst), (st.st_atime, st.st_mtime))
    except OSError:
        pass


def export_sessions(projects_dir: Path, main: Path, dest: Path, extra=(), dry_run: bool = False) -> Counts:
    counts = Counts()
    dirs = find_project_dirs(projects_dir, main, list(extra))
    print("export: %d project folder(s) matched under %s" % (len(dirs), projects_dir))
    for d in dirs:
        print("  folder %s" % d.name)
    for d in dirs:
        for f in iter_files(d):
            if is_env_name(f.name):
                counts.skipped_env += 1
                continue
            if f.is_symlink() or not f.is_file():
                counts.skipped_other += 1
                continue
            rel = f.relative_to(projects_dir)
            _write_if_changed(f, dest / "claude-code" / rel, dry_run, counts, "claude-code/" + rel.as_posix())
    hint = similar_unmatched(projects_dir, main, dirs)
    if hint:
        print("export: similar folders NOT exported (use --extra-project NAME to include): " + ", ".join(hint))
    print(counts.line("export"))
    return counts


def export_chats(chat_paths, dest: Path, dry_run: bool = False) -> Counts:
    """Copy chat exports (md, json, txt) into <dest>/chats/. A file goes to chats/<name>;
    a folder goes to chats/<folder name>/<relative path>. Two different sources that would
    land on one name get a short hash suffix so nothing is overwritten."""
    counts = Counts()
    planned = {}  # destination -> source
    work = []
    for raw in chat_paths:
        p = Path(raw)
        if p.is_dir():
            for f in iter_files(p):
                work.append((f, Path(p.name) / f.relative_to(p)))
        elif p.exists():
            work.append((p, Path(p.name)))
        else:
            print("chat: not found, skipped: %s" % p)
            counts.skipped_other += 1
    for f, rel in work:
        if is_env_name(f.name):
            counts.skipped_env += 1
            continue
        if f.is_symlink() or not f.is_file() or f.suffix.lower() not in CHAT_SUFFIXES:
            counts.skipped_other += 1
            continue
        target = rel
        if target in planned and planned[target] != f:
            tag = hashlib.sha256(str(f.resolve()).encode("utf-8")).hexdigest()[:8]
            target = rel.with_name("%s.%s%s" % (rel.stem, tag, rel.suffix))
        planned[target] = f
        _write_if_changed(f, dest / "chats" / target, dry_run, counts, "chats/" + target.as_posix())
    print(counts.line("chat"))
    return counts


# --------------------------------------------------------------------------------------
# Transcript parsing (INDEX.md and the model audit)
# --------------------------------------------------------------------------------------
_ISO = re.compile(r"^\d{4}-\d\d-\d\dT")


def safe_text(value, limit: int = 80) -> str:
    """Printable, bounded form of a string taken from a transcript. Scrubbed too."""
    text = value if isinstance(value, str) else repr(value)
    text = scrub(text.encode("utf-8", "replace"))[0].decode("utf-8", "replace")
    text = "".join(c if c.isprintable() else "?" for c in text)
    return text[:limit] + ("..." if len(text) > limit else "")


def read_transcript(path: Path) -> dict:
    """Summarise one JSONL transcript: time range, user+assistant entry count, and for each
    model id on an assistant entry the number of entries and distinct replies (message ids)."""
    info = {"first": None, "last": None, "messages": 0, "bad_lines": 0,
            "entries": Counter(), "replies": {}}
    with _open_binary(path) as f:
        for raw in f:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                info["bad_lines"] += 1
                continue
            if not isinstance(obj, dict):
                info["bad_lines"] += 1
                continue
            ts = obj.get("timestamp")
            if isinstance(ts, str) and _ISO.match(ts):
                if info["first"] is None or ts < info["first"]:
                    info["first"] = ts
                if info["last"] is None or ts > info["last"]:
                    info["last"] = ts
            kind = obj.get("type")
            if kind in ("user", "assistant"):
                info["messages"] += 1
            if kind == "assistant":
                msg = obj.get("message")
                msg = msg if isinstance(msg, dict) else {}
                model = msg.get("model")
                model = model if isinstance(model, str) else "(none)"
                info["entries"][model] += 1
                mid = msg.get("id")
                info["replies"].setdefault(model, set()).add(
                    mid if isinstance(mid, str) else "entry-%d" % info["entries"][model])
    return info


# --------------------------------------------------------------------------------------
# INDEX.md
# --------------------------------------------------------------------------------------
def source_label(rel: Path, main_enc: "str | None") -> str:
    parts = rel.parts
    if parts and parts[0] == "chats":
        return "chat export"
    if len(parts) >= 2 and parts[0] == "claude-code":
        proj = parts[1]
        if main_enc and proj == main_enc:
            base = "main checkout"
        elif WORKTREE_MARK in proj:
            base = "worktree " + proj.split(WORKTREE_MARK, 1)[1]
        else:
            base = "project " + proj
        rest = parts[2:]
        if "subagents" in rest:
            i = rest.index("subagents")
            agent = rest[-1].split(".", 1)[0]
            return "%s, subagent %s of session %s" % (base, agent, rest[0][:8] if i > 0 else "?")
        if rest and rest[0] == "memory":
            return base + ", agent memory notes"
        if len(rest) == 1 and rest[0].endswith(".jsonl"):
            return "%s, session %s" % (base, Path(rest[0]).stem[:8])
        return base + ", session metadata"
    return "other"


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def build_index(ph: Path, main_enc: "str | None" = None) -> str:
    rows = []
    totals = Counter()
    others = Counter()
    for f in iter_files(ph):
        rel = f.relative_to(ph)
        if (rel.name in INDEX_SKIP and len(rel.parts) == 1) or f.is_symlink():
            continue
        src = source_label(rel, main_enc)
        if f.suffix == ".jsonl":
            info = read_transcript(f)
            models = ", ".join("%s x%d" % (safe_text(m), n) for m, n in sorted(info["entries"].items())) or "-"
            for m, n in info["entries"].items():
                totals[m] += n
            first, last = info["first"] or "-", info["last"] or "-"
            msgs = str(info["messages"])
        elif rel.parts[0] == "chats":
            first, last, msgs, models = _file_day(f), "-", "-", "-"
        else:
            others["memory notes" if "memory" in rel.parts else "session titles and subagent metadata"] += 1
            continue
        rows.append("| %s | %s | %s | %s | %s | %s |" % (
            _cell(rel.as_posix()), _cell(src), first, last, msgs, _cell(models)))
    lines = [
        "# prompt_history index",
        "",
        "Written by `tools/export_history.py`; rewritten on every export. Messages = user + assistant "
        "entries in a JSONL transcript. Models = ids on assistant entries (one entry per content "
        "block, so a reply can span several). Times are UTC, from the entries themselves; chat "
        "exports show the file date.",
        "",
        "| File | Source | First | Last | Messages | Models seen |",
        "|---|---|---|---|---|---|",
    ]
    lines.extend(rows)
    lines.append("")
    if totals:
        lines.append("Model ids across all transcripts: " + ", ".join(
            "%s x%d" % (safe_text(m), n) for m, n in sorted(totals.items())))
        lines.append("")
    if others:
        lines.append("Also copied (not listed above): " + ", ".join(
            "%d %s file(s)" % (n, k) for k, n in sorted(others.items())) + ".")
        lines.append("")
    return "\n".join(lines)


def _file_day(f: Path) -> str:
    import datetime
    try:
        stamp = datetime.datetime.fromtimestamp(f.stat().st_mtime, datetime.timezone.utc)
        return stamp.strftime("%Y-%m-%d") + " (file date)"
    except (OSError, OverflowError, ValueError):
        return "-"


def write_index(ph: Path, main_enc: "str | None", dry_run: bool = False) -> bool:
    text = build_index(ph, main_enc).encode("utf-8")
    target = ph / INDEX_NAME
    if target.exists() and _read_bytes(target) == text:
        print("index: %s unchanged" % target.name)
        return False
    print("index: writing %s" % target.name)
    if not dry_run:
        ph.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text)
    return True


# --------------------------------------------------------------------------------------
# --audit-models
# --------------------------------------------------------------------------------------
def audit_models(transcripts: "list[tuple[str, Path]]") -> int:
    """transcripts: (label, path) pairs. Prints counts per file and every id outside
    ALLOWED_MODELS. Returns 1 on any violation or unreadable line, 2 if there was nothing to audit."""
    print("audit-models: allowed = %s" % ", ".join(sorted(ALLOWED_MODELS)))
    if not transcripts:
        print("audit-models: no transcripts found; nothing was audited")
        return 2
    violations = 0
    entries_total = 0
    bad_total = 0
    for label, path in transcripts:
        info = read_transcript(path)
        parts = []
        for model, n in sorted(info["entries"].items()):
            parts.append("%s entries=%d replies=%d" % (safe_text(model), n, len(info["replies"][model])))
            entries_total += n
        print("%s: %s" % (label, "; ".join(parts) if parts else "no assistant entries"))
        for model, n in sorted(info["entries"].items()):
            if model not in ALLOWED_MODELS:
                violations += 1
                print("NOT ALLOWED id=%s file=%s entries=%d replies=%d"
                      % (safe_text(model), label, n, len(info["replies"][model])))
        if info["bad_lines"]:
            bad_total += info["bad_lines"]
            print("UNREADABLE LINES file=%s count=%d" % (label, info["bad_lines"]))
    print("audit-models: %d file(s), %d assistant entries, %d not-allowed id(s), %d unreadable line(s)"
          % (len(transcripts), entries_total, violations, bad_total))
    return 1 if (violations or bad_total) else 0


def collect_transcripts(scope: str, projects_dir: Path, main: Path, dest: Path, extra=()):
    found = []
    if scope in ("source", "both"):
        for d in find_project_dirs(projects_dir, main, list(extra)):
            for f in iter_files(d):
                if f.suffix == ".jsonl" and not f.is_symlink():
                    found.append(("source:" + f.relative_to(projects_dir).as_posix(), f))
    if scope in ("export", "both"):
        base = dest / "claude-code"
        if base.is_dir():
            for f in iter_files(base):
                if f.suffix == ".jsonl" and not f.is_symlink():
                    found.append(("export:" + f.relative_to(base).as_posix(), f))
    return found


# --------------------------------------------------------------------------------------
# --check
# --------------------------------------------------------------------------------------
def check_tree(root: Path, max_bytes: int = CHECK_MAX_BYTES) -> dict:
    root = Path(root)
    res = {"scanned": 0, "flags": [], "skipped_env": 0, "skipped_binary": 0, "skipped_big": 0,
           "skipped_other": 0, "skipped_dirs": 0, "big_scanned": 0}
    for dirpath, dirnames, filenames in os.walk(str(root), followlinks=False):
        keep = []
        for d in sorted(dirnames):
            if d in SKIP_DIRS:
                res["skipped_dirs"] += 1
            else:
                keep.append(d)
        dirnames[:] = keep
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = path.relative_to(root)
            if name == ".git":  # a worktree's .git is a file
                res["skipped_dirs"] += 1
                continue
            if is_env_name(name):
                res["skipped_env"] += 1
                continue
            try:
                if path.is_symlink() or not path.is_file():
                    res["skipped_other"] += 1
                    continue
                size = path.stat().st_size
            except OSError:
                res["skipped_other"] += 1
                continue
            guarded = "prompt_history" in rel.parts or root.name == "prompt_history"
            if size > max_bytes:
                if not guarded:
                    res["skipped_big"] += 1
                    continue
                res["big_scanned"] += 1
            try:
                with _open_binary(path) as f:
                    if b"\x00" in f.read(BINARY_SNIFF_BYTES):
                        res["skipped_binary"] += 1
                        continue
                    f.seek(0)
                    res["scanned"] += 1
                    for lineno, line in enumerate(f, 1):
                        if line_has_secret(line):
                            res["flags"].append((rel.as_posix(), lineno))
            except OSError:
                res["skipped_other"] += 1
    return res


def run_check(root: Path, max_bytes: int) -> int:
    res = check_tree(root, max_bytes)
    for rel, lineno in res["flags"]:
        print("FLAG %s:%d" % (rel, lineno))
    files = len({rel for rel, _ in res["flags"]})
    print("check: scanned %d file(s) under %s; %d line(s) flagged in %d file(s)"
          % (res["scanned"], root, len(res["flags"]), files))
    print("check: skipped %d .env-named file(s), %d binary, %d over %d bytes, %d other, %d skipped dir/.git entries"
          % (res["skipped_env"], res["skipped_binary"], res["skipped_big"], max_bytes,
             res["skipped_other"], res["skipped_dirs"]))
    if res["big_scanned"]:
        print("check: %d file(s) over the size limit under prompt_history/ were scanned anyway" % res["big_scanned"])
    return 1 if res["flags"] else 0


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Export Claude Code history into prompt_history/ and guard it.")
    p.add_argument("--export", action="store_true", help="export sessions (the default action)")
    p.add_argument("--chat", action="append", default=[], metavar="PATH",
                   help="also copy a chat export file or folder (md, json, txt) into prompt_history/chats/ (repeatable)")
    p.add_argument("--check", action="store_true", help="scan the working tree for secrets (file:line only)")
    p.add_argument("--audit-models", action="store_true", help="count model ids on assistant turns")
    p.add_argument("--audit-scope", choices=("source", "export", "both"), default="source",
                   help="transcripts to audit: the live ones in ~/.claude/projects, the exported copies, or both")
    p.add_argument("--index", action="store_true", help="only rewrite prompt_history/INDEX.md")
    p.add_argument("--dry-run", action="store_true", help="export: show what would change, write nothing")
    p.add_argument("--repo", metavar="DIR", help="checkout whose sessions to export (default: this checkout)")
    p.add_argument("--projects-dir", metavar="DIR", help="Claude Code projects folder (default ~/.claude/projects)")
    p.add_argument("--dest", metavar="DIR", help="prompt_history folder (default: <this checkout>/prompt_history)")
    p.add_argument("--extra-project", action="append", default=[], metavar="FOLDER",
                   help="also export this exact folder name under the projects folder (repeatable)")
    p.add_argument("--root", metavar="DIR", help="tree to scan with --check (default: this checkout)")
    p.add_argument("--max-bytes", type=int, default=CHECK_MAX_BYTES,
                   help="--check skips files bigger than this (default 5 MiB), except under prompt_history/")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    here = Path(__file__).resolve().parents[1]
    repo = Path(args.repo) if args.repo else here
    main_dir = main_checkout(repo)
    projects_dir = Path(args.projects_dir) if args.projects_dir else default_projects_dir()
    dest = Path(args.dest) if args.dest else here / "prompt_history"
    main_enc = encode_project_path(str(main_dir))

    only_other = args.check or args.audit_models or args.index
    do_export = args.export or bool(args.chat) or not only_other
    rc = 0

    if do_export:
        if projects_dir.is_dir():
            export_sessions(projects_dir, main_dir, dest, args.extra_project, args.dry_run)
        elif args.chat:
            print("export: projects folder not found (%s); copying chats only" % projects_dir)
        else:
            print("export: projects folder not found: %s" % projects_dir)
            return 2
        if args.chat:
            export_chats(args.chat, dest, args.dry_run)
        write_index(dest, main_enc, args.dry_run)
    elif args.index:
        write_index(dest, main_enc, args.dry_run)

    if args.audit_models:
        rc = max(rc, audit_models(collect_transcripts(args.audit_scope, projects_dir, main_dir, dest,
                                                      args.extra_project)))
    if args.check:
        root = Path(args.root) if args.root else here
        rc = max(rc, run_check(root, args.max_bytes))
    return rc


if __name__ == "__main__":
    sys.exit(main())
