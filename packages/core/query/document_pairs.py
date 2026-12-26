"""A document's average of its subjects' values, over rows that repeat a subject in a group.

"The average age of a site's patients" averages a table of one row a patient; which patients
a site has is told by another table's rows (its visits), and one names the same patient at the
same site several times. What a repeated patient weighs there is a business decision: its
document says it (the calculation's `pair`), or its owner decided it (calculation_review). It
is never inferred from a short path, nor from today's row counts.

A question asking such an average for those groups is counted over the linking rows
(`paired_request`): its measure reads the subject's value through the link's reference and
says how a repeated subject counts (spec Repeats), and every other column the question reads
is reached from the link as it was from the subject. The question itself stays as asked: its
order, its first n, its conditions and the figures beside the average are planned as any
other's (plan/repeats.py). A question naming no such group is answered with the document's own
average, unchanged: another breakdown was not decided. What cannot be counted so is not
planned (plan.unplanned: a later path is told what was settled, `how_counted`), never counted
another way.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from core.knowledge.document_definitions import QUOTED, DocumentDefinition, PairBinding, PairWords
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot, TermKnowledge
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.sql import row_rules, rule_scope
from core.query.document_calculation import as_read
from core.query.document_held import document_id
from core.query.group_evidence import verified_reference
from core.query.held import HeldDefinition, split_tag, tag_of
from core.query.notes import Note, note
from core.query.pair_evidence import identifies
from core.query.plan import PlanRefusal, compile_plan
from core.query.plan.errors import Unsupported
from core.query.plan.held import placed
from core.query.plan.resolve_fields import time_of
from core.query.plan.resolve_tables import candidate_paths, relationships
from core.query.spec import (
    ColumnRef,
    Condition,
    Dimension,
    Expression,
    InnerQuery,
    Mapped,
    Measure,
    QuerySpec,
    Repeats,
)

# Rows a question picks by its counted table's own subject or dates (or one by one,
# top.rows): what they say of the subject's rows is not what they say of the link's.
_OF_THE_COUNTED = ("windows", "rows_in", "during", "near", "funnel")
# The same said beside the average alone.
_OF_ITS_ROWS = ("window", "rows_in")


def definition_basis(definition: DocumentDefinition) -> str:
    """Include evidence: a change to the words can leave the numeric formula intact."""
    return fingerprint(
        [
            definition.document_id,
            definition.word,
            definition.meaning,
            definition.formula,
            definition.quotes,
            definition.citations,
            definition.calculation.model_dump(mode="json", exclude={"pair"})
            if definition.calculation
            else None,
        ]
    )


@dataclass(frozen=True)
class LinkedAverage:
    """A document's average counted over the rows linking its subjects to groups."""

    # As the document gives it, one row a subject, and over the link's rows.
    source: HeldDefinition
    counted: HeldDefinition
    # The linking table, its reference to the subject (by which join) and to the group.
    link: str
    subject: str
    relation: str
    group: str
    # The group's own table, its key and the join the link reaches it by, where one is proven.
    owner: tuple[str, str, str] | None = None

    @property
    def route(self) -> tuple[object, ...]:
        return self.link, self.subject, self.relation, self.group, self.owner


