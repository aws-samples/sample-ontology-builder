"""What an answer says when the figure it counted has two definitions (knowledge/
definitions.py: two metrics counting one entity on two tables, measured apart): the other
one named, never its value, so no second query and no unmeasured cost; once a person has
decided which is the project's, nothing on that side, and on the other side which one the
project's is. A pair equal on every measured day, or not measured, says nothing.

Decided after the answer, whichever path gave it, from what it read: the QuerySpec's
metrics as its spec names them; for SQL Ontop or a model wrote, an output column that
counts the distinct values of a pair metric's column over that metric's table, with no
condition of its own and no condition on that table besides the period and its rules
(query/ratios.py, the answer's Read). What cannot be told so is said nothing of: a note
is never a guess.

And when it counts by a definition that asks for a value no row holds (`unseen_notes`): the
source of a column may list one all the same, so the definition is read right, keeps nothing,
and a 0 alone does not say why.

And when it is of a word that a document rules of one way and works out in numbers another
(`apart_notes`): what the document's own case comes to by either, for whoever reads the answer
to know that its document does not settle what the word is. So of a word that is computed while its
owner is still asked something of it (`open_notes`): the figure may be another once that is said."""

from collections.abc import Collection, Iterator

from pydantic import BaseModel

from core.knowledge.days import day_of
from core.knowledge.json_columns import with_field_columns
from core.knowledge.labels import table_label
from core.knowledge.model import (
    ColumnKnowledge,
    DefinitionPair,
    KnowledgeSnapshot,
    MetricKnowledge,
)
from core.knowledge.sql import is_number
from core.query.held import held_in
from core.query.notes import Note, note
from core.query.plan.held import _walk, case_mapping, decimal_of, referenced
from core.query.ratios import outputs
from core.query.read import Read
from core.query.spec import Case, Condition, ConditionTree, QuerySpec, RowsIn

# Of what a definition leaves open, the most questions an answer says, and of each.
MOST_ASKED, MOST_SAID = 3, 300


def _apart(snapshot: KnowledgeSnapshot) -> list[DefinitionPair]:
    return [p for p in snapshot.definition_pairs if p.agree is False]


def metrics_counted(
    snapshot: KnowledgeSnapshot,
    candidates: list[MetricKnowledge],
    *,
    spec: QuerySpec | None,
    sql: str,
    read: Read | None,
    by_spec: bool,
) -> set[str]:
    """The ids of `candidates` the answer counted: the spec's own (`by_spec`), else the
    outputs of its SQL that count one as its definition does."""
    ids = {m.id for m in candidates}
    if by_spec:
        named = {m.metric for m in spec.measures} if spec is not None else set()
        return ids & named
    if read is None:
        return set()
    filtered = {f.table for f in read.filters}
    found = set()
    for counted in outputs(sql):
        for m in candidates:
            if (
                counted.aggregation == "count_distinct"
                and counted.column == f"{m.table}.{m.target_column}"
                and counted.rows_from == m.table
                and not counted.condition
                and m.table not in filtered
            ):
                found.add(m.id)
    return found


def definition_notes(
    snapshot: KnowledgeSnapshot,
    *,
    spec: QuerySpec | None,
    sql: str,
    read: Read | None,
    by_spec: bool,
) -> list[Note]:
    """The notes an answer carries for each pair metric it counted (module docstring)."""
    pairs = _apart(snapshot)
    if not pairs:
        return []
    metrics = {m.id: m for m in snapshot.metrics}
    candidates = [metrics[i] for p in pairs for i in p.metrics if i in metrics]
    counted = metrics_counted(snapshot, candidates, spec=spec, sql=sql, read=read, by_spec=by_spec)
    said: list[Note] = []
    for pair in pairs:
        for mine in [i for i in pair.metrics if i in counted]:
            other = next(i for i in pair.metrics if i != mine)
            if mine not in metrics or other not in metrics or pair.decided == mine:
                continue
            m, o = metrics[mine], metrics[other]
            if pair.decided is None:
                said.append(
                    note(
                        "figure.other_definition",
                        metric=m.label,
                        table=table_label(snapshot, m.table),
                        other=o.label,
                        other_table=table_label(snapshot, o.table),
                    )
                )
            else:
                said.append(
                    note(
                        "figure.project_definition",
                        project=o.label,
                        project_table=table_label(snapshot, o.table),
                        metric=m.label,
                        table=table_label(snapshot, m.table),
                    )
                )
    return said


