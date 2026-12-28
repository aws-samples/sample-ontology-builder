"""A document's definition beside a metric of its word, told by what the two compute.

A structure that does not hold the definition whole (one of several conditions that is enough, a
share, the time between two days) leaves the two uncompared (core.knowledge.definition_structure.
compare: pending). Once its words are read into a calculation (DocumentDefinition.calculation),
that and the metric are computed on rows made for them (core.query.same_figures). One thing: the
metric is the document's word. Two: the word is defined twice, as where two structures differ,
and a question computing the metric is asked which is meant (core.query.definition_choice),
never answered by the metric alone.

Two only where they mean two things: other rows by the same column, or another figure of the same
columns. What another column or another table holds may be the same fact told again (an order's
total, the sum of its lines; hours late, a mark that it is): the data says so, not these rows. A
condition on a column the other says nothing of narrows what is counted, and says no other
meaning: the document's customers who are active, a metric that leaves the test rows out, rows
with no value left out (`_met_by_both`). A number told in another unit is no second definition.
All these stay pending, as what these rows do not compute does: the metric's answer says that a
document defines the word too.

A question whose reading computes the document's own figure asks nothing of the metric, though the
two are made of one column (`as_documented`): by the definition's id, or written out by hand.

A word a person has settled since, by their own words or by picking the document's, is computed by
that. A reading that takes the metric for it all the same is sent back once (`taken_otherwise`),
then computed as the word is defined where that is one figure in one place (`applied_over`), else
refused, as one that writes the definition otherwise by hand is (core.query.plan.held).
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from core.knowledge.definition_structure import StructuredDefinition, _counts_rows
from core.knowledge.document_definitions import DocumentDefinition, canonical, names_metric
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.definition_choice import defined_words, definition_said_at
from core.query.document_calculation import _rows_counted, alike, as_read, unbound
from core.query.document_held import document_id, document_ids
from core.query.held import HeldDefinition, definition_of
from core.query.plan.held import _walk, other_number, referenced
from core.query.plan.resolve_fields import of_its_group
from core.query.same_figures import (
    conditions_alike,
    conditions_apart,
    dates_of,
    measures_alike,
    measures_apart,
)
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    DatePoint,
    Derived,
    Expression,
    FigureFormula,
    InnerQuery,
    Mapped,
    Measure,
    QuerySpec,
    column_leaves,
    condition_columns,
    made_from,
    things_asked,
)
from core.query.written_sql import OVER

type Conditions = list[Condition | ConditionTree]
type Column = tuple[str, str]

# Asked of whether a row holds a value.
_HELD = ("is null", "is not null")

# Why, beside each metric (DocumentDefinition.reasons), as a comparison by structure says it.
_ONE = "문서의 계산과 지표의 계산이 같습니다"
_TWO = "문서의 계산과 지표의 계산이 다릅니다"


def told_by_calculation(
    snapshot: KnowledgeSnapshot,
    d: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    counts: Sequence[str] = (),
) -> DocumentDefinition:
    """`d`, each metric it is pending of that its calculation tells moved to those it is
    (`equivalent`) or is not (`metrics`). `others`: the definitions it is held among. `counts`:
    metrics that may count what it names (core.knowledge.metric_names), kept where told."""
    asked = [*d.pending, *counts]
    form = as_read(snapshot, d, others) if asked and d.calculation else None
    # An average over rows that repeat what it is of is more than its own measure says.
    if form is None or (d.calculation and d.calculation.pair):
        return d
    view, valid = with_field_columns(snapshot), _valid(snapshot)
    told = {i: _is_one(view, form, valid[i], valid) for i in asked if i in valid}
    one, two = ([i for i, found in told.items() if found is x] for x in (True, False))
    return d.model_copy(
        update={
            "equivalent": [*d.equivalent, *one],
            "metrics": [*d.metrics, *two],
            "pending": [i for i in d.pending if told.get(i) is None],
            "reasons": d.reasons | dict.fromkeys(one, _ONE) | dict.fromkeys(two, _TWO),
        }
    )


def names_other_rows(
    snapshot: KnowledgeSnapshot, d: DocumentDefinition, metric: MetricKnowledge
) -> bool:
    """Whether `d`'s word names other rows than the metric's conditions keep, by what both say of
    them (its calculation, else its structure of a count): whatever is made of those rows then
    reads the word as the metric has it."""
    view = with_field_columns(snapshot)
    form = as_read(snapshot, d, snapshot._document_definitions) if d.calculation else None
    ours: Conditions = []
    if form is not None:
        ours += [form.condition] if form.kind == "condition" and form.condition else []
    elif d.structure:
        x = StructuredDefinition.model_validate(d.structure)
        if x.table and x.aggregation and _counts_rows(view, x.table, x.aggregation, x.column):
            ours += [
                Condition(table=c.table, column=c.column, op=c.op, value=c.value)
                for c in x.conditions
            ]
    ours, theirs = _met_by_both(list(_each(ours)), _kept_by(metric))
    days = dates_of(view, form) if form is not None else set()
    return bool(ours) and conditions_apart(_all(ours), _all(theirs), days)


def as_documented(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    d: DocumentDefinition,
    against: Sequence[MetricKnowledge] = (),
) -> bool:
    """Whether `spec` computes what `d` says of its word: by the id of its calculation, by a metric
    that is the same figure (`equivalent`), or as the figure of many rows it is, written out by
    hand. The rows of that are told by the columns the document or a metric it is held `against`
    keeps them by: what else a question keeps rows by is its own (the document's net sales, of
    one region). So is what else it computes, of that figure or beside it: each of its figures is
    held to the document's by itself (`_each_alone`)."""
    if document_id(d.document_id, d.word) in document_ids(spec):
        return True
    queries: list[QuerySpec | InnerQuery] = [spec, *([spec.over] if spec.over else [])]
    if any(m.metric in d.equivalent and not m.divide_by for q in queries for m in q.measures):
        return True
    form = _figure_documented(snapshot, d)
    if form is None:
        return False
    counted = [*form.measures, *(form.over.measures if form.over is not None else [])]
    told = [c for m in counted for c in m.filters] + [c for m in against for c in _kept_by(m)]
    by = {column for c in told for column in condition_columns(c)}

    def kept(q: QuerySpec | InnerQuery) -> list[Measure]:
        return [
            m
            if m.derive is not None
            else m.model_copy(
                update={
                    "filters": [
                        c for c in _each([*q.filters, *m.filters]) if by & {*condition_columns(c)}
                    ]
                }
            )
            for m in q.measures
        ]

    ways: list[tuple[list[Measure], InnerQuery | None]] = []
    if form.over is None:
        ways = [(kept(q), None) for q in queries]
    elif (inner := spec.over) is not None:
        # Of each thing, told by one of its breakdowns: any other is the question's own. One by a
        # class of the thing, or by a table there is none of, is no thing.
        shown = {x.column for x in spec.dimensions if x.table == OVER}
        tables = {t.id for t in snapshot.tables}
        for i, thing in enumerate(inner.dimensions):
            others = {f"d{k}" for k in range(len(inner.dimensions)) if k != i}
            if thing.table in tables and others <= shown:
                each = inner.model_copy(update={"dimensions": [thing], "measures": kept(inner)})
                ways.append((spec.measures, each))
    view = with_field_columns(snapshot)
    return any(
        alike(view, form.model_copy(update={"measures": figure, "over": numbers}), form)
        for measures, over in ways
        for figure, numbers in _each_alone(measures, over)
    )