def average_over_links(
    view: KnowledgeSnapshot,
    definition: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    *,
    link: str,
    subject: str,
    relation: str,
    group: str,
    count: Literal["once", "each"],
    group_relation: str | None = None,
) -> LinkedAverage | None:
    """Only an unfiltered average of one column, of subjects one verified reference reaches;
    counted at each link, only where a link is told from the others by a key of its own."""
    read = definition.calculation
    if definition.metrics or definition.terms or read is None or read.why or read.lacks:
        return None
    source = as_read(view, definition, others)
    # One counted from a day on is told of the subject's rows, never of the links'.
    if source is None or source.since is not None or len(source.measures) != 1:
        return None
    average = source.measures[0]
    if not average.column or average != Measure(
        table=source.table, aggregation="avg", column=average.column, label=average.label
    ):
        return None
    tables = {t.id: t for t in view.tables}
    edge = next((j for j in view.joins if j.id == relation), None)
    parent, child = tables.get(source.table), tables.get(link)
    if edge is None or parent is None or child is None or subject == group:
        return None
    if not verified_reference(view, edge, parent, child) or edge.pairs[0][0] != subject:
        return None
    if not any(c.name == group and c.role == "identifier" for c in child.columns):
        return None
    if count == "each" and (
        not child.key_verified
        or len(child.key_columns) != 1
        or child.key_columns[0] in (subject, group)
        or not any(c.name == child.key_columns[0] for c in child.columns)
    ):
        return None
    value = ColumnRef(table=parent.id, column=average.column, via=[edge.id])
    counted = Measure(
        table=child.id,
        aggregation="avg",
        expression=Expression(column=value),
        label=average.label,
        repeats=Repeats(subject=subject, count=count),
    )
    owners = [
        (e.parent_table, e.pairs[0][1], e.id)
        for e in view.joins
        if e.child_table == link
        and (group_relation is None or e.id == group_relation)
        and e.parent_table in tables
        and verified_reference(view, e, tables[e.parent_table], child)
        and e.pairs[0][0] == group
    ]
    return LinkedAverage(
        source=source,
        counted=source.model_copy(update={"table": child.id, "measures": [counted]}),
        link=child.id,
        subject=subject,
        relation=edge.id,
        group=group,
        owner=owners[0] if len(owners) == 1 else None,
    )


def computes(view: KnowledgeSnapshot, average: LinkedAverage) -> bool:
    """Whether the compiler computes the average for each of its groups."""
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(definition=average.counted.id, label=average.counted.term)],
        dimensions=[Dimension(table=average.link, column=average.group, label=average.group)],
    )
    try:
        compile_plan(
            with_field_columns(view), placed(asked, {average.counted.id: average.counted}).spec
        )
    except PlanRefusal:
        return False
    return True


def bind_pair(
    view: KnowledgeSnapshot,
    definition: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    words: PairWords,
) -> PairBinding | None:
    """Bind a single, complete citation and one verified link. No path ranking."""
    found = _verified_pair(view, definition, others, words)
    return found[0] if found and computes(view, found[1]) else None


def _verified_pair(
    view: KnowledgeSnapshot,
    definition: DocumentDefinition,
    others: Sequence[DocumentDefinition],
    words: PairWords,
) -> tuple[PairBinding, LinkedAverage] | None:
    read = definition.calculation
    if (
        words.quote not in definition.quotes
        or len(words.quote) >= QUOTED
        or not read
        or not read.held
        or not identifies(view, read.held.get("table", ""), words)
    ):
        return None
    links = [
        edge
        for edge in view.joins
        if edge.child_table == words.table
        and edge.parent_table == read.held.get("table")
        and len(edge.pairs) == 1
        and edge.pairs[0][0] == words.subject_reference
    ]
    if len(links) != 1:
        return None
    average = average_over_links(
        view,
        definition,
        others,
        link=words.table,
        subject=words.subject_reference,
        relation=links[0].id,
        group=words.group_key,
        count="once",
    )
    if average is None:
        return None
    binding = PairBinding(
        words=words,
        relation=links[0].id,
        subject_key=links[0].pairs[0][1],
        basis=definition_basis(definition),
    )
    return binding, average


def linked_average(
    view: KnowledgeSnapshot, d: DocumentDefinition, others: Sequence[DocumentDefinition]
) -> LinkedAverage | None:
    """The definition over the rows that repeat its subjects, each counted as its document
    says or its owner decided; none where neither did, or what they said of no longer holds
    of the knowledge as `view` holds it."""
    from core.query.calculation_review import current_weight

    pair = d.calculation.pair if d.calculation else None
    if pair is not None:
        found = _verified_pair(view, d, others, pair.words)
        return found[1] if found and found[0] == pair else None
    if d._weight is None or not current_weight(view, d):
        return None
    route = d._weight.route
    return average_over_links(
        view,
        d,
        others,
        link=route.table,
        subject=route.subject_reference,
        relation=route.relation,
        group=route.group_key,
        count=d._weight.policy,
        group_relation=route.group_relation,
    )


