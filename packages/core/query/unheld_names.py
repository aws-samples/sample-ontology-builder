"""A name a condition compares a text column with that none of the column's values is: the condition
meets no row, and the answer's nothing is how the name was written, not what the data holds. A
greenhouse its nursery calls "Birch 2" is asked for as "house 2", 2번 온실 or 2号室; written as the
question says it, nothing was ever planted there, and 0 reads like any other figure.

Looked for only where an answer says nothing (no row, or a figure empty or 0 in every row): a
question that found something asks the data no more than before. Of the conditions its writer wrote,
never one the code added to them (a project's default filter, a concept a person defined):

- those every row counted must meet, and an any_of of names, which is told of where none of them is
  held; never a none_of, a != or a not in, which no name absent takes a row from;
- whether a column holds a name is read off the knowledge where that lists the whole of it
  (value_probe.listed_whole), else by one bounded query a column, which reads the names nearest to
  it as well. Both through the rules of the person asking: a name only rows they may not see hold is
  one the data they see has not.

The writer is told once, with the names the column does hold (`sent_back`): it writes the one the
question means as it is stored, asks which is meant, or keeps the condition where the question names
a thing that is not there. The 0 of such a one is right, and the answer says why (`said`). A name as
it is stored often says what the condition beside it said (house 2, and the site Birch): one left
out for that is put back (`with_the_rest`), as what was to be written again was the name alone."""

import logging
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from core.analysis.profile import ident, literal
from core.knowledge.identifiers import canonical_tables
from core.knowledge.json_columns import read_expr
from core.knowledge.labels import labelled, table_label
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.notes import Note, note
from core.query.spec import Condition, ConditionTree, QuerySpec, column_leaves, required
from core.query.stored_values import PAD, _text
from core.query.value_probe import PROBE_BYTES, listed_whole
from core.query.words import by_pattern, contained_term, is_word_of
from core.sqltree import render

log = logging.getLogger(__name__)

# The conditions a name is looked for in: what they compare is a value of the column.
_NAMING = frozenset({"=", "in", "like"})
# The columns of one answer looked at, at most: each may be a query.
COLUMNS = 3
# The values of a column read, at most, the nearest to the name first.
READ = 200
# Those the writer is told of, and those the answer names (only what shares a word or a number).
TOLD = 24
SAID = 5
# The words and the numbers of a name.
_PARTS = re.compile(r"\d+|[^\W\d_]+")


@dataclass(frozen=True)
class Unheld:
    """A name (`written`, any of several) `table`'s `column` holds nowhere, and the values it does
    hold, the nearest first: `near` of them share the most of its words and numbers, and it holds
    others than those listed where `more`."""

    table: str
    column: str
    written: tuple[str, ...]
    stored: tuple[str, ...]
    near: int
    more: bool


def unheld(
    snapshot: KnowledgeSnapshot,
    authored: QuerySpec,
    spec: QuerySpec,
    run_sql: Callable[..., Any] | None,
) -> list[Unheld]:
    """The names `authored`'s own conditions, still those of the `spec` that ran, compare a column
    with that it holds nowhere (module docstring)."""
    ran = {_key(c) for one in _named(spec) for c in one}
    tables = {t.id: t for t in snapshot.tables}
    found: dict[tuple[Any, ...], Unheld | None] = {}
    missing: list[Unheld] = []
    for one in _named(authored):
        if any(_key(c) not in ran for c in one):
            continue  # the code read it otherwise: as the values it matched, as another table's
        there: list[Unheld] = []
        for c in one:
            table = tables.get(c.table)
            column = next((x for x in table.columns if x.name == c.column), None) if table else None
            if table is None or column is None or not _text(column):
                break
            if _key(c) not in found:
                if len(found) == COLUMNS:
                    break
                found[_key(c)] = _absent(snapshot, table, column, c, run_sql)
            if (absent := found[_key(c)]) is None:
                break
            there.append(absent)
        else:
            missing += [u for u in there if u not in missing]
    return missing


