"""The rows a document says are in no figure of the business, left out by code wherever a question
counts them.

"A ticket printed for a rehearsal is in none of our figures" was read with its document, and is
carried out where the calculations read with it and the data bear it out (core.query.
document_uncounted, Uncounted.upheld). Which of a question's figures it touches is then told by what
each counts, never by the question's words: every place where its spec counts rows is found
(core.query.rows_counted), and of each that counts rows of a table those calculations count without
them (Uncounted.tables), one thing is so (`_Read.state`):

- `out`: what is said of its rows lets none of those in, whoever wrote it;
- `named`: its rows are named by a key, one by one. What a person asks of a row by its number is
  what that row holds;
- `open`: it counts them.

A list of rows counts none: what is asked of each of them is shown of each. What each of them comes
to is a figure all the same (RowsIn.having). Rows elsewhere that the counted rows are kept by, or
told apart by, are those rows' own ("the tickets that were handed in at the door"): where the ones
counted leave the rule's rows out, no row elsewhere is of one left out (`_Read.asked_of`).

A question about those rows themselves ("how many were printed for rehearsals") is not answered by
leaving them out. It is one where its spec says so (`_Read.asks`): its conditions are of them alone,
or name a value that, of the rows holding it, only they have; it is broken down by the column that
tells them, or counts the different values of it, or reads its day; or it reads, in any way but as
missing, a column that none but they have a value in (RowsOut.only: the day one was called off).
What is not computed of a condition here is as its writer wrote it. So is one whose writer says so:
asked once of a rule that is open and that nothing says the question is of (`asked_back`), it lists
the rule's id among what it leaves out (QuerySpec.excluded_terms). What it writes then is read for
that alone, for a whole spec written again may differ in anything: the first reading goes on, but
where the second is of those rows by itself, or holds a rule that the code can put nowhere in the
first (`settled`).

Else code leaves them out (`with_left_out`): of every figure of the query that counts them where all
of them do and by one relation, else of each figure that does; of the rows elsewhere of the rule's
own table a thing is kept by. What is written is then read again as it was the first time, and a
place that still counts them is not answered (`Unheld`): nor is one no condition is put at (what a
ratio is divided by alone, the rows a definition reads elsewhere, a date picked among those rows,
one row taken of each thing where the one taken may be one of them), nor one whose relation to
those rows, or whose column of them, the knowledge no longer has. A later path, which writes its own
query and is given the rule's words, answers it as before.

What the code left out of an answer stays in what the writer of the next question is shown of it,
a condition as any other, so that "with those counted too" says something (`shown`); the rule's id
does not. A follow-up that keeps it is told of it as the answer before was, and one that edits an
answer whose question was of those rows is of them too, unless it says it changed that (`Behind`).
"""

import json
import logging
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from functools import cached_property
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from pydantic import BaseModel

from core.knowledge.identifiers import canonical_tables
from core.knowledge.json_columns import field_names
from core.knowledge.labels import note_names
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.prompts import text
from core.query.document_uncounted import Rows, Uncounted
from core.query.held import held_in
from core.query.notes import Note, note
from core.query.plan.errors import PlanRefusal
from core.query.plan.expression import bound_condition
from core.query.plan.held import placed as definitions_placed
from core.query.plan.render import condition_said
from core.query.plan.resolve_fields import rows_in
from core.query.repeated_rows import _LETTERS, held_statements, unheld_but, without_once
from core.query.rows_counted import (
    ITSELF,
    At,
    Path,
    Place,
    Relation,
    Relations,
    firm,
    level_of,
    places,
    rows_elsewhere,
)
from core.query.rows_named import Named, leaves
from core.query.rules_unheld import OUT_ID, RuleUnheld
from core.query.spec import (
    CaseBranch,
    ColumnRef,
    Condition,
    ConditionTree,
    DatePoint,
    Dimension,
    During,
    Expression,
    Funnel,
    LabelBranch,
    Mapped,
    Measure,
    QuerySpec,
    RowsIn,
    condition_columns,
    one_rows,
    things_asked,
    with_columns,
)

if TYPE_CHECKING:
    from core.query.engines import Authored

log = logging.getLogger(__name__)

type Column = tuple[str, str]
type State = Literal["out", "named", "open"]
# What a spec is to a rule: it counts none of its rows (or names each by its key), leaves them out,
# and by what the code put there, is of those rows, sets the rule aside, or counts them.
type Verdict = Literal["untouched", "out", "placed", "asked", "aside", "open"]

