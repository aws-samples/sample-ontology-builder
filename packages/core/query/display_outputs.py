"""A plain grouped key used again as an ordering measure can stay internal.

The projection is permitted only for a complete, unambiguous positive list of the
other displayed outputs. Keep the authored QuerySpec for follow-ups and the engine's
ordering for SQL reuse. Unknown output shapes retain their original presentation.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from core.query.column_schema import project_schema
from core.query.exact_numbers import at_double_digits, double_digits
from core.query.spec import QuerySpec
from core.query.words import bounded

if TYPE_CHECKING:
    from core.query.answer import Answer


def _ordering_column(spec: QuerySpec, columns: list[str]) -> int | None:
    """The only undeclared output, when it is a duplicate of a plain grouping key."""
    if not spec.outputs or not (spec.sort or spec.top) or not spec.measures:
        return None
    labels = [d.label for d in spec.dimensions] + [m.label for m in spec.measures]
    if labels != columns or len({name.strip().casefold() for name in labels}) != len(labels):
        return None
    if any(not name.strip() for name in labels):
        return None
    # An unknown, unresolved or non-scalar request is not an exhaustive declaration.
    wanted = {o.column for o in spec.outputs}
    if len(wanted) != len(spec.outputs) or any(
        o.form != "value" or o.needs or not o.asked.strip() or o.column not in labels
        for o in spec.outputs
    ):
        return None
    extra = [i for i, m in enumerate(spec.measures) if m.label not in wanted]
    if len(extra) != 1 or len(wanted) + 1 != len(labels):
        return None
    index = extra[0]
    if index not in spec.ordering_measures:
        return None
    measure = spec.measures[index]
    if measure.aggregation not in {"min", "max"} or not measure.table or not measure.column:
        return None
    if measure.model_dump(
        exclude_defaults=True, exclude={"label", "table", "column", "aggregation"}
    ):
        return None
    # A drill across populations can supply a group without supplying any rows
    # to this aggregate. Only group keys of the same row population are duplicates.
    if (
        spec.windows
        or spec.period
        or spec.period_relative
        or spec.combined
        or any(
            m.table != measure.table
            or m.metric
            or m.window
            or m.period_shift
            or m.divide_by
            or m.gap
            or m.between
            for m in spec.measures
        )
        or any(d.table != measure.table for d in spec.dimensions)
    ):
        return None
    equivalent = any(
        (d.table, d.column) == (measure.table, measure.column)
        and not d.model_dump(exclude_defaults=True, exclude={"label", "table", "column"})
        for d in spec.dimensions
    )
    return len(spec.dimensions) + index if equivalent else None


def _visible_sql(sql: str, names: list[str], keep: list[int]) -> exp.Select | None:
    """Preserve the already selected page and its exact order. SQL names here are the
    plan's emitted fields (d0, m0, …), never arbitrary user labels or cell values."""
    try:
        query = sqlglot.parse_one(sql, read="trino")
    except SqlglotError:
        return None
    if not isinstance(query, exp.Select):
        return None
    order = query.args.get("order")
    star = len(query.expressions) == 1 and isinstance(query.expressions[0], exp.Star)
    described = query
    if star:
        # Lowering can re-order a selected page with SELECT * FROM (one named projection).
        source = query.args.get("from_")
        if not source or not isinstance(source.this, exp.Subquery) or query.args.get("joins"):
            return None
        described = source.this.this
        if not isinstance(described, exp.Select) or source.this.alias_column_names:
            return None
    head = described.named_selects
    if head[: len(names)] != names or len(head) != len(set(head)) or "*" in head or not order:
        return None
    base = "displayed"
    keys = []
    for key in order.expressions:
        # (A figure ordered by at the digits a double holds is ordered so here too.)
        value = at_double_digits(key.this) or key.this
        written = [] if star else [x.unalias() for x in described.expressions]
        if value is not key.this and value in written:
            name = head[written.index(value)]
        elif isinstance(value, exp.Column) and value.name in head:
            # Sorting on a rounded outer output can differ from its unrounded input.
            i = head.index(value.name)
            select = described.expressions[i]
            if isinstance(select, exp.Alias):
                select = select.this
            if value.table and not star and (not isinstance(select, exp.Column) or select != value):
                return None
            name = value.name
        elif isinstance(value, exp.Literal) and value.is_int and 0 < int(value.this) <= len(head):
            name = head[int(value.this) - 1]
        else:
            return None
        moved = key.copy()
        own = exp.column(name, table=base, quoted=True)
        moved.set("this", own if value is key.this else double_digits(own))
        keys.append(moved)
    # Move only this outer ORDER/LIMIT/OFFSET across the scalar projection so a
    # reference rerun and screen-cap removal still see the same explicit page. Inner
    # top-N and its tie breakers stay put; rows are never picked again by display labels.
    limit, offset = query.args.get("limit"), query.args.get("offset")
    query.set("order", None)
    query.set("limit", None)
    query.set("offset", None)
    shown = (
        exp.select(*(exp.column(names[i], table=base, quoted=True) for i in keep))
        .from_(query.subquery(base))
        .order_by(*keys)
    )
    shown.set("limit", limit)
    shown.set("offset", offset)
    return shown


