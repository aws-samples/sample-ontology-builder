"""The differential survey: N seeded examples, each a refusal or interpreter == DuckDB,
with the coverage report of §5.2 item 3."""

import itertools
import time
from collections import Counter
from dataclasses import dataclass, field

from oracle.engine import Outcome, differ
from oracle.generator import Example, RandomChooser, example
from oracle.interpreter import Loose

# The feature pairs §6 M0 asks the grammar to cross on purpose.
PAIRS = [
    ("period", "dimension.time"),
    ("period", "derive.share"),
    ("derive.previous", "derive.share"),
    ("period", "top_per_group"),
    ("snapshot", "derive.share"),
    ("snapshot", "derive.running_total"),
    ("inherited_rule", "rows_in"),
    ("inherited_rule", "measure.rows_in"),
    ("two_dates", "dimension.time"),
    ("two_dates", "period.column"),
    ("funnel", "funnel.repeated_step"),
    ("null_keys", "rows_in.lacks"),
    ("rows_in.snapshot", "rows_in.within.ever"),
    ("rule", "measure.gap"),
    ("filter.!=", "null_keys"),
    ("shape.across", "period.column"),
    ("period.column.parent", "dimension.time"),
    ("shape.across", "period.column.parent"),
    ("pay_time.compact", "dimension.time"),
    ("pay_time.partition", "period"),
    ("composite_key", "dimension.composite"),
    ("orphans", "dimension.parent"),
    ("lookback", "derive.share"),
    ("lookback", "top_per_group"),
    ("lookback", "top"),
    ("lookback", "snapshot"),
]

FAILURES = ("mismatch", "compiled_undefined", "crash")


@dataclass
class Survey:
    n: int
    seconds: float = 0.0
    kinds: Counter = field(default_factory=Counter)
    features: Counter = field(default_factory=Counter)
    compiled_features: Counter = field(default_factory=Counter)
    pairs: Counter = field(default_factory=Counter)
    refusals: Counter = field(default_factory=Counter)
    uncovered: Counter = field(default_factory=Counter)
    failures: list[tuple[int, Example, Outcome]] = field(default_factory=list)
    # The interpreter's cells of the answers compared, and those it leaves loose (D6: two
    # readings accepted). Many loose cells would make a weak gate.
    cells: int = 0
    loose_cells: int = 0
    loose_answers: int = 0

    @property
    def compiled(self) -> int:
        return sum(self.kinds[k] for k in ("match", "mismatch", "compiled_undefined"))

    @property
    def compiled_ratio(self) -> float:
        return self.compiled / self.n if self.n else 0.0

    def report(self) -> str:
        lines = [
            f"oracle survey: {self.n} examples in {self.seconds:.1f}s",
            f"compiled (not refused): {self.compiled} = {self.compiled_ratio:.1%}",
            "outcomes: " + ", ".join(f"{k}={v}" for k, v in sorted(self.kinds.items())),
            f"loose cells (two readings accepted): {self.loose_cells} of {self.cells} compared"
            f" cells, in {self.loose_answers} answers",
            "",
            "feature                          all   compiled",
        ]
        for name, count in sorted(self.features.items()):
            lines.append(f"  {name:<30} {count:>5}  {self.compiled_features[name]:>5}")
        lines.append("")
        lines.append("pairs asked for                                   all")
        for a, b in PAIRS:
            lines.append(f"  {a + ' x ' + b:<48} {self.pairs[(a, b)]:>5}")
        if self.refusals:
            lines.append("")
            lines.append("refused by the compiler, defined by the interpreter (unsupported):")
            for msg, n in self.refusals.most_common(15):
                lines.append(f"  {n:>5}  {msg}")
        if self.uncovered:
            lines.append("")
            lines.append("not covered by the interpreter:")
            for code, n in self.uncovered.most_common():
                lines.append(f"  {n:>5}  {code}")
        return "\n".join(lines)


def survey(n: int, seed: int = 0) -> Survey:
    out = Survey(n)
    started = time.perf_counter()
    for i in range(n):
        ex = example(RandomChooser(seed * 1_000_003 + i))
        outcome = differ(ex.world.snapshot, ex.spec, ex.world.rows)
        out.kinds[outcome.kind] += 1
        compiled = outcome.kind in ("match", "mismatch", "compiled_undefined")
        for f in ex.features:
            out.features[f] += 1
            if compiled:
                out.compiled_features[f] += 1
        for a, b in itertools.product(ex.features, repeat=2):
            if (a, b) in PAIRS:
                out.pairs[(a, b)] += 1
        if outcome.kind == "unsupported":
            out.refusals[outcome.refusal[:90]] += 1
        if outcome.kind == "uncovered":
            out.uncovered[outcome.undefined] += 1
        if outcome.kind in ("match", "mismatch") and outcome.expected is not None:
            values = [v for r in outcome.expected.rows for v in r.values]
            loose = sum(isinstance(v, Loose) for v in values)
            out.cells += len(values)
            out.loose_cells += loose
            out.loose_answers += bool(loose)
        if outcome.kind in FAILURES:
            out.failures.append((seed * 1_000_003 + i, ex, outcome))
    out.seconds = time.perf_counter() - started
    return out
