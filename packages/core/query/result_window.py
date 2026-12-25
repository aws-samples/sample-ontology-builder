"""A proved result order and its private display-window contract.

Producers establish the group/measure/time lineage. This module only lowers those
proved output names, then binds overflow handling to the final capped SQL. It does
not infer roles from values, labels, or a column's position.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokenizer_core import TokenType

from core.query.row_cap import at_most, limit_of
from core.query.spec import ROWS_SHOWN
from core.sqltree import KEPT_AT, Names, cut_first

ORDER_UNPROVED = "result.order_unproved"
ORDER_UNPROVED_MESSAGE = "조회 결과의 순서를 확인하지 못해 답을 확정하지 못했습니다."
WINDOW_MISMATCH = "result.window_mismatch"
TIME_AXIS_UNPROVED = "result.time_axis_unproved"
_TIME_AXIS_ASKS = (
    "time_axis requests a host default window for a supported simple group with a "
    "data-dependent date/timestamp output; use null when no host window is requested, "
    "including categorical dates and unsupported query shapes. "
)
TIME_AXIS_REPAIR = _TIME_AXIS_ASKS + "Correct only time_axis; keep the query itself unchanged."
# The model's own SQL may put its rows in order itself: the calculation stays what it was.
SQL_TIME_AXIS_REPAIR = _TIME_AXIS_ASKS + (
    "Correct time_axis, or use null and order the rows by a top-level ORDER BY of the query; "
    "keep the rest of the query unchanged."
)


class TimeAxisUnproved(ValueError):
    """An explicit temporal-axis claim that cannot be validated, even on few rows."""


class WindowUnsupported(ValueError):
    """The producer cannot use this default without changing authored selection."""


class WindowMismatch(ValueError):
    """Private overflow metadata no longer describes the SQL or returned window."""


def canonical_sql_hash(sql: str) -> str:
    statements = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise WindowMismatch("not_one_query")
    canonical = statements[0].sql(dialect="trino", comments=False)
    return sha256(canonical.encode()).hexdigest()


def authored_slice(sql: str) -> bool:
    """Include LIMIT ALL, which the SQL parser represents as no limit node."""
    depth = 0
    for token in sqlglot.tokenize(sql, dialect="trino"):
        if token.token_type == TokenType.L_PAREN:
            depth += 1
        elif token.token_type == TokenType.R_PAREN:
            depth -= 1
        elif depth == 0 and token.token_type in {
            TokenType.LIMIT,
            TokenType.FETCH,
            TokenType.OFFSET,
        }:
            return True
    return False


def unproved_cut(sql: str, row_count: int, *, authored_sql: str | None = None) -> bool:
    """Whether an unordered, unproved result may be only an arbitrary display subset."""
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="trino") if s is not None]
        if len(statements) != 1 or not isinstance(statements[0], exp.Query):
            return row_count >= ROWS_SHOWN
        if statements[0].args.get("order") is not None:
            return False
    except SqlglotError:
        # Execution must already have rejected malformed SQL. Do not bless a full
        # screen of rows on an unread ordering contract if a caller violates that.
        return row_count >= ROWS_SHOWN
    return row_count > ROWS_SHOWN or (
        row_count == ROWS_SHOWN and limit_of(authored_sql or sql) == ROWS_SHOWN
    )


@dataclass(frozen=True)
class ResultOrder:
    """Output names established by a producer's structural analysis."""

    group_columns: tuple[str, ...]
    measure_column: str | None
    time_column: str | None = None

    def __post_init__(self) -> None:
        if not self.group_columns or len(set(self.group_columns)) != len(self.group_columns):
            raise WindowUnsupported("group_columns")
        if self.measure_column in self.group_columns:
            raise WindowUnsupported("measure_is_group")
        if self.time_column is not None and (
            self.time_column not in self.group_columns or self.measure_column is None
        ):
            raise WindowUnsupported("time_axis")


