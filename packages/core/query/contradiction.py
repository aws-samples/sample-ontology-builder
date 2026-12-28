"""A query no row can answer, refused before it runs.

Two equalities that no value meets at once, on one column of one select: in its WHERE, in
a figure's own condition (an aggregate's CASE WHEN), or in its WHERE and a figure's own.
Such a query returns no rows, or a figure that is 0 or empty everywhere, and says nothing
of why: a silent wrong number. The plan compiler asks it of what it wrote (a PlanBug:
I17), and in_spec of the spec before it compiles.

A literal is compared as the day it names when it names one (2026-07-05 and 20260705
are one day), a number by its value (2 and 2.0 are one), else as written; a spec's value as
the values of its column it names
(definition table cond.stored_value: 'Overdue' and 'Overdue   ' of a column storing the
second are one value). Only the conjuncts of an AND are read: an OR's branches are
alternatives, not requirements.
"""

from collections.abc import Callable, Iterable, Iterator
from functools import partial

import sqlglot
from sqlglot import exp

from core.knowledge.concept_inference import canonical, numeric_columns
from core.knowledge.days import day_of
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.query.spec import Condition, ConditionTree, RowsIn, things_asked
from core.query.stored_values import stored_forms
from core.sqltree import DIALECT


def _conjuncts(condition: exp.Expression | None) -> Iterator[exp.Expression]:
    if condition is None:
        return
    while isinstance(condition, exp.Paren):
        condition = condition.this
    if isinstance(condition, exp.And):
        yield from _conjuncts(condition.left)
        yield from _conjuncts(condition.right)
        return
    yield condition


def _literal(node: exp.Expression) -> str | None:
    number = False
    while isinstance(node, exp.Cast | exp.Paren):
        number = number or node.is_type(*exp.DataType.NUMERIC_TYPES)
        node = node.this
    if isinstance(node, exp.Literal):
        text = str(node.this)
        found = day_of(text)
        if found:
            return found.isoformat()
        return canonical(text) if number or node.is_number else text
    return None


def _equalities(condition: exp.Expression | None) -> dict[str, set[str]]:
    """column (as qualified) -> the literals the condition requires it to equal."""
    found: dict[str, set[str]] = {}
    for c in _conjuncts(condition):
        if isinstance(c, exp.EQ):
            pairs = ((c.this, c.expression), (c.expression, c.this))
        elif isinstance(c, exp.In) and len(c.expressions) == 1:
            pairs = ((c.this, c.expressions[0]),)
        else:
            continue
        for column, value in pairs:
            if isinstance(column, exp.Column) and (literal := _literal(value)) is not None:
                found.setdefault(column.sql(dialect=DIALECT).lower(), set()).add(literal)
    return found


def _cases(select: exp.Select) -> Iterator[exp.Expression]:
    """Each figure's own condition: a CASE WHEN inside an aggregate of the select."""
    for item in select.expressions:
        for agg in item.find_all(exp.AggFunc):
            if agg.find_ancestor(exp.Select) is not select:
                continue
            for case in agg.find_all(exp.Case):
                if case.find_ancestor(exp.Select) is not select:
                    continue
                for when in case.args.get("ifs") or []:
                    yield when.this


def contradiction(sql: str) -> str | None:
    """The column two equalities of one select require two values of, or None."""
    for select in sqlglot.parse_one(sql, dialect=DIALECT).find_all(exp.Select):
        where = select.args.get("where")
        kept = _equalities(where.this if where else None)
        for column, values in kept.items():
            if len(values) > 1:
                return column
        for condition in _cases(select):
            for column, values in _equalities(condition).items():
                if len(values) > 1:
                    return column
                if column in kept and not values <= kept[column] and len(kept[column]) == 1:
                    return column
    return None


SPEC_CODE = "spec.contradiction"


def _asked_equal(
    conditions: Iterable[Condition],
    way: Callable[[Condition], tuple[str, ...]],
    numeric: frozenset[tuple[str, str]],
    known: dict[tuple[str, str], ColumnKnowledge],
) -> dict[tuple[str, str, tuple[str, ...]], set[str]]:
    """(table, column, the relation it is read by: `way`) -> values required by equality in
    that logical reading: a day by its day, a number of a column of numbers by its value
    ("4.990" is "4.99"), a text by the values its column stores it as (stored_forms). A
    condition on a code set asks the row's code be a member of the set on the row's own day
    (cond.code_set), no value it writes: it requires no one value, and a figure's own value
    of that column beside it is no contradiction (the SQL keeps the rows both hold)."""
    found: dict[tuple[str, str, tuple[str, ...]], set[str]] = {}
    for c in conditions:
        if c.code_set is not None:
            continue
        listed = isinstance(c.value, list)
        # `in` of one value written alone is that value (the plan reads it as a list of one).
        if c.op in ("=", "in") and (not listed or len(c.value) == 1):
            value = str(c.value[0] if listed else c.value)
            said = day_of(value)
            if said is not None:
                value = said.isoformat()
            elif (c.table, c.column) in numeric:
                value = canonical(value)
            else:
                value = "\n".join(stored_forms(known.get((c.table, c.column)), value))
            found.setdefault((c.table, c.column, way(c)), set()).add(value)
    return found


