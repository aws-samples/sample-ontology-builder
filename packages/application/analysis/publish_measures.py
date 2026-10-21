"""What a publish's optional measurements found, kept across its rounds, and the time they
may take in all.

The definition pairs and the scope coverage are measured at publish on the knowledge as
published: for each pair, the plan compiler's query, then its read. Their reads are kept
by RoundReads, but not the work around them: each pair's query is compiled again every
round (3 to 6 seconds on a 233-table project, the plan's checks over every table), so a
resumed round replayed every pair measured before it, and each round had less time for
new reads than the one before (2026-10-20: 1827, 43, 11, 4, 2 reads in five rounds, the
last four spending 4 to 9 minutes replaying pairs before their first new read; the
publish failed unfinished). What each pair and each coverage found is kept here, under
the run, so a round resumes them where the last one stopped.

Neither is needed to publish: a pair not measured keeps what the version before measured
of it, a join not measured is planned as before. So they take MEASURE_S of the publish in
all, over its rounds, and none in its last round (PUBLISH_ROUNDS): past it, what is not
yet measured is skipped, said on its read (definitions.TIME_SPENT,
scope_coverage.TIME_SPENT), and the version is published.
"""

import json
import math
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from application.analysis.analysis_store import AnalysisRun, run_prefix
from application.analysis.deadlines import PUBLISH_ROUNDS
from application.artifacts import ArtifactStore
from core.knowledge.definitions import PairRead
from core.knowledge.model import DefinitionPair
from core.knowledge.scope_coverage import ScopeCoverageRead
from core.outside_errors import error_code

# What the optional measurements may take of a publish, over all its rounds: a round and
# a third of a worker's run, with the required phases of a large source (6 minutes on
# 2026-10-20) inside the five rounds' 75 minutes many times over.
MEASURE_S = 1200.0


def publish_measures_key(run: AnalysisRun) -> str:
    return f"{run_prefix(run)}/publish-measures.json"


class PublishMeasures:
    """One round's view of the optional measurements: those the rounds before it kept
    (none on the first, `resumed` False), the time they spent, and how much is left.
    `round_`: this round's number, 0 the first; the last one measures nothing new."""

    def __init__(
        self,
        artifacts: ArtifactStore,
        key: str,
        *,
        resumed: bool,
        round_: int,
        limit_s: float = MEASURE_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._artifacts = artifacts
        self._key = key
        self._limit_s = 0.0 if round_ >= PUBLISH_ROUNDS - 1 else limit_s
        self._clock = clock
        self._since: float | None = None
        self.spent_s = 0.0
        self.pairs: dict[str, tuple[DefinitionPair, PairRead]] = {}
        self.coverage: dict[str, tuple[float | None, ScopeCoverageRead]] = {}
        kept = self._optional() if resumed else None
        if kept:
            self.spent_s = float(kept.get("spent_s", 0.0))
            self.pairs = {
                k: (DefinitionPair.model_validate(p), PairRead.model_validate(r))
                for k, (p, r) in kept.get("pairs", {}).items()
            }
            self.coverage = {
                k: (share, ScopeCoverageRead.model_validate(r))
                for k, (share, r) in kept.get("coverage", {}).items()
            }

    def _optional(self) -> dict[str, Any] | None:
        try:
            return json.loads(self._artifacts.get_json(self._key))
        except Exception as error:
            if isinstance(error, KeyError) or error_code(error) in {"NoSuchKey", "404", "NotFound"}:
                return None
            raise

    def time_left(self) -> float:
        """What the measurements may still take: none past the limit, or in the last round."""
        running = 0.0 if self._since is None else self._clock() - self._since
        return self._limit_s - self.spent_s - running

    @contextmanager
    def measuring(self) -> Iterator[None]:
        """Time spent within counts against the limit, however the phase ends."""
        self._since = self._clock()
        try:
            yield
        finally:
            self.spent_s += self._clock() - self._since
            self._since = None

    def save(self) -> None:
        self._artifacts.put_json(
            self._key,
            json.dumps(
                {
                    "spent_s": self.spent_s if math.isfinite(self.spent_s) else 0.0,
                    "pairs": {
                        k: [p.model_dump(mode="json"), r.model_dump(mode="json")]
                        for k, (p, r) in self.pairs.items()
                    },
                    "coverage": {
                        k: [share, r.model_dump(mode="json")]
                        for k, (share, r) in self.coverage.items()
                    },
                },
                ensure_ascii=False,
            ),
        )
