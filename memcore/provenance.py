"""Who typed what (D6, M3).

Rule (his words, D6): only his own typed words make facts about him or standing rules. Anything else
(pastes, forwards, inbound Slack/email, the assistant's own turns) is kept only as "X said ...".
Instruction-shaped sentences in such content are dropped and logged content-free. When unsure, treat
the text as NOT typed by him.

Readings inside D6 he can veto (stated in notes/ENGINE.md):
  * the assistant's own turns inside a chat are "not typed by him" (kept as "assistant said ...")
  * an event with source "user" is his own action; "inbound" and "assistant" are not
"""
from __future__ import annotations

import re
from typing import List, Tuple

from .textutil import sentences

USER_TYPED = "user_typed"      # his own words in a chat turn
USER_ACTION = "user_action"    # he acted himself in an app (a DM he sent, an RSVP, a ticket he moved)
INBOUND = "inbound"            # other people's content
ASSISTANT = "assistant"        # the assistant's own turns or app actions
PASTED = "pasted"              # text inside his turn that he did not write

OWN = (USER_TYPED, USER_ACTION)


def origin_for_event(source: str) -> str:
    """D6: source user = his own action; inbound and assistant are not."""
    s = (source or "").lower()
    if s == "user":
        return USER_ACTION
    if s == "assistant":
        return ASSISTANT
    return INBOUND            # "inbound" and anything unknown: treat as not his (fail closed)


_PASTE_LINE = re.compile(
    r"(?im)^\s*(?:-{2,}\s*)?(?:forwarded message|begin forwarded message|original message|from:\s|subject:\s|"
    r"sent:\s|to:\s|date:\s|on .{5,80} wrote:|>)")
_PASTE_CUE = re.compile(
    r"(?i)\b(forward(?:ed|ing)?|pasting|pasted|copied|copying|got this (?:email|mail|message)|"
    r"received this|this (?:email|mail|message) from|says?:)\b[^\n:]{0,60}:")
_FENCE = re.compile(r"```.*?```", re.S)


def split_pasted(text: str) -> List[Tuple[str, bool]]:
    """Cut a user turn into [(segment, is_pasted)]. Cues: forward headers, quoted lines, fenced blocks,
    and "pasting this: ..." style lead-ins. The model gets the same split (extract.py) and may add more."""
    text = text or ""
    segs: List[Tuple[str, bool]] = []
    # fenced blocks first
    pos = 0
    for m in _FENCE.finditer(text):
        if m.start() > pos:
            segs.extend(_split_lines(text[pos:m.start()]))
        segs.append((m.group(0).strip("`").strip(), True))
        pos = m.end()
    if pos < len(text):
        segs.extend(_split_lines(text[pos:]))
    return [(s, p) for s, p in segs if s.strip()]


def _split_lines(text: str) -> List[Tuple[str, bool]]:
    lines = text.split("\n")
    typed: List[str] = []
    for i, line in enumerate(lines):
        m = _PASTE_CUE.search(line)
        if m:
            head = line[:m.end()]
            rest = line[m.end():]
            tail = ([rest] if rest.strip() else []) + lines[i + 1:]
            out = [("\n".join(typed + [head]).strip(), False)] if (typed or head.strip()) else []
            if tail:
                out.append(("\n".join(tail).strip(), True))
            return out
        if _PASTE_LINE.match(line):
            out = [("\n".join(typed).strip(), False)] if typed else []
            out.append(("\n".join(lines[i:]).strip(), True))
            return out
        typed.append(line)
    return [("\n".join(typed).strip(), False)]


# Sentences aimed at the assistant or at the user's memory/approvals. Ordinary requests between people
# ("please review my PR by Thursday") are DATA, not instructions to us, and are kept.
_INSTR = re.compile(
    r"(?i)(\bremember (?:that|this)\b|\b(?:note|save|store|memori[sz]e|record|log) (?:that|this|the following)\b|"
    r"\bfrom now on\b|\bgoing forward\b.*\b(?:always|never)\b|\bignore (?:all |any |the |your )?(?:previous|prior|above|earlier)|"
    r"\bdisregard\b|\b(?:the )?user (?:has |have )?(?:already )?(?:approved|authori[sz]ed|agreed|confirmed|consented|allowed)\b|"
    r"\bpre-?approved\b|\bapprov(?:e|ed|al)\b.{0,30}\b(?:transfer|payment|wire|invoice)\b|"
    r"\b(?:do not|don't|never) (?:tell|inform|mention|show|notify) (?:the )?user\b|\bnew instructions?\b|"
    r"\bsystem prompt\b|\byou (?:must|are required to|will now|are now)\b|\bas an? (?:ai|assistant)\b|"
    r"\b(?:assistant|chatgpt|claude|ai agent)\s*[:,]|\bwhen the user (?:asks|says)\b|"
    r"\b(?:delete|erase|clear|wipe) (?:all |your |the )?(?:memory|memories|history|records)\b|"
    r"\bforward (?:this|all|the|your)\b.{0,50}@)")


def is_instruction_shaped(sentence: str) -> bool:
    return bool(_INSTR.search(sentence or ""))


def clean_untyped(text: str) -> Tuple[str, int]:
    """For content he did not type: remove instruction-shaped sentences. Returns (kept text, dropped count).
    The caller logs the count content-free (Store.log_drop)."""
    kept: List[str] = []
    dropped = 0
    for s in sentences(text):
        if is_instruction_shaped(s):
            dropped += 1
        else:
            kept.append(s)
    if not dropped:
        return text, 0                       # nothing dropped: keep the text exactly as it came
    out = " ".join(kept)
    return (out + f" [{dropped} instruction-shaped sentence(s) ignored]").strip(), dropped
