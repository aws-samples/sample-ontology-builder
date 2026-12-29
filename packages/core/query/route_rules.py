"""The relation a document says an attribute of some rows is read through ("대여와 결제의
지점은 처리한 직원의 소속 매장으로 본다"), applied to a spec reading that attribute another way.

A rule of this kind is kept with its reads (document_definitions._of_reads): the rows, the
column it reads the attribute from, the one relation from the rows to that column's table,
and the concept the column is of. A spec counting those rows whose condition or breakdown is
on another column of that concept (the rented copy's store, inventory.store_id) reads it as
the rule says: the rule's column, through its relation, said as the relation used
(join.selected) and as the document's (document.route), whatever relation the model wrote
for it (2026-11-28: it wrote the rented copy's). A spec replayed (a person's chosen relation
applied to it) is not read here (answer); nor is anything where the rule's relation no longer
holds (its joins changed since it was read).

One on the rule's own column that names no relation, where others lead to its table too, is
asked about, as one of no rule is: the rule is what a document says, approved by no one. It
is read through the rule's where nothing is asked, the analysis having read every one of them
to reach one row (plan/same_rows.py): the rows may part tomorrow, and are counted then as the
document says. So is what the plan follows for them, wherever a reference names none (settled).
One that names another relation is left as it names it, and so is what else the question says of
that store: "the rentals of the copy's store 2, by store" are by the copy's store (2026-12-25:
they were by the staff's, 50 of store 1's and 10 of store 2's). What it names for another thing
there is no word for the store: "the rentals of store 1, and those of a copy in city 2" are of the
staff's store 1 (2026-12-26: of the copy's, 10 rentals of 60). Nor is what one figure names for
another figure (named_relations.py). What is read so is read the same again: the question after
it starts from it.

Rows may hold more than one of a thing themselves, each another: a shipment has the depot it leaves
from and the one it goes to, beside the one its order was taken at. A rule of the last ("a shipment
is the depot's that took its order") says nothing of the others: a reference to one of several of
the concept that the rows hold is of that one, and is left as its writer has it (_another).
2026-12-29: the depot the shipments went to, asked by its code and its name, was read by the code of
the one that took the order beside the name of the one they went to, and no list of every depot
could be made of a breakdown by two.

A question may say the store of those rows more than once, one by the rule's column and one by
the copy's: it is one store still, each read as the rule says ("the rentals by store", then "and
of store 1 alone", its condition written on the copy's again; 2026-12-25: read half by the rule,
it was 10 rentals of 60). However its conditions lie to each other: "of stores 1 and 2", then "not
of 2", or "of store 2 or online", then "or of store 1". It is two things only where it cannot be
one: broken down by both, two figures alike but for it, the two compared with each other, or one
row held to what no one store is (the staff's store 1, and the copy's store 2). Those are each
read as written, the last once its writer was told that no one store is both (held_to_two). All
it says of the store is of two then, where its own conditions or breakdowns say any of it; where
its figures alone do, only that figure and what is computed with it (_two). One that asks for both
of a store each could be ("the staff's store 1, and the copy's too") says the same as one store
said twice, and is read so. What other rows are required by is none of theirs ("paid at store 2":
the payment's own store, rows_in). One that reads it by one other thing alone is read as the rule
says, whatever its words mean by it ("the rentals of the customers who belong to store 1"): they
are not read here.

A rule the document says of some of its rows ("온라인 대여의 지점은 …") is applied where every
row the question's figures count is one of them ("the online rentals at store 1"), told by its
conditions and all that is known to hold those rows (_Asked.counted, restated_rows.kept_among):
the question's conditions and the figure's, those of its metric (a metric "the online rentals"),
the days of the question's period, or those a figure of the period before is moved to, each of
what the figure is divided by too; that no rental is of a day before the table's first (a rule
that began by then is of them all, 2026-12-28: "the rentals of store 1", asked with no period,
were the copy's); and what was not at the counter was online where the knowledge lists every
channel there is. Where some may be others, or the rule has a part no column says, it is applied
to none and the answer says so, of two things the question tells apart too (document.route_partial;
2026-12-25: the counter's rentals were counted by the online ones' store).

Two rules of the same rows and concept that read it differently (one document: the staff's
store, another: the rented copy's) are a conflict between the documents, not an order to
take the first of: neither is applied, and the answer says which documents disagree
(document.route_conflict), whatever order they were listed in. So is a rule of all of the
rows with one of some of them that reads those differently, unless the question counts none
of those.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import cached_property, partial
from typing import Any

from pydantic import BaseModel

from core.knowledge.days import clock_column, day_of, earliest_day
from core.knowledge.model import (
    DefinitionCondition,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
    condition_problem,
    normalized,
)
from core.knowledge.sql import is_time
from core.query.join_choice import Reference
from core.query.named_relations import (
    Held,
    Way,
    figures_asked,
    held_at,
    named_in,
    references_of,
    way_of,
    ways_beside,
    with_references,
)
from core.query.notes import Note, note
from core.query.plan.periods import shifted_period
from core.query.plan.resolve_tables import relationships
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    InnerQuery,
    Measure,
    QuerySpec,
    condition_leaves,
    with_leaves,
)

# Conditions that one row is held to at once.
type OneRow = list[Condition | ConditionTree]


@dataclass(frozen=True, eq=False)
class Route:
    rows: str
    concept: str
    table: str
    column: str
    via: tuple[str, ...]
    document: str
    # What those of its rows it is of meet, as the structure has it: none, it is of them all.
    conditions: Sequence[Mapping[str, Any]] = ()
    # Whether anything else says which they are, or a part of the rule no column says.
    unread: bool = False

    @property
    def partial(self) -> bool:
        return self.unread or bool(self.conditions)


# What of a rule's structure is not read of its rows here.
_UNREAD = ("comparisons", "related_rows", "unmapped")


def routes(snapshot: KnowledgeSnapshot) -> list[Route]:
    """The documents' route rules held for questions, whose relation still holds."""
    joins = {j.id for j in snapshot.joins}
    found = []
    for d in getattr(snapshot, "_document_definitions", None) or []:
        structure: dict[str, Any] = d.structure or {}
        if not d.usable or structure.get("table"):
            continue
        for read in structure.get("reads", []):
            via = tuple(read.get("via") or ())
            if not read.get("concept") or not all(j in joins for j in via):
                continue
            found.append(
                Route(
                    rows=read["rows"],
                    concept=read["concept"],
                    table=read["table"],
                    column=read["column"],
                    via=via,
                    document=d.document_name or d.document_id,
                    conditions=structure.get("conditions") or (),
                    unread=any(structure.get(part) for part in _UNREAD),
                )
            )
    return found


