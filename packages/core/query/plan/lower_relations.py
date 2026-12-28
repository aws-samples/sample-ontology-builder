"""Relations of aggregated figures (M2, part of lower): each node a SELECT of named columns
over the one below it, never *; and the columns a relation carries beside the answer's
(the groups a lookback reads back alone, the groups compared with no value known, whether
a bucket had rows or is covered, the rows' first bucket).
"""

from dataclasses import dataclass, field

from sqlglot import exp

from core.query.plan.digits import Made
from core.sqltree import Names, aliased, subquery
from core.sqltree import column as col

# The columns a calendar carries after the answer's when it reads buckets back: the first
# three groups only those buckets hold, by name, and how many they are.
LOOKBACK_ONLY = ("lb0", "lb1", "lb2", "lbn")
# Last, when groups are compared: how many had a compared figure of no value known.
COMPARED_UNKNOWN = "cmpu"
HAD = "had"
# The rows' first bucket, read by a Trim of the buckets laid before them.
ROWS_FIRST = "rows_first"


def covered_name(figure: str) -> str:
    """The column saying whether the data covers a figure's bucket (1) or not (0)."""
    return f"cv_{figure}"


@dataclass
class _Lowering:
    names: Names
    drop_hidden: bool
    reads: set[str] = field(default_factory=set)
    # How each figure of the rows is made (digits.figures_made), by its name.
    made: dict[str, Made] = field(default_factory=dict)


@dataclass(frozen=True)
class _Rel:
    query: exp.Query
    columns: tuple[str, ...]
    # Named queries the relation reads (a funnel's rows and steps), set on the whole.
    ctes: tuple[tuple[str, exp.Query], ...] = ()


def _named(names: list[str] | tuple[str, ...], alias: str | None = None) -> list[exp.Expr]:
    return [col(alias, n) for n in names]


def _over(ctx: _Lowering, rel: _Rel, prefix: str = "q") -> tuple[str, exp.Subquery]:
    alias = ctx.names(prefix)
    return alias, subquery(rel.query, alias)


def _where(ctx: _Lowering, below: _Rel, kept: exp.Expr) -> _Rel:
    _, source = _over(ctx, below)
    return _Rel(
        exp.Select(expressions=_named(below.columns)).from_(source).where(kept), below.columns
    )


def _extended(ctx: _Lowering, below: _Rel, added: list[tuple[str, exp.Expr]]) -> _Rel:
    """`below` with columns added, computed over its rows."""
    _, source = _over(ctx, below)
    items = [*_named(below.columns), *(aliased(v, n) for n, v in added)]
    return _Rel(
        exp.Select(expressions=items).from_(source), (*below.columns, *(n for n, _ in added))
    )
