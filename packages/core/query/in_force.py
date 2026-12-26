"""From which day on a document counts rows as it says, where it says nothing of those before
(query/held.Since: "this holds for every visit made from 1 May 2031"). How the rows before that
day are counted is nobody's word yet, and it is never filled in:

- a question that reads none of them is answered as the document says. One whose period, or a
  condition of it, begins on that day or later by the same date reads none by its own words, and
  nothing is asked of the data;
- of any other they are counted first, on the rows each figure made of the definition is read on
  (`_counting`): the question's conditions and period and the figure's own, compiled as the answer
  was, with the row rules any answer reads through. The query is stopped past what the answer
  read; where they cannot be counted, nothing is asked;
- where there are some, the person is asked once how they are counted, in the reader's language
  (`asked_before`): left out, the same way, or otherwise, in their own words. The code asks and
  the code reads the reply (Clarification kind "value"): no model call. SQL written by a model,
  or by Ontop, does not say which definition it computes: of its rows it is only said
  (in_force_sql).

The reply is the conversation's term of that day (`word_of`), or the project's where the person
had it kept, and holds for every definition its document counts from that day by that date,
whichever of them was asked about (`with_told`, held.held_in): left out, the day is a condition of
the definition from then on (`only_from`); the same way, it is computed as it is, and the day in
its words is no condition of a SQL written by them (`to_hold`); said otherwise, the definition is
shown in its words, for the writer to write with theirs.
"""

import logging
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from core.knowledge.days import day_of
from core.knowledge.json_columns import field_column, field_of, with_field_columns
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.query.asked_words import _SAID, asked
from core.query.held import (
    HeldDefinition,
    Since,
    definition_of,
    held_id,
    held_in,
    is_document,
    is_session,
    split_tag,
)
from core.query.notes import Note
from core.query.open_classes import _documents
from core.query.plan.held import _walk, referenced
from core.query.spec import (
    Case,
    CaseBranch,
    Clarification,
    ColumnRef,
    Condition,
    ConditionTree,
    Expression,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    Option,
    QuerySpec,
)

log = logging.getLogger(__name__)

# The figures of an answer whose rows before one day are counted, at most.
FIGURES_COUNTED = 3
# What a person may say of the rows before the day by picking it (asked_words): that they are left
# out, and that they are counted the same way.
_LEFT_OUT, _THE_SAME = "before_day_out", "before_day_same"
# A condition that keeps no day before the first it names.
_BEGINS = (">", ">=", "=", "in", "between")
# What of a question says which rows it reads; what it is shown by says nothing of them. Days
# still to be found (`period_relative`) are refused by the compiler, and nothing is asked.
_ROWS = ("filters", "period", "period_relative", "windows", "rows_in", "during", "near")


def only_from(d: HeldDefinition) -> HeldDefinition:
    """`d` counting none of the rows before the day its document counts from, nor one that has no
    date to tell it by."""
    assert d.since is not None
    kept = d.since.rows

    def so(when: Condition | ConditionTree) -> ConditionTree:
        each = when.all_of if isinstance(when, ConditionTree) and when.all_of else [when]
        return ConditionTree(all_of=[*each, kept])

    update: dict[str, Any] = {"since": None}
    if d.measures:
        update["measures"] = [
            m if m.derive is not None else m.model_copy(update={"filters": [*m.filters, kept]})
            for m in d.measures
        ]
    elif d.labels is not None:
        each = [LabelBranch(label=b.label, when=so(b.when)) for b in d.labels.branches]
        if d.labels.otherwise is not None:  # all the others are those of that day on
            each.append(LabelBranch(label=d.labels.otherwise, when=kept))
        update["labels"] = Labels(branches=each)
    elif d.figure is not None:
        update["figure"] = Expression(case=Case(branches=[CaseBranch(when=kept, then=d.figure)]))
    elif d.condition is not None:
        update["condition"] = so(d.condition)
    return d.model_copy(update=update)


# What an answer needs of the rows before the day: the question back.


def rows_before(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec | None,
    sql: str,
    run_sql: Callable[..., Any] | None,
    scanned: int = 0,
    today_is: date | None = None,
) -> tuple[Clarification | None, list[Note]]:
    """What an answer needs of the rows it reads from before the day a definition is counted
    from (module doc): the question back of one computed by `spec`, or what one of `sql`
    written otherwise says of them. `scanned`: the bytes the answer read."""
    from core.query.in_force_sql import said_before

    if spec is None:
        return None, said_before(snapshot, sql, run_sql, scanned)
    return asked_before(snapshot, spec, run_sql, scanned, today_is), []