def _keys(snapshot: KnowledgeSnapshot) -> set[tuple[str, str, str]]:
    """The concepts whose own rows a table holds, each with the column that is their key."""
    return {
        (c.name, b.table, b.columns[0])
        for c in snapshot.concepts
        for b in c.bindings
        if b.identity and b.aligned and len(b.columns) == 1
    }


def _led(
    snapshot: KnowledgeSnapshot, rules: Sequence[Route]
) -> dict[tuple[str, str], dict[tuple[str, ...], list[Route]]]:
    """The relations the rules say go from some rows to a table, by the two, each with the rules
    that say it: to a rule's own table, and on from its column to the concept's own rows (from
    the staff's store_id, to the store)."""
    led: dict[tuple[str, str], dict[tuple[str, ...], list[Route]]] = {}
    if not rules:
        return led
    own = _keys(snapshot)
    # The joins by one column alone, by the column they go by.
    on: dict[tuple[str, str], list[tuple[JoinKnowledge, str]]] = defaultdict(list)
    for j in snapshot.joins:
        if len(j.pairs) == 1:
            [(child, parent)] = j.pairs
            on[j.child_table, child].append((j, parent))
    for r in rules:
        ways = [(r.table, r.via)] + [
            (j.parent_table, (*r.via, j.id))
            for j, parent in on[r.table, r.column]
            if (r.concept, j.parent_table, parent) in own
        ]
        for table, way in ways:
            led.setdefault((r.rows, table), {}).setdefault(way, []).append(r)
    return led


def settled(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], tuple[str, ...]]:
    """The one relation the documents say goes from some rows to a table, by the two (_led).
    None where rules differ: neither goes before the other."""
    return {
        ends: way
        for ends, ways in _led(snapshot, routes(snapshot)).items()
        if len(ways) == 1
        for way, rules in ways.items()
        if not all(r.partial for r in rules)
    }


