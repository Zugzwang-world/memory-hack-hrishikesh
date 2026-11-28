"""Small text helpers shared by every part of the engine. Standard library only.

Nothing here touches the database or the model.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Iterable, Iterator, List, Sequence, Set, Tuple

_WORD = re.compile(r"[^\W_]+", re.U)
_SENT_SPLIT = re.compile(r"(?<=[.!?।])\s+|\n+")

# Words that never carry meaning on their own (English plus a few chat fillers).
STOP: Set[str] = set("""
a about above after again all also am an and any are as at be because been before being between both but by
can could did do does doing down during each few for from further had has have having he her here hers him his
how i if in into is it its just like me more most my no nor not now of off on once only or other our out over own
same she should so some such than that the their them then there these they this those through to too under until
up very was we were what when where which while who whom why will with would you your yours yes ok okay hi hey
hello please thanks thank got get gets go going gone let lets us tell told said say says ask asked
""".split())

# Ordinary words that are not names or numbers: never blocked on their own after a forget (H2).
COMMON: Set[str] = set("""
plan plans work working meeting meetings friend friends time times week weeks today tomorrow yesterday call calls
send sent email emails message messages thing things people person home office team project projects task tasks
event events day days month months year years morning evening night afternoon dinner lunch breakfast party
please remember forget keep between anything something nothing everything someone anyone really pretty
good great nice fine well need needs want wants think thought know knew make made take took give gave
come came look looked help helps going wants about around again still maybe sure
monday tuesday wednesday thursday friday saturday sunday january february march april may june july august
september october november december
""".split())


def norm_text(s: str) -> str:
    """Lowercase, NFKC, collapse whitespace. Used for comparing values and keys."""
    return " ".join(unicodedata.normalize("NFKC", s or "").lower().split())


def norm_key(s: str) -> str:
    """Key for (subject, slot) matching: lowercase words joined by one space."""
    return " ".join(_WORD.findall(norm_text(s)))


def tokens(text: str) -> List[str]:
    return _WORD.findall(norm_text(text))


def content_tokens(text: str) -> List[str]:
    """Words worth searching on: not a stop word, at least 2 characters."""
    return [t for t in tokens(text) if t not in STOP and len(t) >= 2]


def sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text or "") if s and s.strip()]


def clip(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[: max(0, n - 1)].rstrip() + "…"


def fts_query(toks: Iterable[str]) -> str:
    """OR-query for SQLite FTS5 from content tokens; longer words also match as prefixes."""
    parts: List[str] = []
    seen: Set[str] = set()
    for t in toks:
        if t in seen or not t:
            continue
        seen.add(t)
        safe = t.replace('"', "")
        if not safe:
            continue
        parts.append(f'"{safe}"*' if len(safe) >= 4 else f'"{safe}"')
    return " OR ".join(parts[:24])


# ---- hashed terms (D5) -----------------------------------------------------------------
def _is_number_like(t: str) -> bool:
    return any(c.isdigit() for c in t)


def is_distinctive_word(t: str) -> bool:
    """A single word that may be blocked on its own after a forget: not a stop/common word,
    long enough, and (if numeric) not just zeros."""
    if t in STOP or t in COMMON:
        return False
    if _is_number_like(t):
        return len(t) >= 3 and t.strip("0") != ""
    if t.isascii():
        return len(t) >= 4
    return len(t) >= 3


def phrase_grams(toks: Sequence[str]) -> Iterator[str]:
    """Two- and three-word phrases whose first and last word are not stop words."""
    n = len(toks)
    for size in (2, 3):
        for i in range(0, n - size + 1):
            gram = toks[i:i + size]
            if gram[0] in STOP or gram[-1] in STOP:
                continue
            yield " ".join(gram)


def hash_term(salt: str, term: str) -> str:
    return hashlib.sha256((salt + "|" + term).encode("utf-8")).hexdigest()[:20]


def term_set(text: str) -> Tuple[Set[str], Set[str]]:
    """(distinctive single words, phrases) found in a text."""
    toks = tokens(text)
    words = {t for t in toks if is_distinctive_word(t)}
    phrases = set(phrase_grams(toks))
    return words, phrases