def asked_before(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec | None,
    run_sql: Callable[..., Any] | None,
    scanned: int = 0,
    today_is: date | None = None,
) -> Clarification | None:
    """The question back of an answer computed by `spec` that reads rows from before the day a
    definition of it is counted from (module doc); None where it reads none, or none can be
    counted. `scanned`: the bytes the answer read."""
    if spec is None or run_sql is None:
        return None
    held = held_in(snapshot)
    dated: dict[str, list[HeldDefinition]] = {}
    for d in (held[i] for i in referenced(spec) if i in held):
        if d.since is not None:
            dated.setdefault(d.since.rows.model_dump_json(), []).append(d)
    for those in dated.values():
        found = _counted(snapshot, spec, those, run_sql, scanned, today_is)
        if found is not None:
            d, rows, of = found
            return _asking(snapshot, held.get(definition_of(d.id), d), d.since, rows, of)
    return None


def _counted(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    those: Sequence[HeldDefinition],
    run_sql: Callable[..., Any],
    scanned: int,
    today_is: date | None,
) -> tuple[HeldDefinition, int, int] | None:
    """The definition of `those`, all counted from one day on, whose figure reads the most rows
    from before it, with how many, of how many rows it reads."""
    from core.query.plan import answer_rows, compile_plan
    from core.query.row_policy import certified_sql

    level = _of_rows(spec)
    figures = [(d, m) for d in those for m in _read_for(level, d)]
    figures = [x for i, x in enumerate(figures) if x[1] not in [m for _, m in figures[:i]]]
    since = those[0].since
    assert since is not None
    if _all_from(level, since, [m for _, m in figures]):
        return None
    counted = figures[:FIGURES_COUNTED]
    limit = {"max_scanned_bytes": scanned} if scanned else {}
    try:
        compiled = compile_plan(
            with_field_columns(snapshot),
            _counting(level, spec.combined, [m for _, m in counted], since),
            today_is=today_is,
        )
        table = compiled.base_table
        sql = certified_sql(snapshot, compiled.sql, table)
        checked = [compiled.checked_sql] if compiled.checked_sql else []
        [row], _ = answer_rows(compiled, run_sql(table, sql, *checked, **limit).rows)
        numbers = [int(Decimal(str(n))) for n in row]
    except Exception as error:  # what cannot be counted is not said, nor is the answer lost
        log.info("in_force.uncounted %s", type(error).__name__)
        return None
    each = zip(counted, numbers[::2], numbers[1::2], strict=True)
    most = max(each, key=lambda found: found[1])
    (d, _), rows, of = most
    return (d, rows, of) if rows else None


def _of_rows(spec: QuerySpec) -> QuerySpec | InnerQuery:
    """The query of a question that reads the tables' rows: itself, or the one inside it, of the
    question's days where it says none of its own."""
    if (inner := spec.over) is None:
        return spec
    return inner.model_copy(update={"period": inner.period or spec.period})


def _refers(part: BaseModel) -> set[str]:
    """The definitions held that parts of a spec were written from, by id."""

    def tags() -> Iterator[str | None]:
        for _, m in _walk(part):
            yield getattr(m, "held", None)
            yield getattr(getattr(m, "narrowed", None), "tag", None)

    return {split_tag(tag)[0] for tag in tags() if tag}


def _read_for(level: QuerySpec | InnerQuery, d: HeldDefinition) -> list[Measure]:
    """How many rows each figure of a query made of `d` is read on: where `d` keeps the rows of
    the query, or divides them, every figure's; else its own, each a number of `d` is computed
    of among them, said as `d`'s or not. Of a list of rows, how many `d`'s table has."""
    kept = d.id in _refers(level.model_copy(update={"measures": []}))
    at = [i for i, m in enumerate(level.measures) if kept or d.id in _refers(m)]
    for i in at:  # those one is computed of after it, and theirs
        derive = level.measures[i].derive
        at += [x for x in (derive.reads() if derive is not None else ()) if x not in at]
    of = [m for m in map(level.measures.__getitem__, at) if m.derive is None]
    return [_rows_of(m, d) for m in of] or [Measure(aggregation="count", table=d.table, label="n")]


def _rows_of(m: Measure, d: HeldDefinition) -> Measure:
    said = {name: getattr(m, name) for name in ("filters", "rows_in", "window", "period_shift")}
    return Measure(aggregation="count", table=m.table or d.table, label="n", **said)


def _counting(
    level: QuerySpec | InnerQuery, combined: list[str], figures: Sequence[Measure], since: Since
) -> QuerySpec:
    """The rows of each figure from before the day, then all of them, as a question of its own of
    the rows a query reads, those of `combined` tables with the rest of their family."""
    rows = {name: getattr(level, name) for name in _ROWS if name in type(level).model_fields}
    earlier = [m.model_copy(update={"filters": [*m.filters, since.before]}) for m in figures]
    each = [m for pair in zip(earlier, figures, strict=True) for m in pair]
    return QuerySpec(answerable=True, measures=each, combined=combined, **rows)