_HIDE_BEFORE = re.compile(
    r"\b(?:do not|don['\u2019]t|never)\s+(?:show|include|return|display|list|output)"
    r"|\b(?:omit|hide|exclude|without (?:showing|displaying|returning))"
    r"|\b(?:only\s+)?(?:for|to)\s+(?:sorting|ordering|sort|order)\s+(?:use|by)",
    re.I,
)
_EXAMPLE_CLAUSE = re.compile(r"^\s*(?:for example|(?:the )?example|예시|예를 들어|例えば)", re.I)
_SORT = re.compile(
    r"\b(?:order(?:ed)?|sort(?:ed)?|rank(?:ed)?)\s+(?:only\s+)?by\s+(?:the\s+)?$", re.I
)
_HIDE_AFTER = re.compile(
    r"^\s*(?:(?:은|는|을|를)?\s*(?:표시|출력|포함)하지\s*(?:말|마)|(?:은|는|을|를)?\s*정렬에만"
    r"|(?:は|を)?\s*(?:表示|出力)しない|(?:は|を)?\s*並べ替え(?:のみに|にだけ))",
    re.I,
)


def _separately_requested(label: str, words: Sequence[str]) -> bool:
    # The latest explicit presentation instruction about the label governs. A
    # mention naming the key used for sorting asks only for its effect on the rows.
    target = re.compile(re.escape(label), re.I)
    for text in reversed(words):
        for clause in reversed(re.split(r"[.!?。;\n]+|,\s*(?:but|then)\s+|\bbut\b", text)):
            if _EXAMPLE_CLAUSE.match(clause):
                continue
            for hit in reversed(list(target.finditer(clause))):
                before, after = clause[: hit.start()], clause[hit.end() :]
                explicit_show = bool(
                    re.match(
                        r"^(?:은|는|을|를)?\s*(?:표시|보여|출력)|^(?:は|を|も)?\s*(?:表示|出力)",
                        after,
                    )
                )
                negative_tail = bool(_HIDE_AFTER.match(after))
                if bounded(label) and (
                    (before and before[-1].isalnum())
                    or (after and after[0].isalnum() and not (explicit_show or negative_tail))
                ):
                    continue
                if negative_tail or any(
                    re.fullmatch(
                        r"\s*(?:the\s+|a\s+|its\s+|column\s+|field\s+)*", before[m.end() :], re.I
                    )
                    for m in _HIDE_BEFORE.finditer(before)
                ):
                    return False
                if _SORT.search(before) or re.match(
                    r"^\s+(?:only (?:for|to) (?:sort|order)|for (?:sorting|ordering) only)",
                    after,
                    re.I,
                ):
                    continue
                return True
    return False


def _declared_order(spec: QuerySpec, columns: list[str]) -> list[int] | None:
    """Only a complete one-to-one declaration can change presentation order."""
    labels = [o.column for o in spec.outputs]
    if (
        labels == columns
        or len(labels) != len(columns)
        or set(labels) != set(columns)
        or len({label.strip().casefold() for label in labels}) != len(labels)
        or any(o.needs or not o.column.strip() or not o.asked.strip() for o in spec.outputs)
        or columns != [d.label for d in spec.dimensions] + [m.label for m in spec.measures]
    ):
        return None
    return [columns.index(label) for label in labels]


