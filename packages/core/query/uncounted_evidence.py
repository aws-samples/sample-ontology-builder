"""Which rows the calculations of a project's documents count, of those a document says are in no
figure, and whether the data tells the rule and the calculations apart.

A calculation of what a document defines was read with the rules that bear on it, and those it
carries out are kept with it (ReadCalculation.in_it). Two or more that were read with one rule say
the same of the same rows, each in its own way: "neither called off nor a trial" of one, "done or
under way" of another. How they are written tells nothing, so what each holds of a row of the
rule's table (`carried`) is put to the data beside what the rule was read to by itself (core.query.
document_uncounted):

- of the rows the rule leaves out, no calculation counts any (RowsOut.counted): each by all it
  holds of such a row;
- every row that none of them counts is one the rule leaves out (RowsOut.unsaid): each by what it
  holds of the rule's own columns alone, for it leaves out others for reasons of its own. Another
  rule of the same document may leave a row out by the same column;
- and there are such rows. Of a rule that leaves nothing out, nothing was told.

A calculation left open for want of those rows is read again with what the rule was read to
(Uncounted.told), and holds that for having been told it. Two that are told one misreading would
bear it out: of a guide that leaves the trial tickets out and says that blank ones count, read to
leave out both, the two figures told so were its proof, and every question left the blank ones out
(2026-12-30 review). So what one was told (`Carrying.told`) is no word for the rule it was told
of: it is none of the two or more, and no row is let pass for its leaving that out too. Where it
counts some of those rows all the same it speaks against the rule, as any other does. And once
others bear the rule out it tells, as they do, which tables that is of: that nobody told it.

A calculation that is said to carry the rule out and counts the rows of its table whatever they
are takes the rule for another thing: then nothing is known. A row of another table is no row of a
figure where the row it belongs to is none (the visits of someone entered to try the system), and
only where the calculations count it so: it is counted without them where every calculation that
counts it, of those read with the rule, holds that by one and the same relation (`Counted`).

A column that nothing but the rows left out has a value in (`RowsOut.only`: the day a booking was
called off) says, where a question reads it, that the question is of those very rows.
"""

import math
from collections.abc import Callable, Collection, Iterable, Sequence
from datetime import date
from typing import NamedTuple

from core.analysis.athena import QueryFailed, QueryResult
from core.documents.given_rules import plain
from core.knowledge.document_definitions import DocumentDefinition, RuleLeft
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot, TableKnowledge
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.read_budget import ReadBudget
from core.knowledge.rows_alike import _comparison
from core.query.document_calculation import alone
from core.query.document_uncounted import Counted, Rows, RowsOut
from core.query.held import HeldDefinition
from core.query.plan import answer_rows, compile_plan
from core.query.plan.errors import PlanRefusal
from core.query.plan.periods import today
from core.query.rows_counted import ITSELF, Relation, Relations, of_table, places
from core.query.scan_estimate import upper_bound
from core.query.spec import (
    Condition,
    ConditionTree,
    Measure,
    QuerySpec,
    condition_columns,
)

# The calculations that count rows: a number of each row counts none, nor does a name for some.
_COUNTING = frozenset({"measures", "condition"})
# How far the share of the rows that hold no value, read of a sample, may be off.
_SAMPLED = 0.05
# The most columns looked at for a value that none but the rows left out has.
MOST_COLUMNS = 40


class Carrying(NamedTuple):
    """A calculation that carries a rule out, and the word it is of."""

    word: str
    held: HeldDefinition
    # It was told which rows the rule was read to leave out (module doc).
    told: bool = False


class Carried(NamedTuple):
    """What the calculations read with a rule hold of the rows of its table."""

    # The words of those that were not told its rows, each once, and the tables whose rows they
    # all, told or not, count without those left out.
    by: tuple[str, ...]
    tables: tuple[Counted, ...]
    # Of each place that counts such rows, what one that was not told holds of them by the rule's
    # columns, and all that any of them holds of them; what another one holds and more is not said
    # again.
    own: tuple[Rows, ...]
    whole: tuple[Rows, ...]


