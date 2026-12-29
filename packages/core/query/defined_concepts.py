"""The concepts people defined in words (TermKnowledge.structure, knowledge/concept_definitions),
applied by the code to a question that uses one, never left to the model's reading of the sentence.

The model is shown such a concept by its name and the table of the things it names, never by
the conditions defining it (query/intent.py): it says which the question counts within
(`used_terms`) or outside of (`excluded_terms`), for the whole question or for one figure
(`Measure.used_terms`, `Measure.excluded_terms`, of the question's or its inner query's), by
any name the concept goes by, and the code adds the definition. What the spec lists is the
question's intent, its conditions kept beside it; nothing else is: a concept the question's
words merely hold is no use of it (one word may hold another's letters, "비프리미엄", and a
language written without spaces has no word to tell it by). Those words keep the question off
the paths that read no definition (`named`, answer._held), never apply one.

A concept is the conjunction of its parts, its own and those of every concept it is made of
(`uses`), followed to the end (edit.py refuses a cycle):

- within it: each condition, and each rows of a table required present or absent (of the
  definition's table's subjects, its rows those of its conditions and, of `within_days`, those
  on its time column in the days up to the question's end: the last day of its period, else
  the day asked), is added to where it counts, beside the question's own (a question's
  condition narrows it: "장편 영화 중 150분 이상"); none is replaced. A condition none of its
  things meets leaves it empty, counted so and said (`defined.empty`).
- outside of it: its complement, its one condition the other way (a row of no value among
  them: "≠" lowers so) or its one rows requirement the other way. A complement the spec
  cannot say (several parts at once, a bound, which would leave the rows of no value out) is
  refused.

- near another's: each relation it is made of that a person realized between its table and
  the target's (query/defined_near.py) is the rows near (or near none of) the target's rows
  (spec Near), on the whole question; one whose distance the definition left unstated is asked
  (a clarification of kind value), never filled by a default.

A definition with a part the data cannot decide (words no column says, a relation the data does
not realize, a concept it is made of that no definition says, rows whose days no column tells)
is not counted at all: the question is refused with those parts (`defined.undecidable`), never
answered by the rest.
And the question goes to no later path (answer._held): Ontop's and the model's SQL read no
definition.

One the spec lists is counted within, broken down by its own column or not ("프리미엄 영화의
요금별 수").
"""

import functools
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel

from core.knowledge.concept_inference import (
    Parts,
    canonical,
    conditions_parts,
    contradiction,
    numeric_columns,
)
from core.knowledge.days import newest_day
from core.knowledge.labels import labelled, note_names
from core.knowledge.model import (
    MOST_DAYS,
    DefinitionCondition,
    DefinitionRelated,
    DefinitionRelation,
    KnowledgeSnapshot,
    TermKnowledge,
    condition_problem,
    normalized,
)
from core.knowledge.sql import date_form
from core.query.contradiction import unnamed
from core.query.default_filter import without_default
from core.query.defined_near import DefinitionTarget, Reading, realized
from core.query.notes import Note, note
from core.query.rules_unheld import KEPT_ID
from core.query.spec import (
    Clarification,
    Condition,
    ConditionTree,
    InnerQuery,
    Measure,
    Near,
    QuerySpec,
    RowsIn,
    required,
)

_SIGNS = {"!=": "≠", ">=": "≥", "<=": "≤"}


def defined(snapshot: KnowledgeSnapshot) -> dict[str, TermKnowledge]:
    """The terms defined in words, by their word folded."""
    return {t.term.casefold(): t for t in snapshot.terms if t.structure is not None}


def _words(term: TermKnowledge) -> list[str]:
    return [
        w
        for w in (
            term.term,
            *term.synonyms,
            *(w for form in term.i18n.values() for w in (form.label, *form.synonyms)),
        )
        if w and len(w.strip()) > 1
    ]


def _fold(text: str) -> str:
    """Text as names are compared: one Unicode form (NFKC: a decomposed 한글 is the same), case
    folded."""
    return unicodedata.normalize("NFKC", text).casefold()


def _squeezed(text: str) -> str:
    """Text folded (_fold) with no space: "프리미엄영화" and "프리미엄 영화" are one."""
    return "".join(_fold(text).split())


