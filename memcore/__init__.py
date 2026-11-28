"""memcore: the memory engine behind memory.py.

Plain-words map (see notes/ENGINE.md for the long version):

  textutil.py    words, sentences, hashing of terms (no model, no storage)
  store.py       the SQLite database: raw spans, typed fact rows, people, blocked-term hashes,
                 tombstones; supersede (D4) and the forget cascade (D5) live here
  guard.py       the output guard: checks any outgoing text against hashed forgotten/private terms
  provenance.py  who typed what (D6): pasted-block detection and instruction-shaped sentences
  extract.py     message -> rows: one model call for free chat text, none for app events (D8)
  answer.py      question -> code lookup -> one model call -> {"answer", "evidence", "trace"} (D3)
  clock.py       the run clock started by /reset (D8)
  system.py      MemorySystem: the one object memory.py hands to server.py
"""
