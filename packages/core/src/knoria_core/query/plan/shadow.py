"""The plan compiler beside phase 1 on the answer path (COMPILER-DESIGN.md §6 M4, M5).

Shadow (`PlanUse.shadow`): every spec phase 1 compiles is compiled by the plan too, with
the same knowledge and day; its SQL is never run. One structured line per spec says
how the two compare, in digests and codes only: no value of the customer's data, no
table or column name.

Switch (`PlanUse.shapes`): a spec every shape of which is listed, and that the plan
plans, runs the plan's SQL; any other runs phase 1. An empty list is phase 1 everywhere.

Plan-only (query/plan_only.py): a spec carrying a construct only the plan answers is the
plan's from the start, switched or not; its key is no shape to switch.
"""

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from knoria_core.query.plan import PlanCompiled
from knoria_core.query.plan.nodes import (
    Combine,
    Derive,
    Elapsed,
    Funnel,
    Gaps,
    GrainKey,
    InnerRows,
    InWindow,
    Keep,
    Meet,
    Rank,
    SemiJoin,
    TimedAgg,
    TimelessAgg,
    TimeSpine,
    Window,
    walk,
)
from knoria_core.query.plan_only import CONSTRUCTS

log = logging.getLogger(__name__)

# The shapes a spec is made of, as the switch names them. `single`: none of the others
# (a spec of one table's figures, broken down and cut).
SHAPES = frozenset(
    {
        "single",
        "across",  # figures of several tables (or dates) met on the breakdown
        "derived",  # figures made after aggregating, a calendar, lookbacks
        "rank",  # the first n within each group
        "compare",  # groups kept by comparing figures
        "rows_in",
        "over",
        "funnel",
        "gap",
        "between",
        "window",
        "bins",
        "first_last",
        "shift",
    }
)


def named_shapes(value: str) -> frozenset[str]:
    """The shapes KNORIA_PLAN_SHAPES switches: names split on commas, each one of SHAPES
    (ValueError naming the others); "all", every one (the plan's refusals final)."""
    if value.strip() == "all":
        return SHAPES
    shapes = frozenset(s.strip() for s in value.split(",") if s.strip())
    routed = sorted(shapes & CONSTRUCTS.keys())
    if routed:
        raise ValueError(f"{routed} are plan-only: answered by the plan always, not switched")
    unknown = shapes - SHAPES
    if unknown:
        known = ", ".join(sorted(SHAPES))
        raise ValueError(f"unknown plan shapes {sorted(unknown)}; known: {known}")
    return shapes


@dataclass(frozen=True)
class PlanUse:
    """How the answer path uses the plan compiler: `shadow` compiles every spec beside
    phase 1 and logs the comparison; `shapes` are the ones whose specs it answers."""

    shadow: bool = False
    shapes: frozenset[str] = frozenset()

    @property
    def on(self) -> bool:
        return self.shadow or bool(self.shapes)

    @property
    def final(self) -> bool:
        """Every shape switched: the plan's refusal is the answer's, never phase 1's
        reading of the same spec (2026-10-06: phase 1 showed a count as a ratio where the
        plan refused a division it did not plan). Fewer switched is the kill switch: a
        spec the plan does not answer is phase 1's, as before."""
        return self.shapes >= SHAPES


OFF = PlanUse()


def shapes_of(compiled: PlanCompiled) -> frozenset[str]:
    """The shapes a planned spec is made of, read from its plan."""
    assert compiled.plan is not None and compiled.bound is not None
    bound = compiled.bound
    found: set[str] = set()
    periods = [p.period for p in (bound.parts or (bound,))]
    if any(p is not None and p.shift is not None for p in periods):
        found.add("shift")
    if bound.steps:
        found.add("funnel")
    for n in walk(compiled.plan):
        if isinstance(n, Meet) and sum(s is None for s in (n.shifts or (None,) * len(n.parts))) > 1:
            found.add("across")
        elif isinstance(n, Derive | Window | Combine | TimeSpine):
            found.add("derived")
        elif isinstance(n, Rank):
            found.add("rank")
        elif isinstance(n, Keep):
            found.add("compare")
        elif isinstance(n, SemiJoin):
            found.add("rows_in")
        elif isinstance(n, InnerRows):
            found.add("over")
        elif isinstance(n, Funnel):
            found.add("funnel")
        elif isinstance(n, Gaps):
            found.add("gap")
        elif isinstance(n, Elapsed):
            found.add("between")
        elif isinstance(n, InWindow):
            found.add("window")
        elif isinstance(n, GrainKey) and n.bins:
            found.add("bins")
        elif isinstance(n, TimedAgg | TimelessAgg) and n.measure.agg in ("first", "last"):
            found.add("first_last")
    return frozenset(found or {"single"})


def digest(value: Any) -> str:
    """A short digest of a value (text, or anything JSON can say)."""
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# A refusal's field when it names a place in the spec or a node type (never a value).
_FIELD = re.compile(r"[A-Za-z_]+(\[\d+\])?(\.[A-Za-z_]+(\[\d+\])?)*")


def unplanned_field(field: object) -> str:
    """The field a plan names as not planned yet, when it is a spec path or a node type;
    its digest otherwise, so that a name of the customer's data never reaches the log."""
    text = str(field)
    return text if _FIELD.fullmatch(text) else f"digest:{digest(text)}"


@dataclass
class Shadow:
    """What one spec's line says: the plan's compile beside phase 1's, and the answer run
    (by whichever compiler ran it)."""

    spec_hash: str
    phase1_sql: str | None = None  # digest; None: phase 1 refused (phase1_code)
    phase1_code: str = ""
    phase1_ms: int = 0
    plan_sql: str | None = None
    plan_code: str = ""  # a refusal code, plan.unplanned, or plan.crash
    plan_field: str = ""
    plan_error: str = ""  # an exception's type, for plan.crash
    plan_ms: int = 0
    shapes: tuple[str, ...] = ()
    ran: str = "phase1"
    scanned_bytes: int | None = None
    result: str | None = None
    run_code: str = ""
    # A plan.crash's record (answer.PlanCrash: the spec, the exception, the plan's frames):
    # kept with the answer, where it can be read back from its spec_hash; never in the line,
    # which is logged (a spec names the customer's tables and values).
    crash: Any = None

    def line(self) -> dict[str, Any]:
        return {
            "spec_hash": self.spec_hash,
            "phase1_sql": self.phase1_sql,
            "phase1_code": self.phase1_code or None,
            "phase1_ms": self.phase1_ms,
            "plan_sql": self.plan_sql,
            "plan_code": self.plan_code or None,
            "plan_field": self.plan_field or None,
            "plan_error": self.plan_error or None,
            "plan_ms": self.plan_ms,
            "sql_equal": self.phase1_sql is not None and self.phase1_sql == self.plan_sql,
            "shapes": list(self.shapes),
            "ran": self.ran,
            "scanned_bytes": self.scanned_bytes,
            "result": self.result,
            "run_code": self.run_code or None,
        }

    def write(self) -> None:
        log.info("plan.shadow %s", json.dumps(self.line(), sort_keys=True))