def apart_notes(snapshot: KnowledgeSnapshot, words: Collection[str]) -> list[Note]:
    """What the case that a document works out comes to by its rule and as it is written, of each
    of `words` (the ids of the documents' definitions of them: document_held.document_id) where
    those are two numbers (DocumentDefinition.example_apart): once a document's word, whichever
    of its passages says so, and what two documents say alike once."""
    from core.query.document_held import document_id

    said: list[Note] = []
    left = {*words}
    for d in snapshot._document_definitions:
        i, two = document_id(d.document_id, d.word), d.example_apart
        if two is None or i not in left:
            continue
        left.discard(i)
        figures = {"by_rule": two.by_rule, "written": two.written}
        told = note("figure.document_example_apart", word=d.word, **figures)
        if told not in said:
            said.append(told)
    return said


def open_notes(snapshot: KnowledgeSnapshot, words: Collection[str]) -> list[Note]:
    """What the documents leave open of each of `words` (as of apart_notes) that is computed all
    the same (ReadCalculation.still_asks), as their owner is asked it."""
    from core.query.document_held import document_id

    said: list[Note] = []
    for d in snapshot._document_definitions:
        read = d.calculation
        if read is None or document_id(d.document_id, d.word) not in words:
            continue
        asks = dict.fromkeys(ask[:MOST_SAID] for q in read.still_asks if (ask := q.asks.strip()))
        if asks:
            left = " / ".join([*asks][:MOST_ASKED])
            told = note("figure.document_left_open", word=d.word, asks=left)
            said += [told] if told not in said else []  # two documents may leave the same open
    return said


def unseen_notes(snapshot: KnowledgeSnapshot, spec: QuerySpec | None) -> list[Note]:
    """What each held definition a spec counts by keeps rows by that no row held when the data
    was analysed (ColumnKnowledge.values, listed only when complete), none of several: "good or
    excellent" of a history whose rows are all "current" or "past" keeps no row."""
    named = referenced(spec) if spec is not None else []
    held = held_in(snapshot) if named else {}
    if not held:
        return []
    columns = {(t.id, c.name): c for t in with_field_columns(snapshot).tables for c in t.columns}
    said: list[Note] = []
    for d in (held[i] for i in named if i in held):
        unseen: dict[tuple[str, str], dict[str, None]] = {}
        for part in d.each_part():
            for table, column, op, values in _asked_for(part):
                known = columns.get((table, column))
                if known is not None and known.values and not _any_held(known, op, values):
                    unseen.setdefault((table, column), {}).update(dict.fromkeys(values))
        said += [
            note(
                "figure.definition_value_unseen",
                word=d.term,
                column=columns[at].label or columns[at].name,
                values=", ".join(v.strip("%") for v in values),
            )
            for at, values in unseen.items()
        ]
    return said


def _asked_for(part: BaseModel) -> Iterator[tuple[str, str, str, list[str]]]:
    """The values a part of a definition keeps rows by, each condition's with its column and
    how they are compared: those of a CASE that reads one column's values as numbers together,
    and none of what it leaves rows, or the things with such a row, out by."""
    aside: set[int] = set()
    for _, m in _walk(part):
        if id(m) in aside:
            continue
        if isinstance(m, ConditionTree) and m.none_of:
            aside |= {id(x) for c in m.none_of for _, x in _walk(c)}
        elif isinstance(m, RowsIn) and not m.present:
            aside |= {id(x) for c in m.filters for _, x in _walk(c)}
        elif isinstance(m, Case) and (one := case_mapping(m)) is not None:
            aside |= {id(x) for b in m.branches for _, x in _walk(b.when)}
            yield one.table, one.column, "=", [n.value for n in one.numbers]
        elif isinstance(m, Condition) and m.op in ("=", "in", "like") and m.value:
            yield m.table, m.column, m.op, m.value if isinstance(m.value, list) else [m.value]


def _any_held(column: ColumnKnowledge, op: str, values: list[str]) -> bool:
    """Whether a column was seen to hold one of `values`, or may since: a day is not said to be
    of no row, one more of them coming with each day."""
    from core.query.document_calculation import _matches

    if column.type == "boolean":
        return bool({v.casefold() for v in values} & {v.casefold() for v in column.values})
    if op == "like":
        return any(_matches(op, v, held) for v in values for held in column.values)
    numbers = {decimal_of(v) for v in column.values} if is_number(column.type) else set()
    return any(
        v in column.values or day_of(v) is not None or decimal_of(v) in numbers - {None}
        for v in values
    )