def _each_alone(
    measures: Sequence[Measure], over: InnerQuery | None
) -> Iterator[tuple[list[Measure], InnerQuery | None]]:
    """Each figure of a query by itself: after those it is made of and, of one of the numbers of
    each thing (`over`), with the numbers it reads. Not one that is told by more than those
    (`_by_itself`)."""
    for at in range(len(measures)):
        if (found := _by_itself(measures, at)) is None:
            continue
        figure = [*found.values()]
        if over is None:
            yield figure, None
        elif (read := _with_its_numbers(figure, over.measures)) is not None:
            yield read[0], over.model_copy(update={"measures": read[1]})


def _by_itself(measures: Sequence[Measure], *at: int) -> dict[int, Measure] | None:
    """The figures at some places and those they are made of, by the place each was written at:
    each after the ones it reads, wherever that was, and made of them where they now stand. None
    where one is not there, is made of itself, or is told by more than its own rows
    (`_made_of`)."""
    found: dict[int, Measure] = {}
    left = sorted(made_from(measures, *at))
    while left:
        for place in left:
            derive = measures[place].derive
            if derive is None or found.keys() >= {*derive.reads()}:
                break
        else:
            return None
        made = _made_of(measures[place], [*found])
        if made is None:
            return None
        found[place] = made
        left.remove(place)
    return found if found.keys() >= {*at} else None


