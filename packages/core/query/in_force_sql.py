"""What an answer whose SQL a model wrote, or Ontop, says of the rows it reads from before the day
its document counts a definition from (in_force): how many they are, of how many. Such SQL does not
say which definition a figure of it is, so nothing is asked: the question is answered, and what the
document leaves unsaid is said beside.

Said of a definition of the question only where the SQL reads every column it is computed from, and
where the rows can be told: those of the query that computes something of the rows of the table that
holds the date, whichever queries pass them on to it (`_computed_in`). One query more counts them,
over the same rows, stopped past what the answer read. Where the SQL compares that date otherwise
than to keep those rows (in a CASE, a FILTER, or of a figure already computed), it says itself how
they are counted, and nothing is said."""

import logging
from collections.abc import Callable, Iterator, Sequence
from decimal import Decimal
from functools import partial
from itertools import islice
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from core.knowledge.date_parts import own_name
from core.knowledge.document_definitions import read_by
from core.knowledge.json_columns import field_of, with_field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.query.entity_grain import _aggregates_in, _base, _bind, _Bound, _traced
from core.query.held import HeldDefinition, Since, definition_of, held_in
from core.query.in_force import said_of
from core.query.notes import Note, note
from core.query.rows_read import over_rows, with_read
from core.query.spec import Measure, QuerySpec
from core.query.sql_reads import _conjuncts

log = logging.getLogger(__name__)

# The queries counting the rows of one day's definitions in one answer, at most.
PLACES_COUNTED = 3
# A table, and a column of it; None for its rows.
type _Read = tuple[str, str | None]


def said_before(
    snapshot: KnowledgeSnapshot, sql: str, run_sql: Callable[..., Any] | None, scanned: int = 0
) -> list[Note]:
    """What an answer of `sql` says of the rows it reads from before the day each definition of
    the question is counted from (module doc). `scanned`: the bytes it read."""
    dated: dict[str, list[HeldDefinition]] = {}
    for d in held_in(snapshot).values():
        if d.since is not None and d.id == definition_of(d.id):
            dated.setdefault(d.since.rows.model_dump_json(), []).append(d)
    if run_sql is None or not dated or (bound := _bind(snapshot, sql)) is None:
        return []
    limit = {"max_scanned_bytes": scanned} if scanned else {}
    said = []
    for those in dated.values():
        since = those[0].since
        assert since is not None
        run = partial(run_sql, since.rows.table, **limit)
        counted = [
            (d, *read)
            for d, counting in islice(_countings(snapshot, bound, those, since), PLACES_COUNTED)
            if (read := _counted(snapshot, counting, run)) is not None
        ]
        d, rows, of = max(counted, key=lambda one: one[1], default=(None, 0, 0))
        if d is not None and rows:
            shown = {"word": d.term, "rows": f"{rows:,}", "of": f"{of:,}"}
            said.append(note("figure.definition_before_day", **shown, **said_of(snapshot, since)))
    return said


def _counted(
    snapshot: KnowledgeSnapshot, sql: str, run: Callable[[str], Any]
) -> tuple[int, int] | None:
    """How many rows are from before the day, and how many there are; None where they cannot be
    counted."""
    from core.query.row_policy import protect_row_policies

    try:
        [[earlier, every]] = run(protect_row_policies(snapshot, sql)).rows
        return int(Decimal(str(earlier))), int(Decimal(str(every)))
    except Exception as error:  # what cannot be counted is not said, nor is the answer lost
        log.info("in_force_sql.uncounted %s", type(error).__name__)
        return None


def _countings(
    snapshot: KnowledgeSnapshot, bound: _Bound, those: Sequence[HeldDefinition], since: Since
) -> Iterator[tuple[HeldDefinition, str]]:
    """Each place the SQL computes something of the rows whose date tells them, as the query
    counting them there, with the first of `those` definitions it reads the columns of."""
    table, column = since.rows.table, _own_column(snapshot, since.rows.table, since.rows.column)
    each = [(x, name) for x in bound.levels for name, t in _base(bound, x).items() if t.id == table]
    for i, (level, name) in enumerate(each):
        day = exp.column(column, table=name, quoted=True)
        if (found := _computed_in(bound, level, day, f"counted_from_{i}")) is None:
            continue
        read = _columns_read(bound, found[0])
        d = next((d for d in those if _reads(snapshot, d) <= read), None)
        if d is not None and (counting := _counting(snapshot, *found, since)) is not None:
            yield d, counting