def _every(items: Iterable[Condition | ConditionTree]) -> Iterator[Condition]:
    """The conditions every row these keep holds (spec.required, and of an any_of the one it has
    where it has no other), a column compared with a number (cond.compared) as the condition on it
    that it is, and what a row kept in no order is kept among: it holds of every row it is one of
    (cond.one_row), in the relation it is read by."""
    for c in items:
        if isinstance(c, Condition):
            yield c
        elif c.all_of or len(c.any_of) == 1:
            yield from _every(c.all_of or c.any_of)
        elif (x := c.compared) is not None:
            given = x.other.number if x.other is not None else x.value
            for side, number in ((x.expression, given), (x.other, x.expression.number)):
                if side is not None and (of := side.column) is not None and number is not None:
                    yield Condition(
                        table=of.table, column=of.column, via=of.via, op=x.op, value=str(number)
                    )
        elif (one := c.one_row) is not None and one.by is None:
            yield from (a.model_copy(update={"via": one.via}) for a in _every(one.among))


def _read_by(snapshot: KnowledgeSnapshot, rows: str, c: Condition) -> tuple[str, ...]:
    """The relation the plan reads a condition on the rows of `rows` by: the one it names, or
    the one there is to follow where it names none (of several that reach one row, the one
    followed for them); none where the plan asks which."""
    from core.query.plan.resolve_tables import candidate_paths  # it reads the plan, which asks this

    ways = [tuple(c.via)] if c.via else candidate_paths(snapshot, rows, c.table)
    return ways[0] if len(ways) == 1 else ()


def _figures(snapshot: KnowledgeSnapshot, spec) -> Iterator[tuple[str, list[Condition]]]:
    """The table whose rows each figure counts, or a list lists, and the figure's own conditions:
    those it is asked by, and its metric's."""
    metrics = {m.id: m for m in snapshot.metrics}
    for m in spec.measures:
        own = [*_every(m.filters)]
        metric = metrics.get(m.metric or "")
        if metric is not None:
            own += [
                Condition(table=metric.table, column=f.column, op=f.op, value=f.value)
                for f in metric.filters
            ]
        yield m.table or (metric.table if metric is not None else ""), own
    if not spec.measures:
        listed = getattr(spec, "records_from", None)
        yield listed.table if listed is not None else "", []


def _elsewhere(spec) -> Iterator[RowsIn]:
    """The rows of another table a question asks about, wherever it does: of what it counts, of
    one of its figures, of what it breaks them down by, of the thing a row is of."""
    yield from spec.rows_in
    yield from things_asked([*spec.filters, *spec.measures, *spec.dimensions])
    for m in spec.measures:
        yield from m.rows_in
    for d in spec.dimensions:
        if d.rows_in is not None:
            yield d.rows_in


def unnamed(snapshot: KnowledgeSnapshot, spec, c: Condition) -> Condition:
    """A condition as one that names no relation, where the plan reads such a one by the relation
    it names, of the rows some figure counts: of the same column however it is written (in_spec)."""
    asked = [one for one in (spec, getattr(spec, "over", None)) if one is not None]
    counted = {rows for one in asked for rows, _ in _figures(snapshot, one)}
    bare = c.model_copy(update={"via": []})
    same = c.via and any(_read_by(snapshot, rows, bare) == tuple(c.via) for rows in counted)
    return bare if same else c


def in_spec(snapshot, spec) -> str | None:
    """The column a question requires to equal two values: by two of its conditions, by two
    of a figure's own (its conditions, and its metric's), or by one of the question's and
    one of a figure's. No row meets it;
    refused before the compiler writes SQL (the plan's I17 then holds of what it
    writes itself). It is one column too where one of them names the relation it is read by and
    another leaves it to the plan, which follows that one (2026-12-26: an internal error).
    The rows of another table it asks about are read alike, by their own conditions and those of
    the figures they come to (rows_in.having.figures), and beside no other rows' (2026-12-27: an
    internal error too)."""
    numeric = numeric_columns(snapshot)
    known = {(t.id, c.name): c for t in snapshot.tables for c in t.columns}

    def equal(conditions: Iterable[Condition], rows: str):
        return _asked_equal(conditions, partial(_read_by, snapshot, rows), numeric, known)

    figures = [*_figures(snapshot, spec)]
    # Only conditions every kept row holds: two values under an any_of are alternatives.
    asked = {rows: equal(_every(spec.filters), rows) for rows, _ in figures}
    for of_all in asked.values():
        for (table, column, _way), values in of_all.items():
            if len(values) > 1:
                return f"{table}.{column}"
    for rows, own in figures:
        of_all = asked[rows]
        for key, values in equal(own, rows).items():
            if len(values) > 1 or (key in of_all and not values <= of_all[key]):
                return f"{key[0]}.{key[1]}"
    for there in _elsewhere(spec):
        kept = equal(_every([*there.filters, *there.kept]), there.table)
        made = there.having.figures if there.having is not None else []
        for own_there in (kept, *(equal(_every(f.filters), there.table) for f in made)):
            for key, values in own_there.items():
                if len(values) > 1 or (key in kept and not values <= kept[key]):
                    return f"{key[0]}.{key[1]}"
    # Inner rows obey their own conditions before the outer query counts them.
    # Check that scope independently; equal column names at different levels do not mix.
    inner = getattr(spec, "over", None)
    return in_spec(snapshot, inner) if inner is not None else None