def _made_of(m: Measure, places: list[int]) -> Measure | None:
    """A figure made of others as made of them where they now stand, in the order of the `places`
    they had; one of rows as it is. A rate of change between two is written as the formula it is,
    as a document's words are read (core.query.written_sql). None of a metric, of a figure over
    one, and of what other groups of the answer tell too: a share of them all, a rank, the period
    before."""
    if m.metric or m.divide_by or m.gap or m.labels:
        return None
    if (d := m.derive) is None:
        return m
    if not of_its_group(d):
        return None
    if d.op == "change_rate" and d.other is not None:
        now, before = FigureFormula(measure=d.of), FigureFormula(measure=d.other)
        more = FigureFormula(op="-", left=now, right=before)
        rate = FigureFormula(op="/", left=more, right=before)
        d = Derived(op="formula", of=d.of, formula=rate)
    return m.model_copy(update={"derive": d.moved(places.index)})


def _with_its_numbers(
    figure: Sequence[Measure], numbers: Sequence[Measure]
) -> tuple[list[Measure], list[Measure]] | None:
    """A figure of the numbers of each thing, and the numbers it reads: all, where it only counts
    the things. None where one of those is not told by itself (`_by_itself`), or where it reads
    what is none of them: a column the things are gathered by."""
    figure = [m.model_copy(deep=True) for m in figure]
    read = [
        x
        for _, x in _walk(figure)
        if isinstance(x, Condition | ColumnRef | DatePoint | Mapped | Measure)
        and x.table == OVER
        and x.column
    ]
    named = {f"m{i}": i for i in range(len(numbers))}
    at = [named.get(x.column or "", -1) for x in read]
    found = _by_itself(numbers, *(at or named.values()))
    if found is None or any(m.by for m in figure):
        return None
    for x, place in zip(read, at, strict=True):
        x.column = f"m{[*found].index(place)}"
    return figure, [*found.values()]