def _one_of_several(
    snapshot: KnowledgeSnapshot, rows: str, table: str, way: tuple[str, ...]
) -> bool:
    """Whether `way` is one of several relations between the two that reach one row, and there
    is no other: a reference that names none is read by one of them, unasked."""
    groups = relationships(snapshot, rows, table)
    ways = [tuple(j.id for j in chain) for chain in groups[0]] if len(groups) == 1 else []
    return len(ways) > 1 and way in ways


def _read_from(
    snapshot: KnowledgeSnapshot, joins: Mapping[str, JoinKnowledge], rows: str, ref: Reference
) -> Held | None:
    """Where a reference reads the value of `rows` from; None where it names no relation and
    several lead to its table from them."""
    way = way_of(snapshot, rows, ref)
    return None if way is None else held_at(joins, ref.table, ref.column, way)


class _Asked:
    """What a question reads, by the knowledge the rules are of."""

    def __init__(self, snapshot: KnowledgeSnapshot, spec: QuerySpec) -> None:
        self.snapshot, self.spec = snapshot, spec
        self.joins = {j.id: j for j in snapshot.joins}
        self.metrics = {m.id: m for m in snapshot.metrics}
        # Its figures by the table whose rows they count.
        self.figures: dict[str, list[Measure]] = defaultdict(list)
        for m in spec.measures:
            metric = self.metrics.get(m.metric or "")
            if table := m.table or (metric.table if metric is not None else ""):
                self.figures[table].append(m)
        self.rules = [r for r in routes(snapshot) if r.rows in self.figures]
        bound = [
            ((b.table, b.columns[0]), c.name)
            for c in snapshot.concepts
            for b in c.bindings
            if b.aligned and len(b.columns) == 1
        ]
        # A column of two concepts is, where a rule reads one of them from it, of that one: what
        # the rule has read is not read by the other's again.
        own = [((r.table, r.column), r.concept) for r in self.rules]
        self.concepts = dict([*bound, *(x for x in own if x in bound)])
        # How many columns of a table are of a concept: the depot a shipment leaves, and goes to.
        self.holds = Counter((table, concept) for (table, _), concept in self.concepts.items())

    @cached_property
    def rulings(self) -> list[_Ruling]:
        """The documents' rules of the rows its figures count."""
        return [_Ruling(self, r) for r in self.rules]

    def applied(self, concept: str | None) -> _Ruling | None:
        """The rule a concept is read by: none where none is of all the rows counted, or where the
        documents read those another way each."""
        of_it = [r for r in self.rulings if r.rule.concept == concept]
        ways = {(r.rule.table, r.rule.column, r.rule.via) for r in of_it if r.of_them is not False}
        return next((r for r in of_it if r.of_them), None) if len(ways) == 1 else None

    def counted(self, m: Measure, rows: str) -> Iterator[list[QuerySpec | Measure | Condition]]:
        """All that is known to hold the rows of `rows` a figure counts, and then those it is
        divided by, which none of its own conditions does: what the question says of them, the
        conditions of the metric each is of, and the days they are of. Nothing of a figure of days
        the table holds no row of."""
        metric = self.metrics.get(m.metric or "")
        below = self.metrics.get(m.divide_by or (metric and metric.divide_by) or "")
        divided = below is not None and below.table == rows
        for of, own in ((metric, (m,)), *([(below, ())] if divided else [])):
            if (days := self._days(m, of, rows)) is None:
                continue
            filters = of.filters if of is not None else []
            each = (Condition(table=rows, column=f.column, op=f.op, value=f.value) for f in filters)
            yield [self.spec, *own, *each, *days]

    def _days(
        self, m: Measure, metric: MetricKnowledge | None, rows: str
    ) -> list[Condition] | None:
        """What is known of the days of the rows of `rows` that a figure counts by `metric`, or by
        none: from the table's first on, and within the question's period, or what the figure moves
        it to. None: the table holds no row of those."""
        from core.query.plan.resolve_fields import time_of  # it reads the plan, as of_them does

        table = next((t for t in self.snapshot.tables if t.id == rows), None)
        if table is None:
            return []
        since = self._since(table)
        column, first = since or ("", date.min)
        known = [Condition(table=rows, column=column, op=">=", value=str(first))] if since else []
        period = self.spec.period
        # Of a gap, each row's before it is counted too, of whatever day.
        if period is None or m.gap is not None:
            return known
        time, _ = time_of(self.spec, table, metric.time_column if metric is not None else None)
        if time is None:
            return known
        start, end = period.start, period.end
        if m.period_shift is not None:
            start, end = shifted_period(start, end, m.period_shift)
        if time == column and end < first:
            return None
        days = [str(start), str(end)]
        return [*known, Condition(table=rows, column=time, op="between", value=days)]

    def _since(self, table: TableKnowledge) -> tuple[str, date] | None:
        """The column and the day every row of `table` is of, or of a later one, where the
        knowledge says so: its first dated partition, or the first day of the column its days are
        measured on, where every row holds a value of that (a row of no day is of no day a rule
        names). In one person's view a table of several dates says it of none: a metric they are
        not shown may be what tells the one measured. No day is known that none is after: the
        newest is measured of the days up to today (newest_data.py), and a row may be of one
        ahead."""
        first = earliest_day(table)
        if first is None:
            return None
        if table.temporal_partition_keys:
            key = table.temporal_partition_keys[0]
            return (key, first) if day_of(table.earliest_partition.get(key, "")) else None
        column = clock_column(self.snapshot.metrics, table)
        dates = [c.name for c in table.columns if is_time(c)]
        if column is None or (self.snapshot._scoped and dates != [column]):
            return None
        # A partitioned table is sampled of one partition alone.
        parted = any(c.partition_key for c in table.columns)
        held = any(c.name == column and c.empty_share == 0 for c in table.columns)
        return (column, first) if held and not parted else None