@dataclass(frozen=True)
class ResultWindow:
    """Never serialized: where the cap's extra row is, bound to the shown SQL."""

    sql_sha256: str
    kind: Literal["first", "latest", "authored"]
    limit: int = ROWS_SHOWN

    def __post_init__(self) -> None:
        if self.kind not in ("first", "latest", "authored") or not 1 <= self.limit <= ROWS_SHOWN:
            raise WindowMismatch("window_contract")
        if len(self.sql_sha256) != 64 or any(c not in "0123456789abcdef" for c in self.sql_sha256):
            raise WindowMismatch("sql_hash")

    def matches(self, sql: str) -> bool:
        try:
            return canonical_sql_hash(sql) == self.sql_sha256
        except SqlglotError, WindowMismatch:
            return False

    @property
    def newest_kept(self) -> bool:
        return self.kind == "latest"

    @property
    def countable_from_sql(self) -> bool:
        # A latest window has its N+1 selection inside the SQL. An authored slice
        # may have been reduced by the display cap. Neither is a full relation.
        return self.kind == "first"


@dataclass(frozen=True)
class WindowedSql:
    sql: str
    window: ResultWindow


def authored_window(sql: str) -> WindowedSql:
    """Preserve authored selection under the existing cap, without claiming a total."""
    rendered = at_most(sql, ROWS_SHOWN + 1)
    return WindowedSql(rendered, ResultWindow(canonical_sql_hash(rendered), "authored"))


def ordered_window(sql: str) -> WindowedSql:
    """Bind an already ordered query's host cap without introducing an order."""
    query = sqlglot.parse_one(sql, dialect="trino")
    if not isinstance(query, exp.Query) or query.args.get("order") is None:
        raise WindowUnsupported("missing_top_order")
    rendered = at_most(sql, ROWS_SHOWN + 1)
    return WindowedSql(rendered, ResultWindow(canonical_sql_hash(rendered), "first"))


def apply_window(
    sql: str | exp.Select, order: ResultOrder, *, limit: int = ROWS_SHOWN
) -> WindowedSql:
    """Apply a default only to an un-ordered, un-sliced final SELECT.

    Authored inner selections are never lifted or removed. A producer must also
    establish that those selections are compatible with its proposed default.
    """
    if isinstance(sql, str) and authored_slice(sql):
        raise WindowUnsupported("authored_selection")
    query = sqlglot.parse_one(sql, dialect="trino") if isinstance(sql, str) else sql.copy()
    if not isinstance(query, exp.Select):
        raise WindowUnsupported("final_select")
    if any(query.args.get(key) is not None for key in ("order", "limit", "offset")):
        raise WindowUnsupported("authored_selection")
    if not 1 <= limit <= ROWS_SHOWN:
        raise WindowUnsupported("display_limit")
    outputs = tuple(item.alias_or_name for item in query.expressions)
    if (
        not all(outputs)
        or any(item.is_star for item in query.expressions)
        or len({name.casefold() for name in outputs}) != len(outputs)
    ):
        raise WindowUnsupported("output_names")
    required = {*order.group_columns, *([order.measure_column] if order.measure_column else [])}
    if not required <= set(outputs):
        raise WindowUnsupported("output_mismatch")
    if order.time_column is not None:
        if KEPT_AT.casefold() in {name.casefold() for name in outputs}:
            raise WindowUnsupported("reserved_output")
        rest = [name for name in order.group_columns if name != order.time_column]
        positions = {name: i + 1 for i, name in enumerate(outputs)}
        selected = [(positions[order.time_column], True, False)]
        selected += [(positions[name], False, False) for name in rest]
        shown = [(positions[name], False, False) for name in [order.time_column, *rest]]
        query = cut_first(query, selected, shown, limit + 1, Names())
        kind: Literal["first", "latest"] = "latest"
    else:
        keys = (
            *([(order.measure_column, True)] if order.measure_column else []),
            *((name, False) for name in order.group_columns),
        )
        query.set(
            "order",
            exp.Order(
                expressions=[
                    exp.Ordered(
                        this=exp.column(name, quoted=True), desc=descending, nulls_first=False
                    )
                    for name, descending in keys
                ]
            ),
        )
        kind = "first"
    rendered = at_most(query.sql(dialect="trino"), limit + 1)
    return WindowedSql(rendered, ResultWindow(canonical_sql_hash(rendered), kind, limit))


def trim_window[Row](sql: str, rows: Sequence[Row], window: ResultWindow) -> tuple[list[Row], bool]:
    """Validate before dropping the one overflow row; never guess on a stale descriptor."""
    if (
        not isinstance(window, ResultWindow)
        or not window.matches(sql)
        or len(rows) > window.limit + 1
    ):
        raise WindowMismatch("result_window_mismatch")
    cut = len(rows) > window.limit
    if not cut:
        return list(rows), False
    return list(rows[-window.limit :] if window.newest_kept else rows[: window.limit]), True