# Of a column, a number made of its values and no more: every other reads the values themselves.
_NUMBERS = frozenset(
    {
        *("sum", "avg", "min", "max", "median", "p90", "p95", "p99", "made"),
        *("var_pop", "var_samp", "stddev_pop", "stddev_samp"),
    }
)


class LeftOut(BaseModel):
    """A rule of a document, as a question is given it (documents.evidence.GivenRule.uncounted)."""

    document_id: str
    document: str
    rule: Uncounted

    @cached_property
    def id(self) -> str:
        """What it goes by in a spec, the same in every question and of every statement that says
        it of these rows."""
        said = fingerprint(["uncounted", _shape(self.rule.out)])
        return OUT_ID + said[:8].translate(_LETTERS)

    @property
    def table(self) -> str:
        return self.rule.table

    def reaches(self, other: LeftOut) -> bool:
        """Whether all that is counted without another rule's rows is counted without this one's."""
        return all(t in self.rule.tables for t in other.rule.tables)

    @cached_property
    def own(self) -> frozenset[Column]:
        """The columns that tell the rows left out."""
        return frozenset(condition_columns(self.rule.out))

    @cached_property
    def only(self) -> frozenset[Column]:
        """Those that no row but they has a value in."""
        data = self.rule.data
        return frozenset((self.table, name) for name in (data.only if data is not None else ()))

    @cached_property
    def missing(self) -> frozenset[Column]:
        """Of `own`, those told by holding no value and by nothing else: what a question reads of
        such a column, or is broken down by, is of every row but they."""
        said = [((x.table, x.column), _of_no_value(x, so)) for x, so in leaves([self.rule.out])]
        by_value = {c for c, none in said if not none}
        return frozenset({c for c, none in said if none} - by_value)


class Unheld(RuleUnheld):
    """A rule touches the question's figure and is not certain to be held (`rule`)."""

    def __init__(self, rule: LeftOut, why: str):
        super().__init__(why, rule.rule.quote)
        self.rule = rule


class Kept(NamedTuple):
    """A spec with the rows its rules leave out of it left out (`with_left_out`): the rules it was
    counted by, `now` those the code put there this time, and those its question is of."""

    spec: QuerySpec
    placed: tuple[LeftOut, ...] = ()
    aside: tuple[LeftOut, ...] = ()
    now: tuple[LeftOut, ...] = ()


class Behind(NamedTuple):
    """What was settled of the rules before a reading, by their ids: those the answer it edits was
    counted by, and those its question is of."""

    counted: frozenset[str] = frozenset()
    aside: frozenset[str] = frozenset()


_NOTHING = Behind()


def behind(
    edited: QuerySpec | None, changed: Iterable[str] = (), said: Iterable[str] = ()
) -> Behind:
    """What was settled before a reading that edits the answer of the spec `edited` (None: it edits
    none). `changed`: what its writer says it changed of that spec, in its words, in which a rule
    set aside there is named where it no longer is. `said`: the rules it said this question is of
    when it was asked of them."""
    if edited is None:
        return Behind(aside=frozenset(said))
    words = "\n".join(changed)
    kept = {i for i in _set_aside(edited) if i not in words}
    return Behind(frozenset(edited.counted_once), frozenset({*kept, *said}))


def carried(snapshot: KnowledgeSnapshot) -> list[LeftOut]:
    """The rules code holds for a question read on `snapshot`, each once, but one whose rows the
    others leave out already of all it is counted by: what a document says of blank sheets and of
    trial ones, its summary says of both."""
    rules = list(_by_id(snapshot).values())
    named = Named(snapshot)
    for rule in rules[::-1]:
        others = [x.rule.out for x in rules if x is not rule and x.reaches(rule)]
        if others and named.some(rule.rule.out, ConditionTree(none_of=others)) is False:
            rules.remove(rule)
    return rules


def _stated(snapshot: KnowledgeSnapshot) -> list[LeftOut]:
    """What each statement of its documents given with a question says of rows in no figure, where
    code holds it: not one that code counts rows once by (repeated_rows)."""
    once = held_statements(snapshot)
    return [
        one
        for given in snapshot._document_rules
        for one in getattr(given, "uncounted", ())
        if one.rule.upheld and (one.document_id, one.rule.statement) not in once
    ]


def _by_id(snapshot: KnowledgeSnapshot) -> dict[str, LeftOut]:
    """Those statements by the rows they are of: the first that says so of each, counted by all
    that is counted without them by any."""
    found: dict[str, LeftOut] = {}
    for one in _stated(snapshot):
        first = found.setdefault(one.id, one)
        counted = first.rule.tables
        if more := [t for t in one.rule.tables if t.table not in {c.table for c in counted}]:
            rule = first.rule.model_copy(update={"tables": [*counted, *more]})
            found[one.id] = first.model_copy(update={"rule": rule})
    return found