# What is held of a rule that nothing bears out: as before any of its rows were told.
_NONE = Carried((), (), (), ())


def _among(
    rules: Iterable[RuleLeft], d: DocumentDefinition, document_id: str, statement: str
) -> bool:
    """Whether a statement of a document, in plain letters, is one of these rules of `d`."""
    return any(
        plain(rule.says) == statement and document_id in (rule.of or [d.document_id])
        for rule in rules
    )


def _known_by(d: DocumentDefinition) -> str:
    """A definition by what its document says of its word: it is registered under an id drawn anew
    each time."""
    return fingerprint([d.document_id, d.word, d.meaning])[:16]


def read_with(
    definitions: Iterable[DocumentDefinition],
    document_id: str,
    says: str,
    told_to: Collection[str] = (),
) -> list[Carrying]:
    """The calculations that count rows and carry a statement of a document out, each once.
    `told_to`: the definitions that waited for its rows (`waiting`), which were told them unless
    what is held of them says that it was read without."""
    statement = plain(says)
    found: dict[str, Carrying] = {}
    for d in definitions:
        read = d.calculation
        if read is None or read.held is None or read.held.get("kind") not in _COUNTING:
            continue
        if _among(read.in_it, d, document_id, statement):
            held = HeldDefinition.model_validate(read.held)
            told = (
                _known_by(d) in told_to
                if read.rows_told is None
                else _among(read.rows_told, d, document_id, statement)
            )
            one = found.setdefault(held.id, Carrying(d.word, held))
            found[held.id] = one._replace(told=one.told or told)
    return list(found.values())


def waiting(definitions: Iterable[DocumentDefinition], document_id: str, says: str) -> set[str]:
    """The definitions left open that a statement of a document rules: which rows it leaves out
    may be what they ask."""
    statement = plain(says)
    return {
        _known_by(d)
        for d in definitions
        if (read := d.calculation) is not None
        and read.why == "open"
        and _among(read.in_it, d, document_id, statement)
    }


def carried(
    snapshot: KnowledgeSnapshot, calculations: Iterable[Carrying], out: Rows
) -> Carried | None:
    """What `calculations` (read_with) hold of the rows a rule leaves out (`out`): nothing where
    each was told them. None where one counts the rows of that table whatever they are."""
    relations = Relations(snapshot)
    metrics = {m.id: m for m in snapshot.metrics}
    columns = set(condition_columns(out))
    [table] = {t for t, _ in columns}
    by: dict[str, str] = {}
    reached: dict[str, set[Relation | None]] = {}
    own: list[list[Rows]] = []
    whole: list[list[Rows]] = []
    for word, held, told in calculations:
        for place in places(metrics, alone(held)):
            if place.kind == "picked":
                continue
            ways = {ITSELF} if place.table == table else relations.ways(place, columns)
            way = next(iter(ways)) if len(ways) == 1 else None
            said = [] if way is None else relations.said_of(place, table, way)
            said = [c for c in said if of_table(c, table)]
            mine = [c for c in said if columns.issuperset(condition_columns(c))]
            if place.table == table and not mine:
                return None
            reached.setdefault(place.table, set()).add(way if mine else None)
            if mine:
                whole.append(said)
            if mine and not told:
                by.setdefault(plain(word), word)
                own.append(mine)
    if not by:
        return _NONE
    tables = [
        Counted(table=t, via=[] if relations.by(t, table) == way else list(_shortest(way)))
        for t, ways in reached.items()
        if len(ways) == 1 and (way := next(iter(ways))) is not None
    ]
    return Carried(tuple(by.values()), tuple(tables), _widest(own), _widest(whole))


def _shortest(way: Relation) -> tuple[str, ...]:
    return min(way, key=lambda path: (len(path), path))