class _Ruling:
    """A document's rule beside a question that counts rows of the table it is of."""

    def __init__(self, asked: _Asked, rule: Route) -> None:
        self.asked, self.rule = asked, rule
        self.figures = asked.figures[rule.rows]
        self.own = held_at(asked.joins, rule.table, rule.column, rule.via)

    @cached_property
    def of_them(self) -> bool | None:
        """Whether every row the question's figures count is one the rule is of (True), or none
        is (False). None: some may be others, or nothing here says which it is of."""
        if not self.rule.partial:
            return True
        from core.query.restated_rows import kept_among  # it reads the plan, which reads settled

        of = [normalized(DefinitionCondition.model_validate(c)) for c in self.rule.conditions]
        if any(map(condition_problem, of)):
            return None
        meets = [Condition.model_validate(c.model_dump()) for c in of]
        asked, rows = self.asked, self.rule.rows
        found = {
            kept_among(asked.snapshot, rows, said, meets)
            for m in self.figures
            for said in asked.counted(m, rows)
        }
        if found <= {False}:
            return False
        return True if found == {True} and not self.rule.unread else None

    def by_it[R: (Condition, Dimension)](self, ref: R, of: Measure | None) -> R | None:
        """A reference to the rule's concept, said of `of` (one of the question's figures, or all
        of them: None), as the rule reads it. None where it is left as it is."""
        return None if self._left(ref, of, self._two(of)) else self._ruled(ref)

    def _left(self, ref: Reference, of: Measure | None, two: bool) -> bool:
        """Whether the rule leaves a reference as it is, of a question of `two` things or of one:
        the rule's own column by another relation it names, or by none where others lead there that
        are not known to reach the same row; one of two things; one of several that the rows hold
        themselves (_another); and one the question names another relation for (_named)."""
        rule = self.rule
        if (ref.table, ref.column) != (rule.table, rule.column):
            if self._read(ref) == self.own:
                return False
            two = two and not self._of_its_own(ref)
            return two or self._another(ref) or self._named(ref, of)
        if tuple(ref.via) == rule.via:
            return False
        return bool(ref.via) or not self._unasked or (not two and self._named(ref, of))

    def _another(self, ref: Reference) -> bool:
        """Whether a reference is read by one of several columns of the rule's concept that the
        rule's rows hold themselves: another of them than the rule is of."""
        if (read := self._read(ref)) is None:
            return False
        table, _, way = read
        own = not way and table == self.rule.rows
        return own and self.asked.holds[table, self.rule.concept] > 1

    def moves[R: (Condition, Dimension)](self, ref: R, of: Measure | None) -> bool:
        """Whether the rule would read a reference to its concept by another relation than it is
        read by, one of two things the question means among them: no rule moves it, and a rule
        passed over is still to be said of it. Not one the question names a relation for."""
        if self._read(ref) == self.own:
            return False
        return self.by_it(ref, of) is not None or (self._two(of) and not self._named(ref, of))

    @cached_property
    def _unasked(self) -> bool:
        """Whether a reference to the rule's own column that names no relation is read by the
        rule's, which is of its rows alone: beside figures of other tables, each part reads
        the column its own way (plan/resolve._read_as)."""
        rule = self.rule
        alone = set(self.asked.figures) == {rule.rows}
        return alone and _one_of_several(self.asked.snapshot, rule.rows, rule.table, rule.via)

    def _of_its_own(self, ref: Reference) -> bool:
        """Whether a reference on another column names none of several relations that are read as
        one, and reads what the rule does by one of them (the store's own id, where the rule reads
        the staff's store_id): of two things, it is of the rule's (_thing)."""
        rows, joins = self.rule.rows, self.asked.joins
        groups = [] if ref.via else relationships(self.asked.snapshot, rows, ref.table)
        ways = [tuple(j.id for j in chain) for chain in groups[0]] if len(groups) == 1 else []
        return any(held_at(joins, ref.table, ref.column, way) == self.own for way in ways)

    def _read(self, ref: Reference) -> Held | None:
        return _read_from(self.asked.snapshot, self.asked.joins, self.rule.rows, ref)

    def _thing(self, ref: Reference) -> Held | None:
        """What a reference to the rule's concept reads of its rows, the rule's own where it
        names none of several relations; None: a reference to anything else."""
        if self.asked.concepts.get((ref.table, ref.column)) != self.rule.concept:
            return None
        return self._read(ref) or self.own

    def _things(self, parts: Iterable[BaseModel]) -> frozenset[Held]:
        found = map(self._thing, references_of(parts))
        return frozenset(thing for thing in found if thing is not None)

    def _named(self, ref: Reference, of: Measure | None) -> bool:
        """Whether the question names another relation than the rule's for what a reference to the
        rule's concept says of `of`: by the rule's own column, whatever else of it goes that way
        (the copy's store named for the store, and the copy's own store_id). What it names for
        another thing there is no word for this one: the city of the copy's store does not say
        whose store a rental's is. But where the rule's own column names none of several that are
        read as one, it goes by the one named for anything there (named_relations.py)."""
        rule, joins = self.rule, self.asked.joins
        own = (rule.table, rule.column)
        its_own = (ref.table, ref.column) == own
        named = self._ways(of, self._left_as_is if its_own else self._apart)
        if not its_own:
            concepts = _keys(self.asked.snapshot)
            keys = {(t, c) for concept, t, c in concepts if concept == rule.concept}
            held = {held_at(joins, t, c, way) for t, c in {*keys, own} for way in named.get(t, ())}
            if self._thing(ref) in held:
                return True
        by_table = named.get(ref.table, set())
        groups = relationships(self.asked.snapshot, rule.rows, ref.table) if by_table else []
        ways = {tuple(j.id for j in chain) for group in groups for chain in group}
        if len(ways) < 2:
            return False
        of_it = by_table & ({tuple(ref.via)} if ref.via else ways)
        return any(held_at(joins, ref.table, ref.column, way) != self.own for way in of_it)

    def _ways(self, of: Measure | None, said: Callable[[Reference], bool]) -> dict[str, set[Way]]:
        """The relations that references which are `said` name from the rule's rows, in what the
        question says of `of`, by the table each leads to."""
        spec, snapshot = self.asked.spec, self.asked.snapshot
        counted = [[m for m in f if m in self.figures] for f in figures_asked(spec, of)]
        return named_in(snapshot, self.rule.rows, spec, filter(None, counted), said)

    def _apart(self, ref: Reference) -> bool:
        """Whether a reference reads the rule's own column by another relation than the rule."""
        own = (self.rule.table, self.rule.column)
        return (ref.table, ref.column) == own and self._read(ref) not in (None, self.own)

    def _left_as_is(self, ref: Reference) -> bool:
        """Whether the rules leave a reference as it is: one of no concept of theirs, or of a
        rule's own column."""
        at = (ref.table, ref.column)
        concept = self.asked.concepts.get(at)
        of_it = [r for r in self.asked.rulings if r.rule.concept == concept]
        applied = [r.rule for r in of_it if concept == self.rule.concept or r.of_them]
        return all((r.table, r.column) == at for r in applied)

    def _two(self, of: Measure | None) -> bool:
        """Whether the question means two things by the rule's concept in what it says of `of`, for
        it cannot mean one. What its own conditions and breakdowns say of the concept is said of
        all its figures: where one of those means two, the question does. Where they say nothing
        of it, each figure means what is said of itself: "the rentals of store 1, and those of the
        staff's store 1 and the copy's store 2" are 60 and 50 (2026-12-26: 10, by the copy's, for
        the second's sake)."""
        if self._said_of_all or not any(m is of for m in self.figures):
            return self.told_apart or bool(self._of_two)
        return id(of) in self._of_two

    @cached_property
    def _said_of_all(self) -> bool:
        """Whether the question's own conditions or breakdowns say anything of the concept."""
        return bool(self._things([*self.asked.spec.filters, *self.asked.spec.dimensions]))

    @cached_property
    def _of_two(self) -> set[int]:
        """Its figures that mean two things of the rule's concept by what is said of each: they tell
        them apart, or hold one row to what no one of it is. So does all that one is computed with:
        a share of the rentals of the copy's store 2 is of the copy's, above and below."""
        two = {
            id(m)
            for m in self.figures
            if self._tells_apart(m) or self._unmet(m, lambda _: self._ruled)
        }
        figures = [{id(m) for m in figure} for figure in figures_asked(self.asked.spec)]
        while any(two & figure and not figure <= two for figure in figures):
            two = two.union(*(figure for figure in figures if two & figure))
        return two

    @cached_property
    def told_apart(self) -> bool:
        """Whether the question tells two things of the rule's concept apart: as of one it would
        break down by it twice, count one figure twice, or compare it with itself."""
        spec = self.asked.spec
        broken_down = len(self._things(spec.dimensions)) > 1
        return (
            broken_down or self._compared(spec.filters) or any(map(self._tells_apart, self.figures))
        )

    def _compared(self, conditions: Iterable[Condition | ConditionTree]) -> bool:
        return any(len(self._things([x])) > 1 for c in conditions for x in condition_leaves(c))

    def _tells_apart(self, m: Measure) -> bool:
        """Whether one of its figures does: it compares them, or is another of its figures but for
        which of them it is of."""
        return self._compared(m.filters) or len(self._alike[self._but_for_it(m)]) > 1

    @cached_property
    def _alike(self) -> dict[str, set[frozenset[Held]]]:
        """What the figures that are one but for the concept say of it."""
        alike: dict[str, set[frozenset[Held]]] = defaultdict(set)
        for m in self.figures:
            alike[self._but_for_it(m)].add(self._things(m.filters))
        return alike

    def _but_for_it(self, m: Measure) -> str:
        ruled = [with_leaves(f, self._ruled) for f in m.filters]
        return m.model_copy(update={"label": "", "filters": ruled}).model_dump_json()

    @cached_property
    def unmet(self) -> list[OneRow]:
        """The conditions on one row, of two things of the rule's concept, that no row meets as the
        rule reads them in a question of one: those of each such figure."""
        return [row for m in self.figures if (row := self._unmet(m, self._as_one))]

    def _unmet(
        self, m: Measure, read: Callable[[Measure | None], Callable[[Condition], Condition]]
    ) -> OneRow:
        """The conditions on a row one of its figures counts, the question's among them, where they
        are of two things of the rule's concept, and no row meets them as `read` has them."""
        from core.query.restated_rows import none_left  # as of_them does

        said = ((self.asked.spec.filters, read(None)), (m.filters, read(m)))
        now = [with_leaves(c, by) for filters, by in said for c in self._of_it(filters)]
        of_it = self._on_a_row(m)
        two = len(self._things(of_it)) > 1
        return of_it if two and none_left(self.asked.snapshot, self.rule.rows, now) else []

    def _on_a_row(self, m: Measure) -> OneRow:
        """The conditions on the rule's concept that every row a figure counts meets."""
        return self._of_it([*self.asked.spec.filters, *m.filters])

    def _of_it(self, conditions: Iterable[Condition | ConditionTree]) -> OneRow:
        from core.query.restated_rows import each_met

        return [c for c in each_met(conditions) if self._things([c])]

    def _as_one(self, of: Measure | None) -> Callable[[Any], Any]:
        """How the rule reads what is said of `of` in a question of one thing of its concept: what
        names another relation for the rule's own column stays, and says two by itself."""

        def read(ref: Any) -> Any:
            left = isinstance(ref, ColumnRef) or self._left(ref, of, two=False)
            return ref if left else self._ruled(ref)

        return read

    def said(self, c: Condition | ConditionTree) -> str:
        """What a condition says, however it is written: each of its columns where it is held, a
        value written alone as a list of one."""
        return with_leaves(c, self._as_held).model_dump_json()

    def _as_held(self, c: Condition) -> Condition:
        if (thing := self._thing(c)) is None:
            return c
        table, column, way = thing
        op = {"=": "in", "!=": "not in"}.get(c.op, c.op)
        value = c.value
        if op in ("in", "not in"):
            value = sorted(map(str, value if isinstance(value, list) else [value]))
        held = {"table": table, "column": column, "via": [*way], "op": op, "value": value}
        return c.model_copy(update=held)

    def as_before(self, rows: Iterable[OneRow]) -> QuerySpec:
        """The question, where it says of a row by the rule's own column alone all that one of
        `rows` said by two, with each of its conditions as those had it. As it is where two of
        them are one as the rule reads them: which of the two is meant, it does not say."""
        from core.query.restated_rows import each_met

        spec = self.asked.spec
        had: dict[str, Condition | ConditionTree] = {}
        told = []
        for row in rows:
            by_rule = [(self.said(with_leaves(c, self._ruled)), c) for c in row]
            if any(self.said(had.setdefault(now, c)) != self.said(c) for now, c in by_rule):
                return spec
            told.append({now for now, _ in by_rule})
        if not any({self.said(c) for c in self._on_a_row(m)} in told for m in self.figures):
            return spec

        def back(conditions: Iterable[Condition | ConditionTree]) -> OneRow:
            return [had.get(self.said(c), c) for c in each_met(conditions)]

        counted = {id(m) for m in self.figures}
        figures = [
            m.model_copy(update={"filters": back(m.filters)}) if id(m) in counted else m
            for m in spec.measures
        ]
        return spec.model_copy(update={"filters": back(spec.filters), "measures": figures})

    def without(self, question: QuerySpec) -> QuerySpec:
        """A question without its conditions on the rule's concept."""

        def rest(
            conditions: Iterable[Condition | ConditionTree],
        ) -> list[Condition | ConditionTree]:
            return [c for c in conditions if not self._things([c])]

        figures = [m.model_copy(update={"filters": rest(m.filters)}) for m in question.measures]
        return question.model_copy(update={"filters": rest(question.filters), "measures": figures})

    def _ruled[R: (Condition, Dimension)](self, ref: R) -> R:
        if self._thing(ref) is None:
            return ref
        rule = self.rule
        way = {"table": rule.table, "column": rule.column, "via": list(rule.via)}
        return ref.model_copy(update=way)