def by_word(snapshot: KnowledgeSnapshot) -> dict[str, TermKnowledge]:
    """The defined concepts by every name they go by (the term, its synonyms, its names in
    other languages), squeezed: a name the spec lists ("premium film") is the concept too."""
    found: dict[str, TermKnowledge] = {}
    for term in defined(snapshot).values():
        for word in _words(term):
            found.setdefault(_squeezed(word), term)
    return found


# What a listed name may carry past a concept's name (the model's slip writing it): a
# plural, a particle, never other letters or a digit ("VIP 등급", "Top 100" are other names).
_ENDINGS = frozenset(
    {"s", "es", "'s", "들", "을", "를", "은", "는", "이", "가", "의", "도", "로", "으로",
     "들을", "들은", "들이", "들의", "の", "は", "を", "が", "も"}
)  # fmt: skip


def _listed(snapshot: KnowledgeSnapshot, known: dict[str, TermKnowledge], name: str):
    """The defined concept a name the spec lists is (review N04, M01): one of its names, spaces
    and case aside, or one with an ending of _ENDINGS past it; a name another term goes by
    exactly is that term, never a defined one it begins with."""
    said = _squeezed(name)
    if said in known:
        return known[said]
    plain = {_squeezed(w) for t in snapshot.terms if t.structure is None for w in _words(t)}
    if said in plain:
        return None
    fits = [w for w in known if said.startswith(w) and said[len(w) :] in _ENDINGS]
    return known[max(fits, key=len)] if fits else None


@functools.cache
def _latin(word: str) -> re.Pattern[str]:
    """A name in Latin letters where it is said: a word of its own, a plural after it ("PU" is
    no part of "purchased")."""
    letters = [re.escape(c) for c in word if not c.isspace()]
    return re.compile(r"(?<![a-z0-9])" + r"\s*".join(letters) + r"(?:'?s|es)?(?![a-z0-9])")


def _said_in(snapshot: KnowledgeSnapshot, text: str) -> list[TermKnowledge]:
    """The defined concepts whose names `text` holds: read only to keep a question that may
    use one off the paths that read no definition (answer._held), and to say one it named
    and the spec did not list, never to apply a definition. A name in Latin letters is a word
    of its own ("PU" is none of "purchased", review M05); any other is its letters, spaces
    aside, anywhere: in a language written without spaces a name follows any word
    ("今月のプレミアム映画"), and one taken too often holds a question back, never miscounts
    it (review N01, N02, N03)."""
    folded = _fold(text)
    said = _squeezed(text)

    def holds(word: str) -> bool:
        name = _squeezed(word)
        if name.isascii():
            return _latin(_fold(word)).search(folded) is not None
        return name in said

    return [t for t in defined(snapshot).values() if any(holds(w) for w in _words(t))]


@dataclass
class Whole:
    """A defined concept as the conjunction of its parts (module doc): its own and those of
    every concept it is made of, and what of them the data cannot decide."""

    term: TermKnowledge
    table: str | None
    conditions: list[DefinitionCondition] = field(default_factory=list)
    related: list[DefinitionRelated] = field(default_factory=list)
    # The relations it is made of (read onto the data by defined_near).
    relations: list[DefinitionRelation] = field(default_factory=list)
    undecidable: list[str] = field(default_factory=list)
    # The columns of numbers (concept_inference.numeric_columns): values compared by value.
    numeric: frozenset[tuple[str, str]] = frozenset()