def told_here(snapshot: KnowledgeSnapshot, rule: LeftOut) -> bool:
    """Whether the knowledge has every column that tells a rule's rows, or the one whose objects
    hold it as a field. One it has not may be one that is not this person's to see: it is named to
    no one, no writer of a query either."""
    of = [t for t in snapshot.tables if t.id == rule.table]
    names = {n for t in of for n in (*(c.name for c in t.columns), *field_names(t))}
    return {name for _, name in rule.own} <= names


def keys_of(snapshot: KnowledgeSnapshot, table: str) -> set[str]:
    """The columns each of which tells one row of a table from every other."""
    of = snapshot.table(table)
    own = [of.key_columns] if of.key_verified else []
    return {name for names in (*own, *of.unique_sets) if len(names) == 1 for name in names}


# ---- what a spec is to a rule ----------------------------------------------------------------


class _Read:
    """A spec as its definitions compute it, and each place where it counts rows."""

    def __init__(self, snapshot: KnowledgeSnapshot, spec: QuerySpec):
        self.snapshot = snapshot
        self.spec = without_once(snapshot, spec)
        self.whole = definitions_placed(self.spec, held_in(snapshot), snapshot=snapshot).spec
        self.metrics = {m.id: m for m in snapshot.metrics}
        self.relations = Relations(snapshot)
        self.every = places(self.metrics, self.whole)
        figures = self.whole.measures or self.whole.funnel
        each = {at for at, r in rows_elsewhere(self.whole) if r.having is not None}
        self.counted = [p for p in self.every if figures or (p.kind == "kept" and p.at in each)]
        self.named = Named(snapshot)
        # What a condition asks of a thing's rows is read apart from the condition: as itself.
        self.parts = [self.whole, *things_asked(self.whole)]

    # -- each place

    def touched(self, rule: LeftOut) -> list[tuple[Place, Relation, State]]:
        """The places that count rows of a table the calculations count without the rule's, by the
        relation those rows reach its own by, and what each is to it. Raises Unheld where the
        knowledge has none, or not the columns that tell them."""
        by_table = {t.table: t.via for t in rule.rule.tables}
        found = []
        for place in self.counted:
            if place.table not in by_table:
                continue
            by: Relation | None = ITSELF
            if place.table != rule.table:
                by = self.relations.by(place.table, rule.table, by_table[place.table])
            if by is None:
                raise Unheld(rule, "no one relation to the rows left out")
            if not told_here(self.snapshot, rule):
                raise Unheld(rule, "a column of the rows left out is not there")
            found.append((place, by, self.state(rule, place, by)))
        if found and self.whole.combined:
            raise Unheld(rule, "rows of a family of tables")
        return found

    def state(self, rule: LeftOut, place: Place, by: Relation) -> State:
        """What a place that counts rows reaching the rule's by the relation `by` is to it."""
        said = [
            c
            for c in self.relations.said_of(place, rule.table, by)
            if rule.own & {*condition_columns(c)}
        ]
        if said and self.named.some(*said, rule.rule.out) is False:
            return "out"
        of = {self.state(rule, p, own) for p, own in self.asked_of(rule, place, by)}
        if of and "open" not in of:
            return "named" if "named" in of else "out"
        return "named" if self._named(rule, place, by) else "open"

    def asked_of(self, rule: LeftOut, place: Place, by: Relation) -> list[tuple[Place, Relation]]:
        """The places whose counted rows a place of rows elsewhere is asked of, each with the
        relation its rows reach the rule's by, where those elsewhere, by the relation `by`, reach
        the very row the counted one does: both are of one thing, and that row is the thing's.
        None where that is not certain, or where rows of two tables are counted."""
        level, top = level_of(self.whole)
        if place.kind != "kept" or place.table == rule.table or place.at[: len(top)] != top:
            return []
        match place.at[len(top) :]:
            case ("measures", i, "rows_in", _):
                of = [p for p in self.every if p.kind == "figure" and p.at == (*top, "measures", i)]
            case ("rows_in", _) | ("dimensions", _, "rows_in"):
                of = [p for p in self.every if p.kind in ("figure", "below")]
            case _:
                return []
        ways = {t.table: t.via for t in rule.rule.tables}
        counted = {p.table for p in of}
        if len(counted) != 1 or not counted <= {rule.table, *ways}:
            return []
        [table] = counted
        own = self.relations.by(table, rule.table, () if table == rule.table else ways[table])
        [its] = [r for at, r in rows_elsewhere(self.whole) if at == place.at]
        if own is None or (its.having is not None and its.having.by is not None):
            return []
        counting = {p.at for p in of}
        figures = [m for i, m in enumerate(level.measures) if (*top, "measures", i) in counting]
        asked = QuerySpec(answerable=True, measures=figures, dimensions=level.dimensions)
        alone = RowsIn(table=its.table, subject=its.subject, within="ever")
        try:
            tied = rows_in(self.snapshot, asked, table, alone, "rows_in")
        except PlanRefusal:
            return []
        mine = self._tie(table, tied.subject.id, [c.name for c in tied.mine])
        theirs = self._tie(its.table, tied.subject.id, [c.name for c in tied.theirs])
        if mine is None or theirs is None:
            return []
        beyond = [path[len(theirs) :] for path in by if path[: len(theirs)] == theirs]
        return [(p, own) for p in of] if any((*mine, *rest) in own for rest in beyond) else []

    def _tie(self, table: str, subject: str, columns: list[str]) -> Path | None:
        """The way from a table's rows to the thing they are of, which these columns name: none to
        go for the thing's own rows. None where it is not one join."""
        if table == subject:
            return ()
        found = [
            j.id
            for j in self.snapshot.joins
            if (j.child_table, j.parent_table) == (table, subject)
            and {child for child, _ in j.pairs} == {*columns}
        ]
        return (found[0],) if len(found) == 1 else None

    def _named(self, rule: LeftOut, place: Place, by: Relation) -> bool:
        """Whether the rows a place counts are told by their own key, or by that of the row of the
        rule's table they reach: one by one, there or in a column that names it."""
        for c, above in firm(place.holds):
            if not isinstance(c, Condition) or c.op not in ("=", "in"):
                continue
            way = self.relations.by(place.table, c.table, (*above, *c.via))
            of = (c.table, way) in ((place.table, ITSELF), (rule.table, by))
            if of and c.column in keys_of(self.snapshot, c.table):
                return True
            for j in self.snapshot.joins:
                if (j.child_table, j.parent_table) != (c.table, rule.table) or len(j.pairs) != 1:
                    continue
                [(child, parent)] = j.pairs
                through = (*above, *c.via, j.id)
                if (
                    child == c.column
                    and parent in keys_of(self.snapshot, rule.table)
                    and self.relations.by(place.table, rule.table, through) == by
                ):
                    return True
        return False

    # -- the question

    def verdict(self, rule: LeftOut, before: Behind = _NOTHING) -> Verdict:
        """What the spec is to a rule, by what was settled before it."""
        try:
            states = {state for *_, state in self.touched(rule)}
        except Unheld:
            states = {"open"}
        if "open" not in states:
            if "out" not in states:
                return "untouched"
            counted = rule.id in before.counted or rule.id in self.spec.counted_once
            return "placed" if counted and self._code_put(rule) else "out"
        if self.asks(rule):
            return "asked"
        return "aside" if rule.id in before.aside | _set_aside(self.spec) else "open"

    def _code_put(self, rule: LeftOut) -> bool:
        """Whether the condition the code leaves its rows out by is in the spec as it is written."""
        return any(_shape(c) == _shape(_tree(rule)) for c in _conditions(self.spec))

    def asks(self, rule: LeftOut) -> bool:
        """Whether the question is of the rows a rule leaves out (module doc)."""
        for said in self._of_one_row(rule):
            if said is None:
                return True
            read = [c for c in said if rule.own & {*condition_columns(c)}]
            if self.named.of(rule.rule.out, read):
                return True
            if any(self._filled(c, rule) for c in said):
                return True
        told = rule.own - rule.missing
        return any(c in rule.only or (as_it_is and c in told) for c, as_it_is in self._outside)

    def _filled(self, c: Rows, rule: LeftOut) -> bool:
        """Whether a condition lets in no row that holds nothing in a column none but the rows left
        out has a value in."""
        return any(
            self.named.some(c, Condition(table=table, column=name, op="is null", value=""))
            is not True
            for table, name in rule.only & {*condition_columns(c)}
        )

    def _of_one_row(self, rule: LeftOut) -> Iterator[list[Rows] | None]:
        """The conditions the spec writes on the rule's columns, wherever it does, each group of
        them of one row; None for those not told apart so."""
        columns = rule.own | rule.only
        for place in self.every:
            groups = self.relations.apart(place, columns)
            yield from [None] if groups is None else groups
        level, _ = level_of(self.whole)
        for alone in [list(level.filters), *_read_apart(self.parts)]:
            read = [c for c in alone if columns & {*condition_columns(c)}]
            yield from _of_each_row(read, rule.table)

    @cached_property
    def _outside(self) -> list[tuple[Column, bool]]:
        """Every column the spec reads but in a condition, and whether by its values or days rather
        than a number made of them."""
        found = list(_read_outside(self.parts))
        level, _ = level_of(self.whole)
        for m in level.measures:
            metric = self.metrics.get(m.metric or "")
            divisor = self.metrics.get(m.divide_by or (metric.divide_by if metric else None) or "")
            for x in (metric, divisor):
                if x is None:
                    continue
                if x.target_column:
                    found.append(((x.table, x.target_column), x.aggregation not in _NUMBERS))
                if x.time_column and level.period is not None and level.period.column is None:
                    found.append(((x.table, x.time_column), True))
        return found


