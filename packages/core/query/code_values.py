"""A condition comparing a named code with a value nothing checked: refused before either
compiler writes it, with the column that holds the names.

A code or an identifier whose values another column names (an item's id, named by its
title: the table's `names`, the `names` of the table it joins to, or its code list's
label column) says nothing a person reads. A question names the thing in words, and a
spec that compares the code with a value guessed for that name compiles, runs and
answers with another thing's figures: a well-formed number, silently wrong.

A value is checked when the knowledge ties it to its name (the column's code list), when
a term of the project refers to it on that column, or when the question says it. A value
the column's sample holds says the code exists, not which named thing it is: it checks
nothing. Otherwise the condition is refused with its code (filter.value_unchecked),
naming the name column, and the spec is read again filtering by the name the question
says. A code whose code list may be cut (as long as a list is carried) is not refused by
it; a code no column names is left as it is: there is nothing better to filter by.

The name is the better filter only where filtering by it keeps every row the code counts
(keeps_every_row): its own table's, or a parent's reached by the code alone. A code list joined by
more than the code (per group, with a constant, on a day) or of coverage measured short loses the
rows it does not list: there the guessed code is kept and said (filter.value_unnamed), not traded
for a filter that silently counts less (a figure can come out far short).
"""

import re
from collections.abc import Iterator

from pydantic import BaseModel

from core.knowledge.assemble import MAX_DOMAIN_VALUES
from core.knowledge.model import CodeDomain, JoinKnowledge, KnowledgeSnapshot
from core.query.notes import Note, note
from core.query.spec import Condition, InnerQuery, Measure, QuerySpec

# What names one thing: equal to it, one of a list, or neither.
_NAMING = {"=", "!=", "in", "not in"}
# The models whose `filters` may be on any column a join reaches. Elsewhere (a rows_in,
# a funnel step, a window's anchor, a date picked, a period's rows) a condition is on its
# own table's columns: a name on another table cannot be filtered there.
_JOINED = (QuerySpec, InnerQuery, Measure)

SAID = (
    "조건 {table}.{column} {op} {values}: 이 값이 무엇의 코드인지 지식이 확인하지 "
    "못했습니다(코드 목록에도, 용어에도, 질문에도 없습니다). {column}이(가) 가리키는 것의 "
    "이름은 {name_table}의 {name_column}에 있습니다. 질문이 이름으로 말한 것이면 추측한 "
    "코드 대신 이름 컬럼(table {name_table}, column {name_column})을 그 이름으로 거르세요."
)


class ValueUnchecked(ValueError):
    """A named code compared with values the knowledge does not tie to a name."""

    code = "filter.value_unchecked"

    def __init__(self, condition: Condition, values: list[str], name: tuple[str, str]) -> None:
        self.params = {
            "table": condition.table,
            "column": condition.column,
            "op": condition.op,
            "values": ", ".join(repr(v) for v in values),
            "name_table": name[0],
            "name_column": name[1],
        }
        super().__init__(SAID.format(**self.params))


def _conditions(value: object, joined: bool = False) -> Iterator[tuple[Condition, bool]]:
    """Every condition of a spec, and whether it may be on a column a join reaches."""
    if isinstance(value, Condition):
        yield value, joined
    elif isinstance(value, BaseModel):
        for field in type(value).model_fields:
            inner = getattr(value, field)
            yield from _conditions(inner, isinstance(value, _JOINED) and field == "filters")
    elif isinstance(value, list):
        for inner in value:
            yield from _conditions(inner, joined)


def _name_column(
    snapshot: KnowledgeSnapshot, table_id: str, column: str, joined: bool
) -> tuple[str, str, bool] | None:
    """The (table, column) naming each value of the code, where the condition's place can
    filter by it, and whether filtering by it keeps every row (keeps_every_row); None: no
    column the knowledge holds names it."""
    tables = {t.id: t for t in snapshot.tables}
    table = tables[table_id]
    found = next(c for c in table.columns if c.name == column)
    from core.query.plan.resolve_fields import naming_domain

    # A code list that names no code (a row's own name over a non-key column) is none.
    domain = (
        next((d for d in snapshot.code_domains if d.id == found.code_domain), None)
        if naming_domain(snapshot, found.code_domain)
        else None
    )
    named: list[tuple[str, str | None, CodeDomain | None]] = [
        (table.id, table.names.get(column), None)
    ]
    if domain and (joined or domain.table == table.id):
        named.append((domain.table, domain.label_column, domain))
    if joined:
        named += [
            (join.parent_table, tables[join.parent_table].names.get(key), None)
            for join in sorted(snapshot.joins, key=lambda j: j.id)
            if join.child_table == table.id and join.parent_table in tables
            for child, key in join.pairs
            if child == column
        ]
    return next(
        (
            (where, name, keeps_every_row(snapshot, table_id, column, where, domain))
            for where, name, domain in named
            if name and where in tables and any(c.name == name for c in tables[where].columns)
        ),
        None,
    )