def _figure_documented(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> HeldDefinition | None:
    """The figure of many rows `d` says its word is: as its calculation was read, else as its
    structure says it whole."""
    form = as_read(snapshot, d, snapshot._document_definitions) if d.calculation else None
    if form is not None:
        return form if form.kind == "measures" else None
    x = StructuredDefinition.model_validate(d.structure) if d.structure else None
    if x is None or not x.mapped or not x.table or x.aggregation is None:
        return None
    if x.joined != "all" or x.comparisons or x.related_rows:
        return None
    rows = [Condition(table=c.table, column=c.column, op=c.op, value=c.value) for c in x.conditions]
    own = Measure(
        label=d.word, table=x.table, aggregation=x.aggregation, column=x.column, filters=rows
    )
    return HeldDefinition(
        id=document_id(d.document_id, d.word),
        term=d.word,
        kind="measures",
        table=x.table,
        measures=[own],
        words=d.meaning,
        whole=True,
    )


@dataclass(frozen=True)
class Taken:
    """A metric a spec computes, at one of its measures (`inner`: of its `over`'s), for a word
    defined otherwise."""

    place: int
    metric: MetricKnowledge
    held: HeldDefinition
    inner: bool = False

    @property
    def at(self) -> str:
        return f"{'over.' if self.inner else ''}measures[{self.place}]"


def taken_otherwise(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    held: Mapping[str, HeldDefinition],
    question: str,
) -> list[Taken]:
    """The metrics `spec` takes for a word the question says that a person settled (definition_
    choice.defined_words: told, picked or adopted), whose definition is `held` and is another:
    referred to nowhere in it, and not left out by it (`excluded_terms`). Metrics of that word,
    by their names or as its document's definition was told from them."""
    valid = _valid(snapshot)
    queries = [(False, spec.measures), (True, spec.over.measures if spec.over else [])]
    counted = [
        (inner, i, m, valid[m.metric])
        for inner, measures in queries
        for i, m in enumerate(measures)
        if m.metric in valid
    ]
    if not counted:
        return []
    used, canon = {definition_of(i) for i in referenced(spec)}, canonical(snapshot)
    settled, view = defined_words(snapshot), with_field_columns(snapshot)
    found = []
    for d in held.values():
        word = canon(d.term)
        # One class of a definition is a condition of it, and no word of its own.
        if not d.whole or d.id != definition_of(d.id) or d.id in used or word not in settled:
            continue
        if definition_said_at(snapshot, d.term, question) is None:
            continue
        told = {
            i for x in snapshot._document_definitions if canon(x.word) == word for i in x.metrics
        }
        found += [
            Taken(i, metric, d, inner)
            for inner, i, m, metric in counted
            if d.term not in (*spec.excluded_terms, *m.excluded_terms)
            and (metric.id in told or names_metric(snapshot, metric, d.term))
            and unbound(snapshot, d) is None
            and _is_one(view, d, metric, valid, settled=True) is False
        ]
    return found


def repair(taken: Sequence[Taken]) -> str:
    """What the writer is told of the metrics it took."""
    said = [
        f"- {t.at}: the metric '{t.metric.label or t.metric.name}' is not what "
        f"'{t.held.term}' is defined as. "
        + (
            f'Compute the figure itself, with {{"definition": "{t.held.id}"}} in `filters`.'
            if t.held.kind == "condition"
            else f'Write {{"definition": "{t.held.id}"}} in its place.'
        )
        for t in taken
    ]
    return (
        "[held.metric_taken] A word whose definition is given is computed by that definition, "
        "referred to by its id, never by a metric of the same name:\n" + "\n".join(said)
    )


def applied_over(spec: QuerySpec, taken: Sequence[Taken]) -> QuerySpec | None:
    """`spec` with the one metric it takes computed as its word is defined, by the definition's
    id: the definition's own number in its place, or the metric's figure of the definition's
    rows. None of several, of a share (which of its two figures the rows are of is not said),
    and of one said with what no reference is."""
    if len(taken) != 1:
        return None
    [t] = taken
    query = spec.over if t.inner and spec.over is not None else spec
    written = query.measures[t.place]
    if t.held.kind == "measures":
        figure = written.model_copy(update={"metric": None, "definition": t.held.id})
        if other_number(figure, t.held):
            return None
    elif t.metric.divide_by:
        return None
    else:
        rows = [*written.filters, ConditionTree(definition=t.held.id)]
        figure = written.model_copy(
            update={
                "metric": None,
                "table": t.metric.table,
                "aggregation": t.metric.aggregation,
                "column": t.metric.target_column,
                "filters": rows,
            }
        )
    measures = [figure if i == t.place else m for i, m in enumerate(query.measures)]
    computed = query.model_copy(update={"measures": measures})
    return (
        computed if isinstance(computed, QuerySpec) else spec.model_copy(update={"over": computed})
    )


def _valid(snapshot: KnowledgeSnapshot) -> dict[str, MetricKnowledge]:
    return {m.id: m for m in snapshot.metrics if m.status == "valid"}


def _is_one(
    view: KnowledgeSnapshot,
    form: HeldDefinition,
    metric: MetricKnowledge,
    valid: Mapping[str, MetricKnowledge],
    settled: bool = False,
) -> bool | None:
    """Whether the metric computes what the definition does; None where it is not told here. Two
    where they mean two things (module docstring); of a word that is `settled`, whatever the
    metric leaves out of its definition. `view`: with its JSON columns' fields as columns."""
    days, figure = dates_of(view, form), _figure_of(metric, valid)
    # Of the rows before the day one is counted from, a metric says what its document does not.
    alike = True if form.since is None else False if settled else None
    if form.kind == "condition" and figure and form.table == metric.table:
        # A count of the rows is what the word says of them. Another figure of them says it as
        # well as far as it says which they are.
        counted = not metric.divide_by and _counts_rows(
            view, metric.table, metric.aggregation, metric.target_column
        )
        every = _each([form.condition] if form.condition is not None else [])
        # (What a thing's rows elsewhere come to is told by none of its own.)
        ours = [c for c in every if not any(True for _ in things_asked(c))]
        theirs = list(_each(figure[0].filters))
        by_their_rows = bool(form.of_things())
        if not by_their_rows and _alike(ours, theirs, days):
            return alike if counted else None
        if not settled:
            ours, theirs = _met_by_both(ours, theirs)
        elif not theirs:
            return False if counted else None
        elif by_their_rows:
            return False
        return False if ours and conditions_apart(_all(ours), _all(theirs), days) else None
    if form.kind != "measures" or not figure:
        return None
    one, other = ([_rows_counted(view, m) for m in x] for x in (form.measures, figure))
    if {m.table for m in one if not m.derive} != {m.table for m in other if not m.derive}:
        return None
    if measures_alike(one, other, days):
        return alike
    if _taken(one) != _taken(other):
        return None
    told = (one, other) if settled else _of_both(one, other)
    return False if told and measures_apart(*told, days) else None


def _alike(ours: Conditions, theirs: Conditions, days: frozenset[Column]) -> bool:
    return bool(ours and theirs) and conditions_alike(_all(ours), _all(theirs), days)


def _all(conditions: Conditions) -> Condition | ConditionTree:
    return conditions[0] if len(conditions) == 1 else ConditionTree(all_of=conditions)


def _each(conditions: Iterable[Condition | ConditionTree]) -> Iterator[Condition | ConditionTree]:
    """The conditions a row of these meets, each by itself."""
    for c in conditions:
        if isinstance(c, ConditionTree) and c.all_of:
            yield from _each(c.all_of)
        elif isinstance(c, ConditionTree) and c.none_of:
            yield from (ConditionTree(none_of=[x]) for x in c.none_of)
        else:
            yield c


def _met_by_both(ours: Conditions, theirs: Conditions) -> tuple[Conditions, Conditions]:
    """What each side keeps rows by that the other keeps them by too, and so may mean another
    thing by: not a condition on columns the other says nothing of, nor one that a row holds a
    value there, where the other asks nothing of that."""

    def left(mine: Conditions, other: Conditions) -> Conditions:
        asked = {(c.table, c.column) for c in column_leaves(other) if c.op in _HELD}
        return [
            c
            for c in mine
            if not (
                isinstance(c, Condition)
                and c.op == "is not null"
                and (c.table, c.column) not in asked
            )
        ]

    def shared(mine: Conditions, other: Conditions) -> Conditions:
        read = {column for c in other for column in condition_columns(c)}
        return [c for c in mine if read & {*condition_columns(c)}]

    ours, theirs = left(ours, theirs), left(theirs, ours)
    return shared(ours, theirs), shared(theirs, ours)


def _of_both(
    ours: Sequence[Measure], theirs: Sequence[Measure]
) -> tuple[list[Measure], list[Measure]] | None:
    """Two figures by what they both say (`_met_by_both`), of all the figures each is made of;
    None where a number of a row is told by a condition the other says nothing of."""
    said = [[c for m in x for c in _each(m.filters)] for x in (ours, theirs)]
    told = [[c for m in x for c in _told_apart(m.expression)] for x in (ours, theirs)]
    kept = _met_by_both([*said[0], *told[0]], [*said[1], *told[1]])
    if any(c not in of for x, of in zip(told, kept, strict=True) for c in x):
        return None
    one, other = (
        [m.model_copy(update={"filters": [c for c in _each(m.filters) if c in of]}) for m in x]
        for x, of in zip((ours, theirs), kept, strict=True)
    )
    return one, other


def _kept_by(m: MetricKnowledge) -> Conditions:
    return [Condition(table=m.table, column=f.column, op=f.op, value=f.value) for f in m.filters]


def _figure_of(metric: MetricKnowledge, valid: Mapping[str, MetricKnowledge]) -> list[Measure]:
    """A metric as the figures it is made of, its own last; none where what it is divided by is
    not there."""

    def counted(m: MetricKnowledge) -> Measure:
        return Measure(
            label=m.name,
            table=m.table,
            aggregation=m.aggregation,
            column=m.target_column,
            filters=_kept_by(m),
        )

    if not metric.divide_by:
        return [counted(metric)]
    if metric.divide_by not in valid:
        return []
    share = Measure(label=metric.name, derive=Derived(op="ratio", of=0, other=1))
    return [counted(metric), counted(valid[metric.divide_by]), share]


def _taken(measures: Sequence[Measure]) -> set[tuple[str | None, str]]:
    """The columns whose values the figures add, average or tell apart: not those that only say
    which rows."""
    found: set[tuple[str | None, str]] = set()
    for m in measures:
        if m.column is not None:
            found.add((m.table, m.column))
        if m.between is not None:
            found |= {(p.table, p.column) for p in (m.between.start, m.between.end)}
        found.update(_values(m.expression))
    return found


def _values(e: Expression | None) -> Iterator[tuple[str, str]]:
    """The columns a number of a row is made of, in no condition of it."""
    if e is None:
        return
    if e.case is None:
        made_of = [x for x in (e.left, e.right, e.sqrt, *e.applied_to()) if x is not None]
        yield from () if made_of else e.columns()
        for part in made_of:
            yield from _values(part)
        return
    for branch in e.case.branches:
        yield from _values(branch.then)
    yield from _values(e.case.otherwise)


def _told_apart(e: Expression | None) -> Iterator[Condition | ConditionTree]:
    """The conditions a number of a row is told by."""
    if e is None:
        return
    for branch in e.case.branches if e.case is not None else ():
        yield branch.when
        yield from _told_apart(branch.then)
    otherwise = e.case.otherwise if e.case is not None else None
    for part in (e.left, e.right, e.sqrt, *e.applied_to(), otherwise):
        yield from _told_apart(part)