def _set_aside(spec: QuerySpec) -> set[str]:
    """The ids of the rules its writer says its question is of the rows of."""
    level, _ = level_of(spec)
    of = [spec.excluded_terms, *(m.excluded_terms for m in (*spec.measures, *level.measures))]
    return {i for ids in of for i in ids if i.startswith(OUT_ID)}


# ---- where the rows are left out ---------------------------------------------------------------


def with_left_out(snapshot: KnowledgeSnapshot, spec: QuerySpec, before: Behind = _NOTHING) -> Kept:
    """`spec` with each rule's rows left out where it counts them (module doc), and one its question
    is of among what it says it leaves out, however that was settled (`before`). A spec none of them
    touches is as it was. Raises Unheld where one touches it and is not certain to be held."""
    return _with_left_out(snapshot, spec, before, carried(snapshot))


def for_probe(snapshot: KnowledgeSnapshot, probe: QuerySpec, answer: QuerySpec) -> QuerySpec | None:
    """Count by the exclusions the code actually put in the answer. A probe lacks the context
    to decide which exceptions the question asks for. Skip it if it cannot hold those rules."""
    ids = {i for i in answer.counted_once if i.startswith(OUT_ID)}
    if not ids:
        return probe
    rules = [r for r in carried(snapshot) if r.id in ids]
    try:
        kept = _with_left_out(snapshot, probe, _NOTHING, rules)
    except Unheld:
        return None
    return kept.spec if {rule.id for rule in kept.placed} == ids else None