def named_code(snapshot: KnowledgeSnapshot, table_id: str, column: str) -> bool:
    """Whether another column the knowledge holds names each value of the column (a code
    or an identifier read by its name: the conditions this module checks)."""
    return _name_column(snapshot, table_id, column, True) is not None


def keeps_every_row(
    snapshot: KnowledgeSnapshot,
    table_id: str,
    column: str,
    name_table: str,
    domain: CodeDomain | None = None,
) -> bool:
    """Whether filtering a code by the name `name_table` holds keeps every row the code
    itself counts: its own table's name, or a parent's reached by the code alone, of no
    constant, on no day, N:1 and (where measured) found for every row. Any other join
    meets only the rows it lists: a row it does not is lost to the name, not to the code."""
    if name_table == table_id:
        return domain is None or not domain.conditions
    if domain is not None and domain.conditions:
        return False  # a code list of one group: the rows of the others are not in it
    joins = [
        j
        for j in snapshot.joins
        if j.child_table == table_id
        and j.parent_table == name_table
        and any(child == column for child, _ in j.pairs)
    ]
    return bool(joins) and all(_plain(j, column) for j in joins)


def _plain(join: JoinKnowledge, column: str) -> bool:
    return (
        len(join.pairs) == 1
        and join.pairs[0][0] == column
        and not join.parent_conditions
        and join.aligned_on is None
        and join.cardinality == "N:1"
        and (join.coverage is None or join.coverage >= 1.0)
    )


def _stated(value: str, words: str) -> bool:
    """The value said in the words as a whole: not part of a longer number or code."""
    pattern = rf"(?<![0-9A-Za-z_]){re.escape(value)}(?![0-9A-Za-z_])"
    return bool(value) and re.search(pattern, words, re.IGNORECASE) is not None


def _checked(
    snapshot: KnowledgeSnapshot, table_id: str, column: str, value: str, words: str
) -> bool:
    """Whether the knowledge, or the question, ties the value to what it names."""
    found = next(c for c in snapshot.table(table_id).columns if c.name == column)
    if value in found.value_labels:
        # The source names it (a context's code table or the catalog comment's list).
        return True
    domain = next((d for d in snapshot.code_domains if d.id == found.code_domain), None)
    if domain and (value in domain.values or len(domain.values) >= MAX_DOMAIN_VALUES):
        # In its code list, or a list that may be cut: not the knowledge's to refuse.
        return True
    termed = any(
        ref.table == table_id and ref.column == column and value in ref.values
        for term in snapshot.terms
        for ref in term.refers
    )
    return termed or _stated(value, words)


def unchecked_values(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str | None = None
) -> list[Note]:
    """ValueUnchecked for the first condition comparing a named code with a value
    nothing checked, where its name keeps every row; the notes of those kept, where the
    name would lose rows. `question`: the words asked, which check a value they say;
    none, only the knowledge does."""
    tables = {t.id: t for t in snapshot.tables}
    words = question or ""
    said: list[Note] = []
    # What the spec says about its words names no condition it reads.
    read = spec.model_copy(update={"used_terms": [], "assumed_terms": [], "clarify": None})
    for condition, joined in _conditions(read):
        table = tables.get(condition.table)
        if condition.op not in _NAMING or table is None:
            continue
        if not any(c.name == condition.column for c in table.columns):
            continue  # an unknown column: the compiler says so
        name = _name_column(snapshot, table.id, condition.column, joined)
        if name is None:
            continue
        values = condition.value if isinstance(condition.value, list) else [condition.value]
        # No value at all is the compiler's to refuse (filter.no_value).
        unchecked = [
            v for v in values if v and not _checked(snapshot, table.id, condition.column, v, words)
        ]
        if not unchecked:
            continue
        if name[2]:
            raise ValueUnchecked(condition, unchecked, (name[0], name[1]))
        kept = note(
            "filter.value_unnamed",
            table=condition.table,
            column=condition.column,
            values=", ".join(repr(v) for v in unchecked),
        )
        if kept not in said:
            said.append(kept)
    return said