def sent_back(snapshot: KnowledgeSnapshot, missing: Sequence[Unheld]) -> str:
    """What the writer of the query is told of them; "" of none."""
    if not missing:
        return ""
    each = []
    for u in missing:
        held = ", ".join(f"'{v}'" for v in u.stored[:TOLD])
        others = " 등" if u.more or len(u.stored) > TOLD else ""
        each.append(
            f"- {u.table}.{u.column}: {', '.join(repr(v) for v in u.written)}은(는) 저장된 적이 "
            f"없는 값입니다. 저장된 값: {held}{others}"
        )
    return _TOLD.format(each="\n".join(each))


def said(snapshot: KnowledgeSnapshot, missing: Sequence[Unheld]) -> list[Note]:
    """What an answer says of them: why no row met the condition, and the stored values that share
    a word or a number with the name."""
    notes = []
    for u in missing:
        params = {
            "table": table_label(snapshot, u.table),
            "column": labelled(snapshot, u.table, u.column),
            "value": ", ".join(v.strip("%") for v in u.written),
        }
        near = u.stored[: min(u.near, SAID)]
        if near:
            params["values"] = ", ".join(near) + (", …" if u.near > SAID else "")
        notes.append(note("filter.value_unheld_near" if near else "filter.value_unheld", **params))
    return notes


def with_the_rest(
    snapshot: KnowledgeSnapshot, before: QuerySpec, again: QuerySpec, missing: Sequence[Unheld]
) -> QuerySpec:
    """`again`, what the writer of `before` gave when told of `missing`, with each condition that
    stood beside those names and is not in it put back where it was: the rows are those both keep,
    and the relationship it is read by is as it was selected. A column `again` holds to anything is
    its own to say; so are the conditions of figures that are not those of `before`, one by one."""
    was = canonical_tables(before, snapshot.table_aliases)
    now = canonical_tables(again, snapshot.table_aliases)
    names = {(u.table, u.column) for u in missing}

    def filled(
        old: Sequence[Condition | ConditionTree],
        new: Sequence[Condition | ConditionTree],
        beside: Sequence[Condition | ConditionTree] = (),
    ) -> list[Condition | ConditionTree]:
        held = {(c.table, c.column, *c.via) for c in column_leaves([*new, *beside])}
        left_out = [
            c
            for c in old
            if isinstance(c, Condition)
            and (c.table, c.column) not in names
            and (c.table, c.column, *c.via) not in held
        ]
        return [*new, *left_out]

    figures = [(m.metric, m.table, m.aggregation, m.column) for m in now.measures]
    if figures != [(m.metric, m.table, m.aggregation, m.column) for m in was.measures]:
        return again
    own = [f for m in now.measures for f in m.filters]
    measures = [
        m.model_copy(update={"filters": filled(one.filters, m.filters, now.filters)})
        for one, m in zip(was.measures, now.measures, strict=True)
    ]
    filters = filled(was.filters, now.filters, own)
    return now.model_copy(update={"filters": filters, "measures": measures})


_TOLD = (
    "결과가 비었거나 0인데, 조건에 적은 다음 값은 그 컬럼에 하나도 없어 맞는 행이 없습니다.\n"
    "{each}\n"
    "질문이나 앞의 답이 가리키는 것이 저장된 값 가운데 하나로 정해지면, 그 값을 저장된 글자 그대로 "
    "적어 다시 답하세요. 여럿 가운데 어느 것인지 정해지지 않으면 어느 것인지 되물으세요. 질문이 "
    "말하는 것이 저장된 값에 없으면 같은 스펙을 그대로 내세요. 이름이 비슷할 뿐 다른 대상인 값은 "
    "고르지 마세요."
)


def _key(c: Condition) -> tuple[Any, ...]:
    return (c.table, c.column, c.op, *_values(c))


def _values(c: Condition) -> tuple[str, ...]:
    values = c.value if isinstance(c.value, list) else [c.value]
    return tuple(v for v in values if v.strip())


def _named(spec: QuerySpec) -> Iterator[list[Condition]]:
    """The conditions of `spec` and its figures that compare a column with a name: each every row
    must meet, alone, and those of an any_of of names together."""
    for filters in [spec.filters, *(m.filters for m in spec.measures)]:
        for c in required(filters):
            if _names(c):
                yield [c]
        for tree in _any_of(filters):
            leaves = [c for c in tree.any_of if isinstance(c, Condition) and _names(c)]
            if len(leaves) == len(tree.any_of):
                yield leaves