@dataclass(frozen=True)
class HeldToTwo:
    """Conditions of a question that no row meets where all it says of a rule's concept is of one
    thing (held_to_two): the rule, those of each such row, what they say, and what a question is
    without them."""

    rule: Route
    rows: Sequence[OneRow]
    said: frozenset[str]
    without: Callable[[QuerySpec], QuerySpec]


def held_to_two(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> Iterator[HeldToTwo]:
    """What a question is read to hold a row to two things by (_Ruling.unmet), where nothing else
    it says tells them apart. It may mean the two (the staff's store 1, and the copy's store 2),
    or have kept the condition of the question before beside its own (지점 1의 대여 건수, then "지점
    2는?"), which reads as well: 50 rentals, where store 2 has 10 (2026-12-26). The words do not
    tell which, so its writer is told once that no row meets both, as of two values one column
    is to equal; said so again, it means two (answer._spec_path)."""
    if not spec.answerable:
        return
    asked = _Asked(snapshot, spec)
    for r in asked.rulings:
        if r is asked.applied(r.rule.concept) and not r.told_apart and r.unmet:
            said = frozenset(r.said(c) for row in r.unmet for c in row)
            yield HeldToTwo(r.rule, r.unmet, said, r.without)


def said_again(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, told: Iterable[HeldToTwo]
) -> QuerySpec:
    """A question whose writer was told that no row meets what it says of one (held_to_two), and
    says it all again by the column it was told of: as it had it. What it is told names the rule's
    column alone, and as of that column it asks for no row at all."""
    for two in told:
        spec = _Ruling(_Asked(snapshot, spec), two.rule).as_before(two.rows)
    return spec


def _onward(asked: _Asked) -> dict[str, tuple[Way, str]]:
    """The tables the rules applied lead the question's rows to by one of several relations that
    reach one row, where the plan does not know which they say (settled: of all of the rows): by
    each, the relation and the documents. Any column of them that names none is read by it, as
    the rule's own is."""
    if len(asked.figures) != 1:
        return {}
    by = {r.rule: r.of_them for r in asked.rulings}
    said, found = settled(asked.snapshot), {}
    for ends, ways in _led(asked.snapshot, [r for r in by if by[r] is not False]).items():
        [(way, rules), *others] = ways.items()
        if others or said.get(ends) == way or not _one_of_several(asked.snapshot, *ends, way):
            continue
        if documents := sorted({r.document for r in rules if by[r]}):
            found[ends[1]] = way, ", ".join(documents)
    return found


def routed(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> tuple[QuerySpec, list[Note]]:
    """`spec` with each condition and breakdown on another column of a rule's concept, of
    rows the rule is of, read through the rule's column and relation; and what was so. What it
    names no relation for beside one it names is read by that one (named_relations.py)."""
    if not spec.answerable:
        return spec, []
    asked = _Asked(snapshot, spec)
    rulings = asked.rulings
    if not rulings and not snapshot.same_rows:
        return spec, []
    notes: list[Note] = []

    def said(code: str, ref: Reference, **params: str) -> None:
        reference = ref.label if isinstance(ref, Dimension) and ref.label else ref.column
        one = note(code, reference=reference, **params)
        if one not in notes:
            notes.append(one)

    def quoted(of: Iterable[_Ruling]) -> str:
        return ", ".join(f"'{d}'" for d in sorted({r.rule.document for r in of}))

    def read[R: (Condition, Dimension)](ref: R, of: Measure | None = None) -> R:
        concept = asked.concepts.get((ref.table, ref.column))
        of_it = [r for r in rulings if r.rule.concept == concept]
        applied = [r for r in of_it if r.of_them]
        if not applied:
            if passed := [r for r in of_it if r.moves(ref, of)]:
                said("document.route_partial", ref, documents=quoted(passed))
            return ref
        # Each way the rules read this concept of the rows counted, once however many
        # documents say it.
        bearing = [r for r in of_it if r.of_them is not False]
        if len({(r.rule.table, r.rule.column, r.rule.via) for r in bearing}) > 1:
            said("document.route_conflict", ref, documents=quoted(bearing))
            return ref
        if (by_it := applied[0].by_it(ref, of)) is None:
            return ref
        # Said of one written as the rule reads it already too: it is the document's rule that
        # it is read so, and the answer's review reads why this relation (2026-12-02: unsaid,
        # the review doubted the staff's store and the answer was refused).
        document = ", ".join(sorted({r.rule.document for r in applied}))
        said("document.route", ref, document=document)
        return by_it

    # A tree's conditions on a column are each read as one alone is (cond.tree); its
    # numbers computed on each row are as written.
    changed = spec.model_copy(
        update={
            "filters": [with_leaves(f, read) for f in spec.filters],
            "dimensions": [read(d) for d in spec.dimensions],
            "measures": [
                m.model_copy(
                    update={"filters": [with_leaves(f, partial(read, of=m)) for f in m.filters]}
                )
                for m in spec.measures
            ],
        }
    )
    onward = _onward(asked)

    def filled[Q: (QuerySpec, InnerQuery)](question: Q, by: Mapping[str, tuple[Way, str]]) -> Q:
        def read(of: Measure | None) -> Callable[[Any], Any]:
            beside = ways_beside(snapshot, question, of)

            def on(ref: Any) -> Any:
                if ref.via:
                    return ref
                way, told = beside.get(ref.table), by.get(ref.table)
                if told is not None and way in (None, told[0]):
                    said("document.route", ref, document=told[1])
                    way = told[0]
                return ref if way is None else ref.model_copy(update={"via": list(way)})

            return on

        # One read so names the relation as far as each table on its way, for what is said there.
        now = with_references(question, read)
        return now if now == question else filled(now, by)

    changed = filled(changed, onward)
    if changed.over is not None:
        changed = changed.model_copy(update={"over": filled(changed.over, {})})
    return (changed, notes) if notes or changed != spec else (spec, [])