def _own_column(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> str:
    """The column of a table that holds `column`: itself, the JSON text it is a field of, or the
    date it is a part of."""
    table = next((t for t in snapshot.tables if t.id == table_id), None)
    if table is None:
        return column
    field = field_of(table, column)
    return field[0].name if field is not None else own_name(table, column)


def _reads(snapshot: KnowledgeSnapshot, d: HeldDefinition) -> set[_Read]:
    """What a definition is computed from, the date it is counted from aside."""
    computed = d.model_copy(update={"since": None}).model_dump(mode="json")
    return {
        (table, _own_column(snapshot, table, column).lower() if column else None)
        for table, column, _ in read_by(computed)
    }


def _selected(level: Scope) -> dict[str, Any]:
    """What a query selects from, by the name it gives it."""
    return {name: source for name, (_, source) in level.selected_sources.items()}


def _columns_read(bound: _Bound, level: Scope) -> set[_Read]:
    """What a query reads of the catalog, with the queries it selects from."""
    found: set[_Read] = {(table.id, None) for table in _base(bound, level).values()}
    for column in level.columns:
        if (traced := _traced(bound, level, column)) is not None:
            found.add((traced[0].id, traced[1]))
    for source in _selected(level).values():
        if isinstance(source, Scope):
            found |= _columns_read(bound, source)
    return found


def _computed_in(
    bound: _Bound, level: Scope, day: exp.Column, carried: str
) -> tuple[Scope, exp.Column] | None:
    """The query that computes something of the rows `level` reads a table's rows in, or shows
    them, with the date of each there: `carried` through the queries that only pass them on.
    None where the SQL compares that date otherwise (module doc), or reads them twice."""
    dates, found = {(day.table, day.name.lower())}, None
    while isinstance(select := level.expression, exp.Select):
        compared = [*select.expressions, select.args.get("group"), select.args.get("having")]
        if found is not None:  # which of the rows are read is settled below
            compared += [select.args.get("where"), *(select.args.get("joins") or [])]
        if any(_compares(part, dates) for part in compared):
            return None
        above = [(x, name) for x in bound.levels for name, s in _selected(x).items() if s is level]
        if found is None and (not above or _computes(select)):
            found = level, day
        if not above:
            return found if level is bound.levels[-1] else None
        if len(above) > 1:
            return None
        [(level, name)] = above
        dates = {(name, p.alias_or_name.lower()) for p in select.expressions if _of(p, dates)}
        if found is None:
            select.append("expressions", exp.alias_(day.copy(), carried, quoted=True))
            day = exp.column(carried, table=name, quoted=True)
    return None


def _of(part: exp.Expr, dates: set[tuple[str, str]]) -> bool:
    return any((c.table, c.name.lower()) in dates for c in part.find_all(exp.Column))


def _compares(part: exp.Expr | None, dates: set[tuple[str, str]]) -> bool:
    """Whether a part of a query tells rows apart by one of `dates`."""
    told = (exp.Predicate, exp.Case, exp.If, exp.ArgMax, exp.ArgMin)
    return part is not None and any(_of(x, dates) for x in part.find_all(*told))


def _computes(select: exp.Select) -> bool:
    """Whether a query makes one row of several: what it gives is no table's row any more."""
    if any(select.args.get(part) is not None for part in ("group", "distinct")):
        return True
    return any(_aggregates_in(shown, select) for shown in select.expressions)


def _counting(
    snapshot: KnowledgeSnapshot, level: Scope, day: exp.Column, since: Since
) -> str | None:
    """The query counting the rows a query reads from before the day, then all of them."""
    from core.query.plan import PlanRefusal

    where = level.expression.args.get("where")
    kept = _conjuncts(where.this if where is not None else None)
    try:
        earlier = _earlier(snapshot, since, day)
    except PlanRefusal:
        return None
    every = exp.Count(this=exp.Star())
    query = over_rows(level, [exp.alias_(earlier, "earlier"), exp.alias_(every, "of")], kept)
    return with_read(query, level.expression) if query is not None else None


def _earlier(snapshot: KnowledgeSnapshot, since: Since, day: exp.Column) -> exp.Expr:
    """How many rows are from before the day by the date `day`, as the compiler writes it."""
    from core.query.plan import compile_plan

    rows = since.before.model_copy(update={"via": []})
    count = Measure(aggregation="count", table=rows.table, label="n", filters=[rows])
    asked = QuerySpec(answerable=True, measures=[count])
    written = sqlglot.parse_one(compile_plan(with_field_columns(snapshot), asked).sql, "trino")
    [counted] = written.expressions
    return counted.unalias().transform(lambda x: day.copy() if isinstance(x, exp.Column) else x)