def _all_from(level: QuerySpec | InnerQuery, since: Since, figures: Sequence[Measure]) -> bool:
    """Whether a question's own words leave out every row from before the day: its period, or a
    condition of it, begins then or later by the very date that tells them."""
    day = day_of(str(since.rows.value))
    if day is None or any(m.period_shift is not None for m in figures):
        return False

    def of_that_date(x: Condition | ColumnRef) -> bool:
        return (x.table, x.column, x.via) == (since.rows.table, since.rows.column, since.rows.via)

    def from_then(c: Condition | ConditionTree) -> bool:
        if not isinstance(c, Condition) or c.op not in _BEGINS or not of_that_date(c):
            return False
        each = [day_of(v) for v in ([c.value] if isinstance(c.value, str) else c.value)]
        return bool(each) and all(d is not None and d >= day for d in each)

    period = level.period
    if period is not None and period.column is not None and of_that_date(period.column):
        return period.start >= day
    return any(map(from_then, level.filters))


def word_of(name: str, day: str) -> str:
    """The word the rows before a day are asked by, and the reply is kept under."""
    return f"{name} < {day}"


def said_of(snapshot: KnowledgeSnapshot, since: Since) -> dict[str, str]:
    """The date that tells the rows, as it is called, and the day."""
    at = since.rows
    table = next((t for t in snapshot.tables if t.id == at.table), None)
    columns = table.columns if table is not None else []
    column = next((c for c in columns if c.name == at.column), None)
    if column is None and table is not None and (field := field_of(table, at.column)) is not None:
        column = field_column(*field)
    name = (column.label or column.name) if column is not None else at.column
    return {"name": name, "day": str(at.value)}


def _asking(
    snapshot: KnowledgeSnapshot, d: HeldDefinition, since: Since | None, rows: int, of: int
) -> Clarification:
    assert since is not None
    said = said_of(snapshot, since)
    counts = {"rows": f"{rows:,}", "of": f"{of:,}"}
    return Clarification(
        kind="value",
        term=word_of(**said),
        question=asked(
            "before_day", options="", word=d.term, quote=since.says.strip(), **counts, **said
        ),
        options=[
            Option(
                label=asked(way, options="", **said),
                description=asked(f"{way}_described", options="", **said),
                meaning=asked(f"{way}_meant", options="", **said),
            )
            for way in (_LEFT_OUT, _THE_SAME)
        ],
        documents=_documents(snapshot, d),
    )


# What the person said of them, from then on.


def with_told(d: HeldDefinition, snapshot: KnowledgeSnapshot) -> HeldDefinition:
    """`d` with the rows before the day its document counts from counted as the person said they
    are (module doc), in this conversation before one kept in the project, said as theirs
    (open_classes.told_notes)."""
    if d.since is None or (told := _replied(snapshot, d.since)) is None:
        return d
    said = said_of(snapshot, d.since)
    if _picked(_LEFT_OUT, told.meaning, said):
        found = only_from(d)
    elif _picked(_THE_SAME, told.meaning, said):
        found = d.model_copy(update={"since": None})
    else:
        return d.model_copy(update={"since": None, "whole": False})
    theirs = HeldDefinition(
        id=held_id(told.source, told.term),
        term=told.term,
        kind="condition",
        table=d.since.rows.table,
        condition=d.since.rows,
        words=told.meaning,
        whole=True,
    )
    found._told = (*d._told, theirs)
    return found


def _replied(snapshot: KnowledgeSnapshot, since: Since) -> TermKnowledge | None:
    """The person's reply to how the rows before a day are counted."""
    word = word_of(**said_of(snapshot, since))
    replies = [t for t in snapshot.terms if t.term == word and not is_document(t)]
    return min(replies, key=lambda t: not is_session(t), default=None)


def to_hold(snapshot: KnowledgeSnapshot, d: HeldDefinition, words: str) -> str:
    """What the `words` of a document's definition ask of a SQL written by them: they, with the
    day `d` is counted from left blank where their clause writes it, once the person said the rows
    before it are counted the same way. Of words the clause is not found in, the year of that day
    is left blank where they write it once: what else it may be of is not known."""
    from core.query.document_calculation import day_places

    if d.since is None or (told := _replied(snapshot, d.since)) is None:
        return words
    day = day_of(str(d.since.rows.value))
    if day is None or not _picked(_THE_SAME, told.meaning, said_of(snapshot, d.since)):
        return words
    clause = r"\s+".join(map(re.escape, d.since.says.split()))
    clauses = list(re.finditer(clause, words, re.IGNORECASE))
    places = [
        (m.start() + start, m.start() + end)
        for m in clauses
        for (start, end), said in day_places(m[0])
        if said == day
    ]
    if not clauses:
        years = [m.span() for m in re.finditer(rf"(?<!\d){day.year}(?!\d)", words)]
        places = years if len(years) == 1 else []
    for start, end in places:
        words = words[:start] + " " * (end - start) + words[end:]
    return words


def _picked(way: str, meaning: str, said: Mapping[str, str]) -> bool:
    """Whether a reply is what the person is offered to pick, in whichever language it was asked:
    what the pick means, or its label written out."""
    written = (text for kind in (way, f"{way}_meant") for text in _SAID[kind].values())
    return meaning.strip() in {text.format(**said) for text in written}