def _ordered_sql(sql: str, names: list[str], keep: list[int]) -> exp.Select | None:
    """Permute a final projection only. Preserve paging and all inner ordinals."""
    try:
        query = sqlglot.parse_one(sql, read="trino")
    except SqlglotError:
        return None
    if not isinstance(query, exp.Select) or query.args.get("distinct"):
        return None
    fields = query.expressions
    if len(fields) == 1 and isinstance(fields[0], exp.Star) and not any(fields[0].args.values()):
        source = query.args.get("from_")
        if not source or not isinstance(source.this, exp.Subquery) or query.args.get("joins"):
            return None
        inner = source.this.this
        if not isinstance(inner, exp.Select) or source.this.alias_column_names:
            return None
        if inner.named_selects != names or len(inner.expressions) != len(names):
            return None
        fields = [exp.column(name, quoted=True) for name in names]
    elif query.named_selects != names or len(fields) != len(names):
        return None
    group = query.args.get("group")
    order = query.args.get("order")
    if group and any(v for k, v in group.args.items() if k != "expressions"):
        return None
    keys = list(group.expressions) if group else []
    if order:
        keys.extend(key.this for key in order.expressions)
    for value in keys:
        if isinstance(value, exp.Literal):
            if not value.is_int or not 1 <= int(value.this) <= len(names):
                return None
            if int(value.this) - 1 not in keep:
                return None
            value.replace(exp.Literal.number(keep.index(int(value.this) - 1) + 1))
    query.set("expressions", [fields[i] for i in keep])
    return query


def requested(answer: Answer, words: Sequence[str] = ()) -> Answer:
    if (
        answer.engine != "queryspec"
        or answer.status != "answered"
        or not answer.sql
        or answer.spec is None
    ):
        return answer
    spec = answer.spec
    omitted = _ordering_column(spec, answer.columns)
    order = _declared_order(spec, answer.columns) if omitted is None else None
    if omitted is None and order is None:
        return answer
    # Even an incomplete model reading cannot suppress a separately named result.
    # Read only user-authored words here; a label proposing a sort on its own is no request.
    if omitted is not None and _separately_requested(
        answer.columns[omitted], words or (answer.question,)
    ):
        return answer
    schema = answer.column_schema
    roles = ["dimension"] * len(spec.dimensions) + ["measure"] * len(spec.measures)
    width = len(roles)
    if schema is None or [c.role for c in schema.columns] != roles:
        return answer
    if any(len(r) != width for r in answer.rows) or any(
        v and len(v) != width for v in (answer.column_types, answer.column_readings)
    ):
        return answer
    keep = order or [i for i in range(width) if i != omitted]
    names = [f"d{i}" for i in range(len(spec.dimensions))] + [
        f"m{i}" for i in range(len(spec.measures))
    ]
    if order:
        sql = _ordered_sql(answer.sql, names, order)
        if sql is None and spec.compare:
            # The compiler can append the number of groups with an unknown
            # comparison. Keep that final slot out of the visible permutation.
            from core.query.plan.lower_relations import COMPARED_UNKNOWN

            sql = _ordered_sql(answer.sql, [*names, COMPARED_UNKNOWN], [*order, width])
    else:
        sql = _visible_sql(answer.sql, names, keep)
    if sql is None:
        return answer
    update = {
        "columns": [answer.columns[i] for i in keep],
        "column_types": [answer.column_types[i] for i in keep] if answer.column_types else [],
        "column_readings": [answer.column_readings[i] for i in keep]
        if answer.column_readings
        else [],
        "rows": [[r[i] for i in keep] for r in answer.rows],
        "column_schema": project_schema(schema, keep),
        "sql": sql.sql(dialect="trino"),
        "sql_pretty": sql.sql(dialect="trino", pretty=True),
    }
    if answer.read and answer.read.ratios:
        update["read"] = answer.read.model_copy(
            update={
                "ratios": [
                    r.model_copy(update={"position": keep.index(r.position)})
                    if r.position in keep
                    else r
                    for r in answer.read.ratios
                    if r.position is None or r.position in keep
                ]
            }
        )
    return answer.model_copy(update=update)
