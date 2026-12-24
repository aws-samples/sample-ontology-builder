"""What a publish's optional measurements found, kept across its rounds, and the time they
may take in all.

The scope coverage, the relationships that reach one row and the definition pairs are
measured at publish on the knowledge as published: for each pair of definitions, the plan
compiler's query, then its read. Their reads are kept
by RoundReads, but not the work around them: each pair's query is compiled again every
round (3 to 6 seconds on a 233-table project, the plan's checks over every table), so a
resumed round replayed every pair measured before it, and each round had less time for
new reads than the one before (1827, 43, 11, 4, 2 reads in five rounds, the
last four spending 4 to 9 minutes replaying pairs before their first new read; the
publish failed unfinished). What each of them found is kept here, under the run, so a
round resumes them where the last one stopped.

None is needed to publish: a pair not measured keeps what the version before measured
of it, a join not measured is planned as before, relationships not compared are asked
about as before. So each takes its own time of the publish
(LIMITS_S), over its rounds, and none in its last round (PUBLISH_ROUNDS): past it, what is
not yet measured is skipped, said on its read (definitions.TIME_SPENT,
scope_coverage.TIME_SPENT, same_rows.TIME_SPENT), and the version is published. Each has its
own because they are not worth the same: the scope coverage decides which joins a question's
rows may take, and so its answer; relationships that reach one row spare a question asked
back; a pair only adds a note. Sharing one time, the pairs measured first spent
all of it on a large source and the coverage never ran.
"""

import json
import math
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Literal

from application.analysis.analysis_store import AnalysisRun, run_prefix
from application.analysis.deadlines import PUBLISH_ROUNDS
from application.artifacts import ArtifactNotFound, ArtifactStore
from core.knowledge.definitions import PairRead
from core.knowledge.model import DefinitionPair
from core.knowledge.same_rows import Counts, SameRowsRead
from core.knowledge.scope_coverage import ScopeCoverageRead

Measure = Literal["scope_coverage", "same_rows", "definition_pairs"]
# What each optional measurement may take of a publish, over all its rounds, measured in
# this order: the coverage first, for the answers it decides. All, forty minutes of a
# worker's 15-minute runs, with the required phases of a large source (about 6 minutes)
# still well inside the five rounds' 75 minutes.
LIMITS_S: dict[Measure, float] = {
    "scope_coverage": 600.0,
    "same_rows": 600.0,
    "definition_pairs": 1200.0,
}


def publish_measures_key(run: AnalysisRun) -> str:
    return f"{run_prefix(run)}/publish-measures.json"


class PublishMeasures:
    """One round's view of the optional measurements: those the rounds before it kept
    (none on the first, `resumed` False), the time each spent, and how much each has left.
    `round_`: this round's number, 0 the first; the last one measures nothing new."""

    def __init__(
        self,
        artifacts: ArtifactStore,
        key: str,
        *,
        resumed: bool,
        round_: int,
        limits_s: Mapping[Measure, float] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._artifacts = artifacts
        self._key = key
        last = round_ >= PUBLISH_ROUNDS - 1
        # The publish's last round: nothing new is measured, nothing waits for another.
        self.last = last
        limits_s = LIMITS_S if limits_s is None else limits_s
        self._limits_s = {k: 0.0 if last else limits_s[k] for k in LIMITS_S}
        self._clock = clock
        self._since: tuple[Measure, float] | None = None
        self.spent: dict[Measure, float] = dict.fromkeys(LIMITS_S, 0.0)
        self.pairs: dict[str, tuple[DefinitionPair, PairRead]] = {}
        self.coverage: dict[str, tuple[float | None, ScopeCoverageRead]] = {}
        self.same_rows: dict[str, tuple[Counts, SameRowsRead]] = {}
        # The version this publish wrote, and its steps after (analysis._after_publish):
        # done, deferred. None until it is written; a resumed round finds it here.
        self.published: dict[str, Any] | None = None
        kept = self._optional() if resumed else None
        if kept:
            self.published = kept.get("published")
            # A round of the release before kept one time for both, the pairs' first.
            by = kept.get("spent") or {"definition_pairs": kept.get("spent_s", 0.0)}
            self.spent |= {k: float(v) for k, v in by.items() if k in LIMITS_S}
            self.pairs = {
                k: (DefinitionPair.model_validate(p), PairRead.model_validate(r))
                for k, (p, r) in kept.get("pairs", {}).items()
            }
            self.coverage = {
                k: (share, ScopeCoverageRead.model_validate(r))
                for k, (share, r) in kept.get("coverage", {}).items()
            }
            self.same_rows = {
                k: (counts, SameRowsRead.model_validate(r))
                for k, (counts, r) in kept.get("same_rows", {}).items()
            }

    def _optional(self) -> dict[str, Any] | None:
        try:
            return json.loads(self._artifacts.get_json(self._key))
        except ArtifactNotFound:
            return None

    @property
    def spent_s(self) -> float:
        return sum(self.spent.values())

    def time_left(self, measure: Measure) -> float:
        """What `measure` may still take: none past its limit, or in the last round."""
        running = 0.0
        if self._since is not None and self._since[0] == measure:
            running = self._clock() - self._since[1]
        return self._limits_s[measure] - self.spent[measure] - running

    @contextmanager
    def measuring(self, measure: Measure) -> Iterator[Callable[[], float]]:
        """Time spent within counts against `measure`'s limit, however the phase ends;
        what it has left, as it runs, is given to read."""
        self._since = (measure, self._clock())
        try:
            yield lambda: self.time_left(measure)
        finally:
            self.spent[measure] += self._clock() - self._since[1]
            self._since = None

    def save(self) -> None:
        self._artifacts.put_json(
            self._key,
            json.dumps(
                {
                    # Both together too, as the release before reads its one time.
                    "spent_s": self.spent_s if math.isfinite(self.spent_s) else 0.0,
                    "spent": {k: v if math.isfinite(v) else 0.0 for k, v in self.spent.items()},
                    "pairs": {
                        k: [p.model_dump(mode="json"), r.model_dump(mode="json")]
                        for k, (p, r) in self.pairs.items()
                    },
                    "coverage": {
                        k: [share, r.model_dump(mode="json")]
                        for k, (share, r) in self.coverage.items()
                    },
                    "same_rows": {
                        k: [counts, r.model_dump(mode="json")]
                        for k, (counts, r) in self.same_rows.items()
                    },
                    **({"published": self.published} if self.published is not None else {}),
                },
                ensure_ascii=False,
            ),
        )