def _with_left_out(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, before: Behind, rules: Sequence[LeftOut]
) -> Kept:
    if not rules:
        return Kept(spec)
    try:
        read = _Read(snapshot, spec)
    except PlanRefusal:
        return Kept(spec)  # refused as it is: the plan says why
    placed: list[LeftOut] = []
    now: list[LeftOut] = []
    aside: list[LeftOut] = []
    written = json.loads(spec.model_dump_json())
    for rule in rules:
        verdict = read.verdict(rule, before)
        if verdict == "aside":
            aside.append(rule)
        elif verdict in ("open", "placed"):
            placed.append(rule)
        if verdict == "open":
            for at, tree in _put(read, rule, written):
                _found(written, at).append(tree)
            now.append(rule)
    if unsaid := [x.id for x in aside if x.id not in _set_aside(spec)]:
        written["excluded_terms"] = [*spec.excluded_terms, *unsaid]
    if placed:
        others = [i for i in spec.counted_once if i not in {x.id for x in placed}]
        written["counted_once"] = [*(x.id for x in placed), *others]
    if not (placed or unsaid):
        return Kept(spec, aside=tuple(aside))
    kept = QuerySpec.model_validate(written)
    if now:
        _read_again(snapshot, kept, now)
    return Kept(kept, tuple(placed), tuple(aside), tuple(now))


def _read_again(snapshot: KnowledgeSnapshot, kept: QuerySpec, now: Sequence[LeftOut]) -> None:
    """Raises Unheld where a spec still counts the rows of a rule put in it, or is none any more
    that a plan holds: a definition it only names has no place for a condition of its own rows."""
    try:
        read = _Read(snapshot, kept)
    except PlanRefusal as refused:
        raise Unheld(now[0], "no plan holds it") from refused
    for rule in now:
        if any(state == "open" for *_, state in read.touched(rule)):
            raise Unheld(rule, "rows left out are counted where it was put")