def _settled(d: DocumentDefinition) -> bool:
    return d._weight is not None or bool(d.calculation and d.calculation.pair)


def how_counted(
    view: KnowledgeSnapshot, term: TermKnowledge, column: Callable[[str, str], str]
) -> str:
    """What was settled of a repeated subject in a document's average, for a path writing its
    own query (`column` names a column there), or nothing."""
    for d in view._document_definitions:
        if (
            not _settled(d)
            or term.term != d.word
            or term.source != f"document:{d.document_id}"
            or (average := linked_average(view, d, view._document_definitions)) is None
        ):
            continue
        group, subject = (column(average.link, c) for c in (average.group, average.subject))
        repeats = average.counted.measures[0].repeats
        if repeats is not None and repeats.count == "once":
            return f"For each {group}, a {subject} repeated on several rows counts once."
        return f"For each {group}, a {subject} counts at every row naming it."
    return ""


def repeat_notes(view: KnowledgeSnapshot, spec: QuerySpec | None) -> list[Note]:
    """How an answer's document averages counted a subject its rows repeat, and who settled
    it: the document, or its owner."""
    found = []
    tables = {t.id: t for t in view.tables}
    for m in (spec.over or spec).measures if spec is not None else []:
        key = _defined(m)
        link = tables.get(m.table or "")
        if m.repeats is None or key is None or link is None:
            continue
        for d in view._document_definitions:
            average = (
                linked_average(view, d, view._document_definitions)
                if document_id(d.document_id, d.word) == key
                else None
            )
            if average is None or average.link != link.id:
                continue
            labels = {c.name: c.label or c.name for c in link.columns}
            by = "document" if d.calculation and d.calculation.pair else "owner"
            found.append(
                note(
                    f"figure.repeated_{m.repeats.count}",
                    word=d.word,
                    group=labels[average.group],
                    subject=labels[average.subject],
                    by=note(f"figure.repeated_by_{by}"),
                )
            )
            break
    return found


# A question asking for the groups.


def _defined(m: Measure) -> str | None:
    """The definition a measure is: referred to, or expanded from (its tag)."""
    if m.definition is not None:
        return m.definition
    tag = tag_of(m)
    return split_tag(tag)[0] if tag and "#" not in tag else None


def _asks_group(
    view: KnowledgeSnapshot, rows: QuerySpec | InnerQuery, average: LinkedAverage, m: Measure
) -> bool:
    """Whether `m`, the average as the question asks it, is one group's: broken down by the
    group, by the name of it, or kept to one of them, by the question or beside it alone."""
    names: dict[tuple[str, str], list[str]] = {(average.link, average.group): []}
    if average.owner is not None:
        table, key, relation = average.owner
        owner = next(t for t in view.tables if t.id == table)
        for column in {key, owner.names.get(key, key)}:
            names[table, column] = [relation]

    def named(node: Condition | Dimension) -> bool:
        route = names.get((node.table, node.column))
        return route is not None and (not node.via or node.via == route)

    def one(c: Any) -> bool:
        if not isinstance(c, Condition) or c.op not in ("=", "in") or c.code_set:
            return False
        return bool(c.value) and (isinstance(c.value, str) or len(c.value) == 1)

    return any(
        named(d)
        for d in rows.dimensions
        if not (d.bins or d.labels or d.definition or d.rows_in or d.membership or d.time_grain)
    ) or any(named(c) for c in (*rows.filters, *m.filters) if one(c) and isinstance(c, Condition))


