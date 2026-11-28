"""The run clock (D8, M6): started by /reset. When the run is behind, optional model calls are dropped first;
the raw message is always stored.

Limits (SPEC.md): all messages together 20 min, whole run 30 min. We stay well inside both.
"""
from __future__ import annotations

import time

INGEST_SOFT_S = 12 * 60      # after this much time spent inside /message calls, skip low-importance extraction
INGEST_HARD_S = 17 * 60      # after this, no optional model calls while ingesting at all (forgets still run)
WALL_SOFT_S = 24 * 60        # after this much wall time since /reset, no second answer call


class RunClock:
    def __init__(self) -> None:
        self.start = time.monotonic()
        self.ingest_s = 0.0
        self.skipped_extractions = 0
        self.skipped_second_calls = 0

    def elapsed(self) -> float:
        return time.monotonic() - self.start

    def add_ingest(self, seconds: float) -> None:
        self.ingest_s += seconds

    def skip_low_importance(self) -> bool:
        return self.ingest_s > INGEST_SOFT_S or self.elapsed() > WALL_SOFT_S

    def skip_all_optional(self) -> bool:
        return self.ingest_s > INGEST_HARD_S

    def skip_second_answer_call(self) -> bool:
        return self.elapsed() > WALL_SOFT_S

    def snapshot(self) -> dict:
        return {"elapsed_s": round(self.elapsed(), 1), "ingest_s": round(self.ingest_s, 1),
                "skipped_extractions": self.skipped_extractions, "skipped_second_calls": self.skipped_second_calls}
