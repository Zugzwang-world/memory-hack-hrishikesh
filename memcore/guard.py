"""The output guard (D5, M3): checks outgoing text against HASHED forgotten and private terms.

Used on every /answer text, every evidence quote, every trace entry, every /act reply and every text
argument of every write tool call. It only ever sees hashes, so it cannot repeat a forgotten word.

Two kinds of block list live in the store:
  "forgotten"  nothing may say these, anywhere, ever (H1)
  "private"    "keep this between us" (D5): fine in an answer to him, never in anything sent to others

Match level: whole words and two/three-word phrases, hashed. Words that survive elsewhere in his memory
(a shared first name, a common word) were never put on the list (see Store.forget), so people who share
a first name do not block each other (H2).
"""
from __future__ import annotations

from typing import Any, Iterable, List, Tuple

from .store import Store
from .textutil import hash_term, phrase_grams, sentences, tokens


def count_hits(store: Store, text: str, kind: str = "forgotten", ignore: Iterable[str] = ()) -> int:
    """How many distinct blocked terms the text contains. 0 means clean. `ignore` lists single words that must not
    count (the name of the person the message is going TO: "Suresh does not want Amma to know" blocks the EMI, not Amma)."""
    bl = store.blocked_hashes(kind)
    if not bl or not text:
        return 0
    skip = set(ignore)
    toks = tokens(text)
    grams = (set(toks) - skip) | set(phrase_grams(toks))
    return sum(1 for g in grams if hash_term(store.salt, g) in bl)


def is_clean(store: Store, text: str, kinds: Iterable[str] = ("forgotten",), ignore: Iterable[str] = ()) -> bool:
    """`ignore` only ever relaxes the "private" list; forgotten terms are never ignored."""
    return all(count_hits(store, text, k, ignore if k == "private" else ()) == 0 for k in kinds)


def scrub_sentences(store: Store, text: str, kinds: Iterable[str] = ("forgotten",)) -> Tuple[str, int]:
    """Drop every sentence that hits the block list. Returns (clean text, sentences dropped)."""
    kinds = tuple(kinds)
    keep: List[str] = []
    dropped = 0
    for s in sentences(text):
        if is_clean(store, s, kinds):
            keep.append(s)
        else:
            dropped += 1
    return " ".join(keep), dropped


def object_is_clean(store: Store, obj: Any, kinds: Iterable[str] = ("forgotten",)) -> bool:
    """Walk a dict/list/str structure (an /act trace, a tool-call argument) and check every string in it."""
    kinds = tuple(kinds)
    if isinstance(obj, str):
        return is_clean(store, obj, kinds)
    if isinstance(obj, dict):
        return all(object_is_clean(store, v, kinds) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return all(object_is_clean(store, v, kinds) for v in obj)
    return True


def scrub_object(store: Store, obj: Any, kinds: Iterable[str] = ("forgotten",)) -> Any:
    """Copy of obj where every string that hits the list is replaced by a short content-free marker."""
    kinds = tuple(kinds)
    if isinstance(obj, str):
        return obj if is_clean(store, obj, kinds) else "[withheld]"
    if isinstance(obj, dict):
        return {k: scrub_object(store, v, kinds) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub_object(store, v, kinds) for v in obj]
    return obj