def _path(
    view: KnowledgeSnapshot,
    average: LinkedAverage,
    node: Condition | ColumnRef | Mapped | Dimension,
    refused: Unsupported,
) -> list[str]:
    """How a link's row reaches the column a subject's row read. The subject's own path,
    after the link's reference to it; the link's own where a subject reaches no such table.
    Where both reach it apart (a region of the patient, one of the site), nothing chose."""
    parent = average.source.table
    if node.via:
        first = next((j.child_table for j in view.joins if j.id == node.via[0]), None)
        if first == average.link:
            return node.via
        if first == parent:
            return [average.relation, *node.via]
        raise refused
    if node.table == average.link:
        return []
    if node.table == parent:
        return [average.relation]
    own = candidate_paths(view, parent, node.table)
    if not own:
        owner = average.owner
        return [owner[2]] if owner is not None and node.table == owner[0] else []
    through = [average.relation, *own[0]]
    from_link = relationships(view, average.link, node.table)
    # Of the link's own ways there, the one through the subject alone, or others found to
    # reach the same row as it.
    if len(own) == 1 and all(through in [[j.id for j in c] for c in g] for g in from_link):
        return through
    raise refused


def _rewritten(value: Any, path: Callable[[Any], list[str]]) -> Any:
    """`value` with the path of each column it names, but in what the code expands again from
    a definition (its tag); the same object where nothing changed."""
    if isinstance(value, BaseModel):
        if getattr(value, "held", None) is not None:
            return value
        update: dict[str, Any] = {}
        if isinstance(value, Condition | ColumnRef | Mapped | Dimension) and value.column:
            found = path(value)
            if found != value.via:
                update["via"] = found
        for name in type(value).model_fields:
            old = getattr(value, name)
            new = _rewritten(old, path)
            if new is not old:
                update[name] = new
        return value.model_copy(update=update) if update else value
    if isinstance(value, list):
        items = [_rewritten(x, path) for x in value]
        return items if any(a is not b for a, b in zip(items, value, strict=True)) else value
    return value


def _counts_subjects(view: KnowledgeSnapshot, average: LinkedAverage, m: Measure) -> bool:
    """A figure of the subjects' table that is how many of them there are."""
    parent = next(t for t in view.tables if t.id == average.source.table)
    shown = {"label": m.label, "decimals": m.decimals, "stated": m.stated}
    rows = Measure(table=parent.id, aggregation="count", **shown)
    keys = [
        Measure(table=parent.id, aggregation="count_distinct", column=k, **shown)
        for k in parent.key_columns
    ]
    return m == rows or m in keys


def _computed(held: HeldDefinition) -> object:
    """What a definition computes, whatever it calls its figures."""
    shown = {"label", "decimals"}
    return held.table, [m.model_dump(mode="json", exclude=shown) for m in held.measures]


def _dated_by_links(
    view: KnowledgeSnapshot, spec: QuerySpec, rows: QuerySpec | InnerQuery, average: LinkedAverage
) -> bool:
    """Whether a period the question names is one of the link's rows: of their date it names,
    or of no named date where the subject has none of its own to be read by."""
    period = spec.period or rows.period
    if period is None and spec.period_relative is None:
        return True
    if period is not None and period.column and period.column.table == average.link:
        return True
    parent = next(t for t in view.tables if t.id == average.source.table)
    return time_of(spec, parent, None) == (None, [])


def _ruled_by_links(view: KnowledgeSnapshot, average: LinkedAverage) -> bool:
    """Whether the link's rows leave out every subject its own table does. A rule about the
    subject itself is theirs too (row_rules' inherited); one about its rows alone (a cancelled
    order: rule_scope) is not, and the document's average is without those rows."""
    tables = {t.id: t for t in view.tables}
    parent = tables[average.source.table]
    rules = row_rules(view, parent)
    marking = {parent.id} if rules.own else set()
    marking |= {t.id for i in rules.inherited for t in i.marks}
    carried = {
        t.id
        for i in row_rules(view, tables[average.link]).inherited
        if i.joins[0].id == average.relation
        for t in i.marks
    }
    return marking <= carried and all(rule_scope(parent, c) == "entity" for c, _ in rules.own)


