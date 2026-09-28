"""The differential survey restricted to what the plan compiler plans (M1: one table and
its parents; M2: the figures made from its aggregated ones), run on both compilers over
the same examples: the plan compiler's differences are its own to fix, the phase 1
compiler's on the same subset are the baseline."""

import time
from collections import Counter
from dataclasses import dataclass, field

from oracle.engine import Outcome, differ
from oracle.generator import Example, RandomChooser, example
from oracle.survey import FAILURES


@dataclass
class SubsetSurvey:
    n: int
    seconds: float = 0.0
    unplanned: Counter = field(default_factory=Counter)
    plan: Counter = field(default_factory=Counter)
    phase1: Counter = field(default_factory=Counter)
    # (seed, example, plan outcome, phase 1 outcome) of every failure of either.
    failures: list[tuple[int, Example, Outcome, Outcome]] = field(default_factory=list)
    refusals: Counter = field(default_factory=Counter)
    # (plan outcome, phase 1 outcome) of each example of the subset.
    pairs: Counter = field(default_factory=Counter)

    @property
    def subset(self) -> int:
        return sum(self.plan.values())

    def report(self) -> str:
        def line(name: str, kinds: Counter) -> str:
            failed = sum(kinds[k] for k in FAILURES)
            return (
                f"  {name:<8} "
                + ", ".join(f"{k}={v}" for k, v in sorted(kinds.items()))
                + (f"   failures={failed}")
            )

        lines = [
            f"plan subset survey: {self.n} examples in {self.seconds:.1f}s, "
            f"{self.subset} planned (single-table), {sum(self.unplanned.values())} not",
            line("plan", self.plan),
            line("phase1", self.phase1),
            "",
            "plan x phase1: "
            + ", ".join(f"{p}/{o}={n}" for (p, o), n in sorted(self.pairs.items())),
            "",
            "not planned yet, by field:",
            *(f"  {n:>5}  {f}" for f, n in self.unplanned.most_common()),
        ]
        if self.refusals:
            lines += ["", "refused by the plan compiler, defined by the interpreter:"]
            lines += [f"  {n:>5}  {m}" for m, n in self.refusals.most_common(15)]
        return "\n".join(lines)


def _field(detail: str) -> str:
    """measures[1].derive -> measures[].derive"""
    import re

    return re.sub(r"\[\d+\]", "[]", detail)


def survey_subset(n: int, seed: int = 0) -> SubsetSurvey:
    out = SubsetSurvey(n)
    started = time.perf_counter()
    for i in range(n):
        at = seed * 1_000_003 + i
        ex = example(RandomChooser(at))
        planned = differ(ex.world.snapshot, ex.spec, ex.world.rows, "plan")
        if planned.kind == "unplanned":
            out.unplanned[_field(planned.detail)] += 1
            continue
        old = differ(ex.world.snapshot, ex.spec, ex.world.rows, "phase1")
        out.plan[planned.kind] += 1
        out.phase1[old.kind] += 1
        out.pairs[(planned.kind, old.kind)] += 1
        if planned.kind == "unsupported":
            out.refusals[planned.refusal[:90]] += 1
        if planned.kind in FAILURES or old.kind in FAILURES:
            out.failures.append((at, ex, planned, old))
    out.seconds = time.perf_counter() - started
    return out