def _put(read: _Read, rule: LeftOut, written: dict[str, Any]) -> list[tuple[At, dict[str, Any]]]:
    """Where the condition that leaves the rule's rows out goes in a spec written as JSON: the list
    it joins, by the names of the fields and the places on the way there, and the condition."""
    touched = read.touched(rule)
    open_ = [(p, by) for p, by, state in touched if state == "open"]
    ways = {t.table: t.via for t in rule.rule.tables}
    picked = [x for p, _ in open_ for c in p.holds for x in one_rows(c)]
    if any(x.table in ways for x in picked):
        raise Unheld(rule, "one row taken of rows that may be left out")
    top: At = ("over",) if written.get("over") else ()

    def tree(table: str) -> dict[str, Any]:
        via = ways[table]
        out = with_columns(rule.rule.out, lambda of, name, _: (of, name, via))
        said: dict[str, Any] = json.loads(ConditionTree(none_of=[out]).model_dump_json())
        return said

    found: list[tuple[At, dict[str, Any]]] = []
    of_level = [p for p in read.counted if p.kind in ("figure", "below")]
    if any(p.kind in ("figure", "below") for p, _ in open_):
        states = {(p.kind, p.at): state for p, _, state in touched}
        each = {tuple(ways.get(p.table, ["-"])) for p in of_level}
        if len(each) == 1 and all(states.get((p.kind, p.at)) in ("open", "out") for p in of_level):
            found.append(((*top, "filters"), tree(of_level[0].table)))
        else:
            for p, _ in open_:
                if p.kind == "below":
                    raise Unheld(rule, "one side of a figure")
                if p.kind == "figure":
                    found.append(((*p.at, "filters"), tree(p.table)))
    listed = [p for p in read.counted if p.kind == "listed"]
    if any(p.kind == "listed" for p, _ in open_):
        each = {tuple(ways[p.table]) for p in listed if p.table in ways}
        if len(each) != 1 or any(p.table not in ways for p in listed):
            raise Unheld(rule, "a list of these rows and of others")
        found.append(((*top, "filters"), tree(listed[0].table)))
    for p, by in open_:
        if p.kind == "picked":
            raise Unheld(rule, "a date or a period read of the rows")
        if p.kind == "kept" and not read.asked_of(rule, p, by):
            if p.table != rule.table:
                raise Unheld(rule, "what a thing has elsewhere")
            found.append(((*p.at, "kept"), tree(p.table)))
    for at, _ in found:
        if _found(written, at) is None:
            raise Unheld(rule, "no place for it")
    return found


def _found(written: Any, at: At) -> Any:
    """What stands at a place of a spec written as JSON; None where nothing does."""
    for name in at:
        if isinstance(written, dict) and name in ("filters", "kept"):
            written = written.setdefault(name, [])
        elif isinstance(written, dict):
            written = written.get(name)
        elif isinstance(written, list) and isinstance(name, int) and name < len(written):
            written = written[name]
        else:
            return None
    return written