def paired_request(
    view: KnowledgeSnapshot, spec: QuerySpec, held: dict[str, HeldDefinition]
) -> tuple[QuerySpec, dict[str, HeldDefinition]]:
    """`spec` with each document average it asks for its groups counted over the rows that
    repeat its subjects (module doc), and the definitions it is then expanded from; both as
    they are for any other question. Raises Unsupported where it cannot be counted so."""
    documents = view._document_definitions
    rows = spec.over or spec
    asked = [key for m in rows.measures if (key := _defined(m)) is not None and key in held]
    averages: dict[str, LinkedAverage] = {}
    for d in documents if asked else []:
        key = document_id(d.document_id, d.word)
        if key not in asked or key in averages or not _settled(d):
            continue
        average = linked_average(view, d, documents)
        # Of one document's two readings of the word, the one this question computes.
        if average is not None and _computed(average.source) == _computed(held[key]):
            averages[key] = average
    if not averages:
        return spec, held
    at = next(i for i, m in enumerate(rows.measures) if _defined(m) in averages)
    average = averages[_defined(rows.measures[at]) or ""]
    of_groups = [
        _asks_group(view, rows, average, m) for m in rows.measures if _defined(m) in averages
    ]
    if not any(of_groups):
        # A question changed from one that asked for them: read from the subject again.
        def back(node: Any) -> list[str]:
            return node.via[1:] if node.via[:1] == [average.relation] else node.via

        return _with(spec, _paths(rows, back, averages)), held
    refused = Unsupported("plan.unplanned", field=f"measures[{at}].repeats")
    if (
        # One of a group beside one of every subject: the definition is counted one way.
        not all(of_groups)
        or any(a.route != average.route for a in averages.values())
        or any(
            getattr(m, n) for m in rows.measures if _defined(m) in averages for n in _OF_ITS_ROWS
        )
        or any(getattr(rows, name, None) for name in _OF_THE_COUNTED)
        or (rows.top is not None and rows.top.rows)
        or not _dated_by_links(view, spec, rows, average)
        or not _ruled_by_links(view, average)
    ):
        raise refused
    subjects = average.source.table
    measures = []
    for m in rows.measures:
        if _counts_subjects(view, average, m):
            of_link = {"table": average.link, "aggregation": "count_distinct"}
            m = m.model_copy(update={**of_link, "column": average.subject})
        elif _defined(m) is None and m.table == subjects:
            raise refused
        measures.append(m)
    rows = rows.model_copy(update={"measures": measures})
    found = _paths(rows, lambda node: _path(view, average, node, refused), averages)
    dimensions = [
        d.model_copy(update={"table": average.link})
        if (d.labels or d.definition) and d.table == subjects
        else d
        for d in found.dimensions
    ]
    found = found.model_copy(update={"dimensions": dimensions})
    return _with(spec, found), {**held, **{key: a.counted for key, a in averages.items()}}


def _paths[T: QuerySpec | InnerQuery](
    rows: T, path: Callable[[Any], list[str]], averages: Mapping[str, LinkedAverage]
) -> T:
    """`rows` with its breakdowns and conditions reached so, those said beside a reference to
    one of `averages` too: a condition of any other figure is of its own rows."""
    changed = {name: _rewritten(getattr(rows, name), path) for name in ("dimensions", "filters")}
    changed["measures"] = [
        m.model_copy(update={"filters": _rewritten(m.filters, path)})
        if m.filters and _defined(m) in averages
        else m
        for m in rows.measures
    ]
    return rows.model_copy(update=changed)


def _with(spec: QuerySpec, rows: QuerySpec | InnerQuery) -> QuerySpec:
    if isinstance(rows, QuerySpec):
        return rows
    return spec.model_copy(update={"over": rows})