def _names(c: Condition) -> bool:
    return bool(
        c.op in _NAMING and _values(c) and not (c.code_set or c.reading or c.defined is not None)
    )


def _any_of(filters: Sequence[Condition | ConditionTree]) -> Iterator[ConditionTree]:
    for c in filters:
        if isinstance(c, ConditionTree):
            if c.any_of:
                yield c
            yield from _any_of(c.all_of)


def _meets(c: Condition, value: str) -> bool:
    """Whether a stored `value` meets the condition, as its SQL compares them (stored_values,
    plan.lower_values)."""
    if c.op != "like":
        return value.rstrip(PAD) in {v.rstrip(PAD) for v in _values(c)}
    [pattern] = _values(c)[:1]
    term = contained_term(pattern)
    if term is not None and by_pattern(term):
        return is_word_of(term, value)
    return _like(pattern, value)


def _like(pattern: str, value: str) -> bool:
    """SQL's LIKE of lower-cased texts: % any run of characters, _ any one."""
    each = {"%": ".*", "_": "."}
    shape = "".join(each.get(x) or re.escape(x) for x in pattern.lower())
    return re.fullmatch(shape, value.lower(), re.DOTALL) is not None


def _absent(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    column: ColumnKnowledge,
    c: Condition,
    run_sql: Callable[..., Any] | None,
) -> Unheld | None:
    """`c`'s name where the column holds it nowhere; None where it does, or none can tell."""
    if any(_meets(c, v) for v in column.values):
        return None
    if listed_whole(table, column.name):
        values, more = list(column.values), False
    else:
        read = _read(snapshot, table, column, c, run_sql)
        if read is None:
            return None
        values, more = read
        if any(_meets(c, v) for v in values):
            return None
        if more and c.op == "like" and all(_like(_values(c)[0], v) for v in values):
            return None  # its letters are in more values than were read: one may hold it as a word
    shared = {v: sum(is_word_of(p, v) for p in _parts(c)) for v in values if v.strip()}
    if not shared:
        return None  # a column of no value at all is empty for another reason
    most = max(shared.values())
    ranked = sorted(shared, key=lambda v: (-shared[v], len(v), v))
    near = sum(1 for n in shared.values() if n == most) if most else 0
    return Unheld(table.id, column.name, _values(c), tuple(ranked), near, more)


def _parts(c: Condition) -> list[str]:
    """The words and the numbers of the name, each once."""
    return list(dict.fromkeys(p for v in _values(c) for p in _PARTS.findall(v.lower())))


def _read(
    snapshot: KnowledgeSnapshot,
    table: TableKnowledge,
    column: ColumnKnowledge,
    c: Condition,
    run_sql: Callable[..., Any] | None,
) -> tuple[list[str], bool] | None:
    """The column's values, those that may meet the condition first and those that share a part of
    its name next, and whether it holds more; None where they are not read."""
    from core.query.row_policy import protect_row_policies
    from core.query.scan_estimate import upper_bound

    if run_sql is None:
        return None
    text = f"CAST({render(read_expr(table, column.name, None))} AS VARCHAR)"
    names = _values(c)
    if c.op == "like":
        meets = f'LOWER("v") LIKE LOWER({literal(names[0])})'
    else:
        padded = ", ".join(literal(v.rstrip(PAD)) for v in names)
        meets = f'RTRIM("v") IN ({padded})'
    shares = " OR ".join(f'LOWER("v") LIKE {literal(f"%{p}%")}' for p in _parts(c)) or "FALSE"
    sql = (
        f'SELECT "v" FROM (SELECT DISTINCT {text} AS "v" '
        f'FROM {ident(table.database)}.{ident(table.name)} WHERE {text} IS NOT NULL) AS "d" '
        f'ORDER BY CASE WHEN {meets} THEN 0 WHEN {shares} THEN 1 ELSE 2 END, "v" LIMIT {READ + 1}'
    )
    try:
        sql = protect_row_policies(snapshot, sql)
        bound = upper_bound(snapshot, sql)
        if bound is None or bound > PROBE_BYTES:
            return None
        rows = run_sql(table.id, sql).rows
    except Exception:  # read when it can be, never required
        log.warning("filter.value_unread")
        return None
    return [str(r[0]) for r in rows[:READ]], len(rows) > READ