def _widest(places_hold: Sequence[Sequence[Rows]]) -> tuple[Rows, ...]:
    """The conditions of each place as one, without those that hold all another does and more: it
    counts no row that one does not."""
    each = {
        frozenset(c.model_dump_json() for c in conditions): conditions for conditions in places_hold
    }
    return tuple(
        conditions[0] if len(conditions) == 1 else ConditionTree(all_of=list(conditions))
        for said, conditions in each.items()
        if not any(other < said for other in each)
    )


def read_out(
    snapshot: KnowledgeSnapshot,
    out: Rows,
    held: Carried | None,
    others: Sequence[Rows],
    query_within: Callable[[int], Callable[[str], QueryResult]],
    budget_bytes: int,
    *,
    time_left: Callable[[], float] = lambda: math.inf,
    read_on: date | None = None,
) -> RowsOut:
    """What the data says of the rows a rule leaves out (`out`) beside what its calculations hold
    (module doc); of one that too few carry out (`held` None), how many there are. `others`: what
    the other rules of its document leave out of the same table."""
    table = condition_columns(out)[0][0]
    budget = ReadBudget(budget_bytes, query_within)
    day = read_on or today()

    def ask(*filters: list[Rows]) -> list[int]:
        return _counts_of(snapshot, table, filters, budget, time_left)

    try:
        if held is None:
            rows, left = ask([], [out])
            found = RowsOut(rows=rows, out=left)
        else:
            neither = ConditionTree(none_of=[out, *others, *held.own])
            by_any = ConditionTree(any_of=list(held.whole))
            rows, left, counted, unsaid = ask([], [out], [out, by_any], [neither])
            found = RowsOut(rows=rows, out=left, counted=counted, unsaid=unsaid)
        if held is not None and found.borne_out:
            names = _seldom_filled(snapshot.table(table), out, 1 - left / rows - _SAMPLED)
            filled = [
                [kept, Condition(table=table, column=name, op="is not null")]
                for name in names
                for kept in (out, ConditionTree(none_of=[out]))
            ]
            numbers = ask(*filled) if filled else []
            of_each = zip(names, numbers[::2], numbers[1::2], strict=True)
            found.only = [
                name for name, by_these, by_others in of_each if by_these > by_others == 0
            ]
    except _Unread as unread:
        found = unread.found
    scanned = budget_bytes - budget.left
    return found.model_copy(update={"read_on": day, "scanned_bytes": scanned})


class _Unread(Exception):
    def __init__(self, found: RowsOut):
        self.found = found


def _counts_of(
    snapshot: KnowledgeSnapshot,
    table: str,
    filters: Sequence[list[Rows]],
    budget: ReadBudget,
    time_left: Callable[[], float],
) -> list[int]:
    """How many rows of a table meet each of these conditions, as a question counts them. Raises
    _Unread where that is not read."""
    measures = [
        Measure(aggregation="count", table=table, filters=kept, label=f"n{i}")
        for i, kept in enumerate(filters)
    ]
    if time_left() <= 0:
        raise _Unread(RowsOut(outcome="over_time"))
    if budget.spent:
        raise _Unread(RowsOut(outcome="over_budget"))
    try:
        compiled = compile_plan(
            with_field_columns(snapshot), QuerySpec(answerable=True, measures=measures)
        )
        if snapshot.table(table).temporal_partition_keys and budget.note(
            upper_bound(snapshot, compiled.sql)
        ):
            raise _Unread(RowsOut(outcome="over_bound"))
        [row], _ = answer_rows(compiled, budget.run(compiled.sql).rows)
    except (PlanRefusal, QueryFailed) as error:
        raise _Unread(RowsOut(outcome="failed", reason=str(error)[:300])) from error
    return [int(n or 0) for n in row]


def _seldom_filled(table: TableKnowledge, out: Rows, least: float) -> list[str]:
    """The columns that may have a value in the rows left out alone: of those a value is told of,
    each in which at least that share of the rows holds none."""
    read = {name for _, name in condition_columns(out)} | {*table.key_columns}
    return [
        c.name
        for c in table.columns
        if c.name not in read
        and (c.empty_share is None or c.empty_share >= least)
        and _comparison(table, c.name) in ("ordered", "float")
    ][:MOST_COLUMNS]