def without_left_out(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """A spec without what the code left out of it by the rules it says it was counted by: as its
    writer wrote it, but for what the code counts once (repeated_rows.without_once)."""
    ids = {i for i in spec.counted_once if i.startswith(OUT_ID)}
    if not ids:
        return spec
    trees = {_shape(_tree(x)) for i, x in _by_id(snapshot).items() if i in ids}

    def strip(value: Any) -> Any:
        if isinstance(value, list):
            return [strip(x) for x in value]
        if not isinstance(value, dict):
            return value
        return {
            k: [strip(x) for x in v if not (isinstance(x, dict) and _shape(x) in trees)]
            if k in ("filters", "kept") and isinstance(v, list)
            else strip(v)
            for k, v in value.items()
        }

    written = strip(json.loads(spec.model_dump_json()))
    written["counted_once"] = [i for i in spec.counted_once if i not in ids]
    return QuerySpec.model_validate(written)


def as_written(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """A spec as its writer wrote it: without what the code holds in it of its documents' rules."""
    return without_once(snapshot, without_left_out(snapshot, spec))


def shown(spec: QuerySpec) -> QuerySpec:
    """The spec of an answer as the writer of the question after it is shown it: what the code left
    out of it stays, a condition as any other, but not the rules it did so by."""
    ids = [i for i in spec.counted_once if not i.startswith(OUT_ID)]
    return spec if ids == spec.counted_once else spec.model_copy(update={"counted_once": ids})


# ---- what its writer is asked, and says --------------------------------------------------------


def asked_back(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, before: Behind = _NOTHING
) -> list[LeftOut]:
    """The rules the writer of `spec` is asked of before the code leaves their rows out: those open
    that nothing says the question is of (module doc), told by columns it is given."""
    rules = [x for x in carried(snapshot) if told_here(snapshot, x)]
    if not rules:
        return []
    try:
        read = _Read(snapshot, spec)
    except PlanRefusal:
        return []
    return [x for x in rules if read.verdict(x, before) == "open"]


def asking(rules: Iterable[LeftOut]) -> str:
    """What its writer is asked of them."""
    said = [
        {
            "id": x.id,
            "document": x.document,
            "says": x.rule.quote,
            "rows": json.loads(x.rule.out.model_dump_json(exclude_defaults=True)),
        }
        for x in rules
    ]
    return text("query/intent/uncounted-rows") + "\n" + json.dumps(said, ensure_ascii=False)


def settled(
    snapshot: KnowledgeSnapshot,
    first: QuerySpec,
    again: QuerySpec | None,
    rules: Sequence[LeftOut],
    before: Behind = _NOTHING,
) -> QuerySpec | None:
    """The reading a question goes on with, once the writer of `first` was asked of `rules`, which
    it leaves open, and wrote `again` (None: it wrote none): the first, with those it says the
    question is of set aside; None where the second is read in its place (module doc)."""
    if again is None or not again.answerable:
        return first
    try:
        read = _Read(snapshot, again)
    except PlanRefusal:
        return first
    says = {x.id: read.verdict(x, before) for x in rules}
    if "asked" in says.values():
        return None
    if aside := [i for i, verdict in says.items() if verdict == "aside"]:
        first = first.model_copy(update={"excluded_terms": [*first.excluded_terms, *aside]})
    try:
        with_left_out(snapshot, first, before)
    except Unheld:
        if all(verdict in ("out", "placed", "aside") for verdict in says.values()):
            return None
    return first


class Heard(NamedTuple):
    """What a question goes on with once its writer was asked (`heard`): the first reading, or the
    second in its place (`instead`), and what the call took."""

    spec: QuerySpec
    instead: Authored | None
    tokens: Mapping[str, int]


def heard(
    snapshot: KnowledgeSnapshot,
    first: QuerySpec,
    author: Callable[[], Authored],
    rules: Sequence[LeftOut],
    before: Behind = _NOTHING,
    keeps: Callable[[QuerySpec], bool] = lambda _: True,
) -> Heard:
    """What a question goes on with once the writer of `first` is asked of `rules`, which it leaves
    open, by what it writes then (`author`; `settled`). The first where the call fails, for a
    question that can be answered is never lost to one that was asked beside it; and where the
    second is of other relationships than the first is held to (`keeps`)."""
    spec, tokens, instead = first, dict[str, int](), None
    try:
        again = author()
        tokens = again.tokens
        read = canonical_tables(again.spec, snapshot.table_aliases)
        went_on = settled(snapshot, first, read, rules, before)
        if went_on is not None:
            spec = went_on
        elif keeps(again.spec):
            instead = again
    except Exception as error:
        log.warning("uncounted_rows.ask_failed error=%s", type(error).__name__)
    how = "instead" if instead else "as_it_was" if spec == first else "aside"
    log.info("uncounted_rows.asked rules=%d outcome=%s", len(rules), how)
    return Heard(spec, instead, tokens)


def held_by_code(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """`spec` without what its writer says it does not hold of a rule that is seen to in its answer:
    the clause that says the rows are in no figure, where the code leaves them out, the spec does,
    or its writer says the question is of them, which the answer tells. Of a rule whose rows it
    asks for by itself, or that touches none of its figures, what it says stands."""
    rules = _stated(snapshot) if spec.rules_unheld else []
    if not rules:
        return spec
    try:
        read = _Read(snapshot, canonical_tables(spec, snapshot.table_aliases))
    except PlanRefusal:
        return spec
    held = [x for x in rules if read.verdict(x) not in ("asked", "untouched")]
    return unheld_but(spec, [x.rule.quote for x in held])


def left_out_notes(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Note]:
    """What an answer says of the rows the code left out of it, by each rule."""
    rules = _by_id(snapshot)
    placed = [rules[i] for i in spec.counted_once if i in rules]
    return _noted(snapshot, "document.rows_left_out", placed)


def aside_notes(snapshot: KnowledgeSnapshot, aside: Iterable[LeftOut]) -> list[Note]:
    """What an answer says of the rows a document leaves out of every figure, counted because its
    question is of them."""
    return _noted(snapshot, "document.rows_left_in", aside)


def _noted(snapshot: KnowledgeSnapshot, code: str, rules: Iterable[LeftOut]) -> list[Note]:
    """A note of each of these, but of one told by a column that is not there to be named."""
    names, said = note_names(snapshot), list[Note]()
    for x in rules:
        if told_here(snapshot, x):
            table = snapshot.table(x.table)
            out = condition_said(bound_condition(snapshot, x.table, x.rule.out, "", ""))
            of = names.get(table.id, table.name)
            said.append(note(code, table=of, document=x.document, condition=out))
    return said


# ---- what a condition says ---------------------------------------------------------------------


def _tree(rule: LeftOut) -> ConditionTree:
    return ConditionTree(none_of=[rule.rule.out])


def _shape(c: Any) -> str:
    """A condition as it is written, but for the joins its columns are reached by."""
    said = c.model_dump(mode="json") if isinstance(c, BaseModel) else c

    def bare(value: Any) -> Any:
        if isinstance(value, list):
            return [bare(x) for x in value]
        if isinstance(value, dict):
            return {k: [] if k == "via" else bare(v) for k, v in value.items()}
        return value

    return json.dumps(bare(said), sort_keys=True)


def _conditions(value: Any) -> Iterator[Rows]:
    """Each condition of the lists of them a spec, or a part of one, holds."""
    if isinstance(value, list):
        for x in value:
            yield from _conditions(x)
    elif isinstance(value, Condition | ConditionTree):
        yield value
    elif isinstance(value, BaseModel):
        for _, x in value:
            yield from _conditions(x)


def _of_no_value(c: Condition, so: bool) -> bool:
    """Whether a condition says that a column holds no value, an empty text as none."""
    if c.op in ("is null", "is not null"):
        return (c.op == "is null") == so
    return c.value == "" and c.op in ("=", "!=") and (c.op == "=") == so


def _of_each_row(said: Iterable[Rows], table: str) -> Iterator[list[Rows] | None]:
    """These conditions by the row of `table` each is of, told by the joins it names to it; None
    for one of two such rows at once."""
    found = dict[tuple[str, ...], list[Rows]]()
    for c in said:
        ways = _ways(c, table)
        if len(ways) == 1:
            found.setdefault(ways.pop(), []).append(c)
        else:
            yield None
    yield from found.values()


def _ways(c: Rows, table: str) -> set[tuple[str, ...]]:
    """The joins a condition names to the columns of `table` it reads."""
    found = set[tuple[str, ...]]()

    def read(of: str, name: str, via: list[str]) -> tuple[str, str, list[str]]:
        if of == table:
            found.add(tuple(via))
        return of, name, via

    with_columns(c, read)
    return found


# ---- what a spec reads beside its conditions ----------------------------------------------------


def _read_apart(value: Any) -> Iterator[list[Rows]]:
    """The conditions a spec writes that no place holds (rows_counted.places): those a class or a
    part of a number is of, each alone, and those of a figure of the rows elsewhere a thing is kept
    by, with those rows' own."""
    if isinstance(value, LabelBranch | CaseBranch):
        yield [value.when]
    if isinstance(value, RowsIn) and value.having is not None:
        for f in value.having.figures:
            yield [*value.filters, *value.kept, *f.filters]
    if isinstance(value, list):
        for x in value:
            yield from _read_apart(x)
    elif isinstance(value, BaseModel) and not isinstance(value, Condition | ConditionTree):
        for _, x in value:
            yield from _read_apart(x)


def _read_outside(value: Any) -> Iterator[tuple[Column, bool]]:
    """Every column a spec, or a part of one, reads but in a condition, and whether it reads the
    values it holds (a breakdown, the different ones, a day) rather than a number made of them."""
    if isinstance(value, list):
        for x in value:
            yield from _read_outside(x)
        return
    if not isinstance(value, BaseModel) or isinstance(value, Condition | ConditionTree):
        return
    skipped: set[str] = set()
    if isinstance(value, Dimension) and value.column and value.labels is None:
        yield (value.table, value.column), not value.bins
    elif isinstance(value, Measure) and value.table:
        if value.column:
            yield (value.table, value.column), value.aggregation not in _NUMBERS
        yield from (((value.table, value.by), False),) if value.by else ()
        yield from (((value.table, value.gap.by), True),) if value.gap else ()
    elif isinstance(value, Expression) and value.column is not None:
        yield (value.column.table, value.column.column), False
        skipped = {"column"}
    elif isinstance(value, ColumnRef | DatePoint | Mapped):
        yield (value.table, value.column), True
    elif isinstance(value, During):
        yield from (((value.table, name), True) for name in (value.start, value.end))
    elif isinstance(value, Funnel):
        yield from (((s.table or value.table, s.time or value.time), True) for s in value.steps)
    elif isinstance(value, RowsIn):
        yield from (((value.table, value.date), True),) if value.date else ()
        if (having := value.having) is not None:
            figures: list[Any] = [having, *having.figures]
            for f in figures:
                if f.column:
                    yield (value.table, f.column), f.aggregation not in _NUMBERS
    for name, x in value:
        if name not in skipped:
            yield from _read_outside(x)