def whole_of(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> Whole:
    """`term` with every concept it is made of followed (module doc)."""
    known = defined(snapshot)
    whole = Whole(
        term=term,
        table=term.structure.table if term.structure else None,
        numeric=numeric_columns(snapshot),
    )
    tables: set[str] = set()
    seen: set[str] = set()

    def read(one: TermKnowledge) -> None:
        if one.term in seen:
            return
        seen.add(one.term)
        structure = one.structure
        assert structure is not None
        if structure.table:
            tables.add(structure.table)
        # Each condition as one reading of it (model.normalized: "IN", "= [a, b]").
        whole.conditions += [
            n for c in structure.conditions if (n := normalized(c)) not in whole.conditions
        ]
        related = [
            r.model_copy(update={"conditions": [normalized(c) for c in r.conditions]})
            for r in structure.related_rows
        ]
        whole.related += [r for r in related if r not in whole.related]
        whole.undecidable += [w for w in structure.unmapped if w not in whole.undecidable]
        whole.relations += [r for r in structure.relations if r not in whole.relations]
        for name in structure.uses:
            other = known.get(name.casefold())
            if other is None:
                # A concept it is made of that no definition says (removed, or never defined):
                # what it adds is not known.
                whole.undecidable.append(name)
            else:
                read(other)

    read(term)
    # One kept before the edit read its conditions (structure_problems): undecidable, said.
    whole.undecidable += [
        p
        for c in [*whole.conditions, *(c for r in whole.related for c in r.conditions)]
        if (p := condition_problem(c))
    ]
    whole.undecidable += [
        f"{r.table} {r.within_days}일"
        for r in whole.related
        if r.within_days is not None and not 1 <= r.within_days <= MOST_DAYS
    ]
    if whole.table is None and len(tables) == 1:
        whole.table = next(iter(tables))
    if len(tables) > 1:
        whole.undecidable.append(", ".join(sorted(tables)))
    return whole


def _targets(snapshot: KnowledgeSnapshot) -> dict[str, DefinitionTarget]:
    """The defined concepts a relation may relate to (defined_near), by their folded word:
    those of a table and conditions alone."""
    found: dict[str, DefinitionTarget] = {}
    for word, term in defined(snapshot).items():
        whole = whole_of(snapshot, term)
        if whole.table and not (whole.related or whole.relations or whole.undecidable):
            found[word] = DefinitionTarget(whole.table, list(whole.conditions))
    return found


def _relations(
    snapshot: KnowledgeSnapshot,
    whole: Whole,
    answered: Sequence[Mapping[str, str]] = (),
    before: Sequence[Near] = (),
) -> Reading:
    """The definition's relations read onto the data (defined_near)."""
    if not whole.relations:
        return Reading()
    return realized(
        snapshot,
        whole.term.term,
        whole.table,
        whole.relations,
        _targets(snapshot),
        answered,
        before,
    )


def _definition_condition(c: Condition) -> DefinitionCondition:
    return DefinitionCondition(table=c.table, column=c.column, op=c.op, value=c.value)


def _parts(whole: Whole) -> Parts:
    return conditions_parts(whole.conditions, whole.table, whole.numeric)


def _disjoint(whole: Whole, c: Condition) -> bool:
    """No thing the definition names meets the condition (the question's, or another
    definition's: the caller leaves out the definition's own): an empty set by it."""
    if c.via or c.code_set:
        return False
    parts = _parts(whole)
    key = (c.table, c.column)
    op = c.op.lower()
    same = canonical if key in whole.numeric else str
    values = {same(str(v)) for v in (c.value if isinstance(c.value, list) else [c.value])}
    if op in ("!=", "not in"):
        return key in parts.values and parts.values[key] <= values
    if op == "is null":
        return key in parts.values or key in parts.intervals
    met = conditions_parts(
        [*whole.conditions, _definition_condition(c)], whole.table, whole.numeric
    )
    return any(w.split("|")[1:2] == [c.column] for w in contradiction(met))


# Where a concept is used: the question's whole (None), or one figure, of the question's own
# measures ("outer") or of its inner query's ("inner", spec.over).
Place = tuple[Literal["outer", "inner"], int] | None


@dataclass(frozen=True)
class Use:
    """A defined concept the spec lists: outside of it or within, and where (Place)."""

    term: TermKnowledge
    out: bool
    at: Place = None


def _own_filters(spec: QuerySpec) -> list[Condition | ConditionTree]:
    return [*spec.filters, *(spec.over.filters if spec.over else [])]


def _question_filters(
    spec: QuerySpec, holder: QuerySpec | InnerQuery | Measure, term: str | None = None
) -> list[Condition]:
    """The conditions a concept (`term`) placed at `holder` is counted with: its own and, for
    one figure, the question's whole; the question's, and those another definition placed
    (review M07: two definitions of one column at two values leave none), never its own."""
    own = list[Condition | ConditionTree](holder.filters)
    if isinstance(holder, Measure):
        own += _own_filters(spec)
    elif holder is spec.over:
        own += spec.filters
    # Those every counted row holds only: never one alternative of a tree, nor one it
    # leaves out.
    return [
        c for c in required(own) if c.defined is None or (term is not None and c.defined != term)
    ]


def _figures(spec: QuerySpec) -> list[tuple[Place, Measure]]:
    """Every figure a concept may be said of, by its place: the question's measures, then its
    inner query's."""
    return [
        *((("outer", i), m) for i, m in enumerate(spec.measures)),
        *((("inner", i), m) for i, m in enumerate(spec.over.measures if spec.over else [])),
    ]


def uses(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Use]:
    """The defined concepts the spec lists (module doc), each once where it is used: what it
    says (`used_terms`, `excluded_terms`) is the question's intent, never read otherwise from
    its conditions ("프리미엄 영화 중 대여료 3 미만" is none, not the rest) nor from the
    question's words (one a word merely holds, "비프리미엄", is no use of it)."""
    known = by_word(snapshot)
    if not known:
        return []
    found: list[Use] = []

    def listed(names: list[str], out: bool, at: Place) -> None:
        for name in names:
            term = _listed(snapshot, known, name)
            if term is not None and not any(u.term.term == term.term and u.at == at for u in found):
                found.append(Use(term, out=out, at=at))

    listed(spec.excluded_terms, True, None)
    listed(spec.used_terms, False, None)
    for at, m in _figures(spec):
        listed(m.excluded_terms, True, at)
        listed(m.used_terms, False, at)
    return found


def _made_of(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> set[str]:
    """The defined concepts `term` is made of, however far."""
    known = defined(snapshot)
    seen: set[str] = set()
    stack = list(term.structure.uses if term.structure else [])
    while stack:
        other = known.get(stack.pop().casefold())
        if other is None or other.term in seen:
            continue
        seen.add(other.term)
        stack += other.structure.uses if other.structure else []
    return seen


def _unread(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> str | None:
    """A name the spec lists as counted outside of that is no defined concept's but holds the
    letters of one, or is held in one ("고급 프리미엄", "프리미엄"): which one to leave out is
    not known (review N04), never dropped to count it all. Any other name is the spec's own
    words of a plain term (its conditions the model's, review M03)."""
    known = by_word(snapshot)
    if not known:
        return None
    lists = [spec.excluded_terms, *(m.excluded_terms for _, m in _figures(spec))]
    for names in lists:
        for n in names:
            if n.startswith(KEPT_ID):
                continue  # a document's rule the question sets aside, by its id
            said = _squeezed(n)
            if _listed(snapshot, known, n) is None and any(
                w in said or said in w for w in known if len(w) >= 2 and len(said) >= 2
            ):
                return n
    return None


def named(snapshot: KnowledgeSnapshot, spec: QuerySpec | None, question: str) -> list[str]:
    """The defined concepts a question may use, by their term: those its spec lists, and
    those whose letters its words hold (_said_in, wide): answer._held keeps such a question
    off the paths that read no definition, the spec or none."""
    listed = [u.term.term for u in uses(snapshot, spec)] if spec is not None else []
    return list(dict.fromkeys([*listed, *(t.term for t in _said_in(snapshot, question))]))


class _Placed(BaseModel):
    conditions: list[Condition]
    rows_in: list[RowsIn]
    notes: list[Note]
    undated: list[str]


def _time_value(snapshot: KnowledgeSnapshot, table_id: str, column: str, day: date) -> str | None:
    """`day` as a condition on the column compares it: a date's or a time's ISO day, a text
    date's own form; None when the column writes days in no form known."""
    table = next((t for t in snapshot.tables if t.id == table_id), None)
    found = next((c for c in table.columns if c.name == column), None) if table else None
    if table is None or found is None:
        return None
    if found.type.lower().startswith(("date", "timestamp")):
        return day.isoformat()
    form = date_form(table, found)
    if form in ("iso_date", "iso_time"):
        return day.isoformat()
    if form in ("compact_date", "compact_time"):
        return day.strftime("%Y%m%d")
    return None


def _time_column(snapshot: KnowledgeSnapshot, related: DefinitionRelated) -> str | None:
    if related.time_column:
        return related.time_column
    from core.knowledge.days import clock_column

    table = next((t for t in snapshot.tables if t.id == related.table), None)
    return clock_column(snapshot.metrics, table) if table else None


def _condition(c: DefinitionCondition, term: str) -> Condition:
    return Condition(table=c.table, column=c.column, op=c.op, value=c.value, defined=term)  # type: ignore[arg-type]


def _said(snapshot: KnowledgeSnapshot, c: DefinitionCondition) -> str:
    values = c.value if isinstance(c.value, list) else [c.value]
    column = labelled(snapshot, c.table, c.column)
    if c.op in ("is null", "is not null"):
        return f"{column} {c.op}"
    return f"{column} {_SIGNS.get(c.op, c.op)} {', '.join(values)}"


def _placed(snapshot: KnowledgeSnapshot, whole: Whole, end: date, out: bool) -> _Placed:
    """What the definition holds a spec to within it: its conditions, its rows required, the
    notes saying them (none when counted outside of it: the complement says itself), and the
    rows whose days no column tells."""
    term = whole.term.term
    names = note_names(snapshot)
    conditions = [_condition(c, term) for c in whole.conditions]
    notes: list[Note] = []
    if whole.conditions and not out:
        notes.append(
            note(
                "defined.conditions",
                term=term,
                conditions=", ".join(_said(snapshot, c) for c in whole.conditions),
            )
        )
    rows: list[RowsIn] = []
    undated: list[str] = []
    for related in whole.related:
        filters = [
            _condition(c, term).model_copy(update={"defined": None}) for c in related.conditions
        ]
        other = names.get(related.table, related.table)
        code = "defined.no_rows" if related.absent else "defined.rows"
        if related.within_days:
            column = _time_column(snapshot, related)
            start = end - timedelta(days=related.within_days - 1)
            low = _time_value(snapshot, related.table, column, start) if column else None
            high = (
                _time_value(snapshot, related.table, column, end + timedelta(days=1))
                if column
                else None
            )
            if column is None or low is None or high is None:
                undated.append(f"{other} {related.within_days}일")
                continue
            filters += [
                Condition(table=related.table, column=column, op=">=", value=low),
                Condition(table=related.table, column=column, op="<", value=high),
            ]
            if not out:
                notes.append(note(code, term=term, other=other, start=str(start), end=str(end)))
            held = next((t for t in snapshot.tables if t.id == related.table), None)
            newest = newest_day(held) if held is not None else None
            if newest is not None and newest < end:
                # Days past the data are no rows: said, never moved to the data's own days.
                notes.append(note("defined.data_ends", term=term, other=other, newest=str(newest)))
        elif not out:
            notes.append(note(f"{code}_ever", term=term, other=other))
        rows.append(
            RowsIn(
                table=related.table,
                filters=filters,
                present=not related.absent,
                subject=whole.table,
                within="ever",
                defined=term,
            )
        )
    return _Placed(conditions=conditions, rows_in=rows, notes=notes, undated=undated)


# A condition's complement among its table's rows, a row of no value among them: these lower
# so (plan/lower_values: "≠" is "no value, or another"); a bound's would leave them out.
_OPPOSITE = {
    "=": "!=",
    "!=": "=",
    "in": "not in",
    "not in": "in",
    "like": "not like",
    "not like": "like",
    "is null": "is not null",
    "is not null": "is null",
}


def _complement(
    whole: Whole, placed: _Placed, nears: list[Near]
) -> tuple[list[Condition], list[RowsIn], list[Near]] | None:
    """Those outside of the concept (module doc): its one condition the other way, its one
    rows requirement the other way, or its one relation the other way (near none, or near one);
    None when the spec cannot say it (several parts, a bound)."""
    if len(placed.conditions) == 1 and not placed.rows_in and not nears:
        [c] = placed.conditions
        if c.op not in _OPPOSITE:
            return None
        return [c.model_copy(update={"op": _OPPOSITE[c.op]})], [], []
    if not placed.conditions and len(placed.rows_in) == 1 and not nears:
        [rows] = placed.rows_in
        return [], [rows.model_copy(update={"present": not rows.present}, deep=True)], []
    if not placed.conditions and not placed.rows_in and len(nears) == 1:
        [near] = nears
        return [], [], [near.model_copy(update={"present": not near.present}, deep=True)]
    return None


def _holder(spec: QuerySpec, at: Place) -> QuerySpec | InnerQuery | Measure:
    if at is None:
        return spec.over if spec.over else spec
    where, i = at
    if where == "inner":
        assert spec.over is not None
        return spec.over.measures[i]
    return spec.measures[i]


def _end(spec: QuerySpec, today: date) -> date:
    period = spec.over.period if spec.over and spec.over.period else spec.period
    return period.end if period is not None else today


@dataclass(frozen=True)
class Refused:
    """A question a definition it uses refuses: a code of query/refusals.py and its values."""

    code: str
    params: dict[str, Any]


@dataclass(frozen=True)
class Defined:
    spec: QuerySpec
    notes: list[Note]
    refused: Refused | None = None
    # A distance a definition left unstated, asked of the person (defined_near).
    asking: Clarification | None = None


def _unplaced(spec: QuerySpec) -> QuerySpec:
    """`spec` without what the code placed for a definition before (Condition.defined): a
    spec kept is held to the definitions as they are now, not as they were."""
    spec = spec.model_copy(deep=True)
    for holder in _every_holder(spec):
        # A tree is the question's own (a definition places conditions alone).
        holder.filters = [
            c for c in holder.filters if isinstance(c, ConditionTree) or c.defined is None
        ]
        holder.rows_in = [r for r in holder.rows_in if r.defined is None]
    spec.near = [n for n in spec.near if n.defined is None]
    return spec


def _placed_near(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Near]:
    """What definitions placed in `spec` its rows near before, by which a distance the person
    answered is found again (defined_near): each as it is, and as its definition wrote it, without
    the asker's scope the code has held the target's rows to since (default_filter)."""
    if not spec.near:
        return []
    bare = spec
    for term in snapshot.terms:
        if term.term in spec.defaulted:
            bare = without_default(bare, term)
    return [n for s in (spec, bare) for n in s.near if n.defined is not None]


def _placeable(filters: list[Condition | ConditionTree]) -> list[Condition]:
    """The filters a definition may have placed: its conditions alone, never a tree."""
    return [c for c in filters if isinstance(c, Condition)]


def _every_holder(spec: QuerySpec) -> list[QuerySpec | InnerQuery | Measure]:
    inner: list[QuerySpec | InnerQuery | Measure] = [spec.over] if spec.over else []
    return [spec, *inner, *spec.measures, *(spec.over.measures if spec.over else [])]


def _recorded(spec: QuerySpec, use: Use) -> None:
    """The use said in the spec's own lists: read again (a kept spec, the impact of a change),
    it is the same use, whatever the conditions placed for it."""
    holder = spec if use.at is None else _holder(spec, use.at)
    assert isinstance(holder, QuerySpec | Measure)
    name = use.term.term
    if use.out:
        holder.used_terms = [t for t in holder.used_terms if t.casefold() != name.casefold()]
        if name not in holder.excluded_terms:
            holder.excluded_terms = [*holder.excluded_terms, name]
    elif name not in holder.used_terms:
        holder.used_terms = [*holder.used_terms, name]


def _place(
    holder: QuerySpec | InnerQuery | Measure,
    conditions: list[Condition],
    rows: list[RowsIn],
    numeric: frozenset[tuple[str, str]],
    nears: Sequence[Near] = (),
) -> None:
    """The definition's conditions, rows and rows near another's beside the holder's own,
    never in place of one; one said already (by value, "= 4.990"; or a part of two concepts
    placed) once."""
    if isinstance(holder, QuerySpec):
        bare = [n.model_copy(update={"defined": None, "answered": False}) for n in holder.near]
        holder.near = [
            *holder.near,
            *(
                n
                for n in nears
                if n.model_copy(update={"defined": None, "answered": False}) not in bare
            ),
        ]
    written = [o for o in holder.filters if isinstance(o, Condition)]
    holder.filters = [
        *holder.filters,
        *(c for c in conditions if not any(_same(c, o, numeric) for o in written)),
    ]
    holder.rows_in = [
        *holder.rows_in,
        *(
            r
            for r in rows
            if not any(
                o.defined
                and o.model_copy(update={"defined": None}) == r.model_copy(update={"defined": None})
                for o in holder.rows_in
            )
        ),
    ]


def _equal_to(c: Condition) -> str | None:
    """The one value an equality requires (`=`, or `in` of one value); None for any other."""
    if c.op == "=" and not isinstance(c.value, list):
        return c.value
    if c.op == "in" and isinstance(c.value, list) and len(c.value) == 1:
        return c.value[0]
    return None


def _given(
    placed: Condition, question: list[Condition], numeric: frozenset[tuple[str, str]]
) -> Condition:
    """The definition's equality where the question requires another value of the column: no
    row the question keeps meets it, said as the range of that one value (`between v and v`,
    the same rows as `= v`), not as a second value of the column, which the checks refuse as
    a question asking two values at once (contradiction.in_spec, the plan's I17). Its value
    stays in the SQL, so the answer's reviewer reads the definition applied."""
    wanted = _equal_to(placed)
    if wanted is None:
        return placed
    same = canonical if (placed.table, placed.column) in numeric else str
    for c in question:
        other = _equal_to(c)
        if (
            other is not None
            and (c.table, c.column, c.via) == (placed.table, placed.column, placed.via)
            and same(other) != same(wanted)
        ):
            return placed.model_copy(update={"op": "between", "value": [wanted, wanted]})
    return placed


def _same(a: Condition, b: Condition, numeric: frozenset[tuple[str, str]]) -> bool:
    """The same condition, whoever placed it, a number of a column of numbers by its value."""

    def said(c: Condition) -> Condition:
        value = c.value
        if (c.table, c.column) in numeric:
            value = [canonical(v) for v in value] if isinstance(value, list) else canonical(value)
        return c.model_copy(update={"defined": None, "value": value})

    return said(a) == said(b)


def _undecidable(term: str, parts: list[str]) -> Refused:
    return Refused("defined.undecidable", {"term": term, "parts": ", ".join(parts)})


def _asked_of_undecidable(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, today: date
) -> Refused | None:
    """A concept a person defined that the model asks back as a word it cannot read (a
    clarification of kind term), whose definition the data cannot decide: said so, with the
    parts, not asked what it means (the person said it already)."""
    asked = spec.clarify
    if asked is None or asked.kind != "term":
        return None
    # The word asked back by a name the concept goes by (never one it merely holds the
    # letters of, "비인기 영화", review M05).
    term = _listed(snapshot, by_word(snapshot), asked.term)
    if term is None:
        return None
    whole = whole_of(snapshot, term)
    parts = [
        *whole.undecidable,
        *_relations(snapshot, whole).undecidable,
        *_placed(snapshot, whole, today, False).undated,
    ]
    if not parts:
        return None
    return Refused("defined.undecidable", {"term": whole.term.term, "parts": ", ".join(parts)})


def _beside_names(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str
) -> list[TermKnowledge]:
    """The defined concepts the question's words hold (_said_in), but for those said in the
    names of the documents' calculations `spec` refers to alone, and counted by these already
    ("재작업" of "재작업률")."""
    from core.query.held import held_in
    from core.query.plan.held import referenced
    from core.query.restated_rows import names_own

    said = _said_in(snapshot, question)
    held = held_in(snapshot) if said else {}
    counted = [d for i in referenced(spec) if (d := held.get(i)) and d.kind == "measures"]
    if not counted:
        return said
    own = names_own(snapshot, held, counted, question, said)
    return [t for t in said if t not in own]


def with_definitions(
    snapshot: KnowledgeSnapshot,
    spec: QuerySpec,
    question: str,
    today: date,
    answered: Sequence[Mapping[str, str]] = (),
    restated: Sequence[str] = (),
) -> Defined:
    """`spec` held to the definitions of the defined concepts it uses (module doc), the notes
    saying each, the refusal of one the data cannot decide, or the distance one left unstated
    asked. Whatever it placed before is placed again from `snapshot` (a distance the person
    answered for it kept). `answered`: the person's answers in the conversation ({term,
    meaning}), a distance asked among them. `restated`: the names the spec listed beside a
    document's calculation whose own they are, left out of it (query/restated_rows.py): as
    listed. A spec using none, or not answerable, is as it was."""
    if not spec.answerable:
        return Defined(spec, [], _asked_of_undecidable(snapshot, spec, today))
    if spec.funnel is not None:
        # A funnel's steps carry no definition yet: counted without it would be every subject
        # (review E03); refused, the concept named.
        if found := uses(snapshot, spec):
            return Defined(spec, [], Refused("defined.funnel", {"term": found[0].term.term}))
        return Defined(spec, [])
    held = _unplaced(spec)
    known = defined(snapshot)
    # A definition placed before that the knowledge no longer holds: what it said is not
    # known, and taken out alone it would count more than the question asked, unsaid.
    gone = [
        name
        for name in dict.fromkeys(
            x.defined
            # A tree is the question's own: a definition places conditions alone (_unplaced).
            for x in [
                # A held definition is placed by core.query.plan.held, never here.
                *(y for h in _every_holder(spec) for y in [*_placeable(h.filters), *h.rows_in]),
                *spec.near,
            ]
            if x.defined is not None
        )
        if name.casefold() not in known
    ]
    if gone:
        return Defined(
            held, [], Refused("defined.undecidable", {"term": gone[0], "parts": ", ".join(gone)})
        )
    if (unread := _unread(snapshot, held)) is not None:
        return Defined(held, [], Refused("defined.unknown", {"term": unread}))
    found = uses(snapshot, held)
    # Named by the question's words and listed nowhere: counted as the spec says, the
    # definition not held to it, and said so (review M02), never silent. One a listed concept
    # is made of, or whose name a listed one holds, is that one's; one said as a part of the
    # name of a document's calculation alone is the document's.
    listed = {u.term.term for u in found} | {n for u in found for n in _made_of(snapshot, u.term)}
    names = by_word(snapshot)
    listed |= {t.term for n in restated if (t := _listed(snapshot, names, n)) is not None}
    unlisted = [
        note("defined.unlisted", term=t.term)
        for t in _beside_names(snapshot, held, question)
        if t.term not in listed and not any(_squeezed(t.term) in _squeezed(n) for n in listed)
    ]
    if not found:
        return Defined(held if held != spec else spec, unlisted)
    before = _placed_near(snapshot, spec)
    spec = held
    said: list[Note] = list(unlisted)
    end = _end(spec, today)
    for use in found:
        whole = whole_of(snapshot, use.term)
        # What the data cannot decide, before its parts are made (review N05: a condition
        # kept before the edit read it is never made into one the query refuses to hold).
        if whole.undecidable:
            return Defined(spec, said, _undecidable(use.term.term, whole.undecidable))
        relations = _relations(snapshot, whole, answered, before)
        if relations.undecidable:
            return Defined(spec, said, _undecidable(use.term.term, relations.undecidable))
        if relations.asking is not None:
            return Defined(spec, said, asking=relations.asking)
        if relations.nears and (use.at is not None or spec.over is not None):
            # Rows near another's are the question's own rows (plan/near.py), not a figure's
            # nor an inner query's: not yet computed there.
            parts = [f"{r.target} {r.relation} (질문 전체에만 계산함)" for r in whole.relations]
            return Defined(spec, said, _undecidable(use.term.term, parts))
        placed = _placed(snapshot, whole, end, use.out)
        if placed.undated:
            return Defined(
                spec, said, _undecidable(use.term.term, [*whole.undecidable, *placed.undated])
            )
        _recorded(spec, use)
        holder = _holder(spec, use.at)
        # The question's conditions it is counted with, and on the whole question its
        # figures' own (review E11, N09: a figure's own value of its column).
        question = _question_filters(spec, holder, use.term.term)
        if not isinstance(holder, Measure):
            question += [
                c
                for m in holder.measures
                for c in required(m.filters)
                if c.defined != use.term.term
            ]
        # One that names the relation to the definition's rows asks of the same column of them.
        question = [unnamed(snapshot, spec, c) for c in question]
        if not use.out and (met := next((c for c in question if _disjoint(whole, c)), None)):
            # Within it, a condition none of its things meets: an empty set, by the definition,
            # counted (a count 0, an average none) and said; never refused as undecidable.
            said.append(
                note(
                    "defined.empty",
                    term=use.term.term,
                    parts=", ".join(_said(snapshot, c) for c in whole.conditions),
                    condition=_said(snapshot, _definition_condition(met)),
                )
            )
        if use.out:
            complement = _complement(whole, placed, relations.nears)
            if complement is None:
                return Defined(
                    spec, said, Refused("defined.no_complement", {"term": use.term.term})
                )
            conditions, rows, nears = complement
            parts = [
                *(_said(snapshot, c) for c in whole.conditions),
                *(note_names(snapshot).get(r.table, r.table) for r in whole.related),
                *(f"{r.target} {r.relation}" for r in whole.relations),
            ]
            said.append(note("defined.excluded", term=use.term.term, parts=", ".join(parts)))
        else:
            conditions = [_given(c, question, whole.numeric) for c in placed.conditions]
            rows = placed.rows_in
            nears = relations.nears
            said.extend(n for n in relations.notes if n not in said)
        _place(holder, conditions, rows, whole.numeric, nears)
        said.extend(n for n in placed.notes if n not in said)
    return Defined(spec, said)
