"""The numbers a document says are kept in one unit and given to readers in another, turned by code
wherever a question's figures are made of them.

"The till file is kept in cents" and "reports are in dollars" were read with their document
(core.query.document_units): which columns those are, and what turns the one into the other. What a
spec makes of such a column was a hundred times what it is told as unless its writer thought of
it, and one that names a published metric has no place to turn it in: of one question's total two
languages said the cents and the third the dollars (2026-12-30).

What is turned is told by what the spec computes, never by the question's words (unit_figures):

- a figure made of such values and of nothing its writer wrote beside them is given in the other
  unit (Measure.given_in): the column, its metric's, two of them added, one multiplied by how many
  there were. So is a breakdown by the column, with the edges of its ranges (Dimension.given_in);
- an expression that multiplies one by a number of its own, or adds one to it, is computed as it is
  written. Its writer is told to turn the unit in it, and the number may be just that, alone or
  with another in it (a price for a thousand, over a hundred, is times ten);
- a calculation a document defines is read with its words, those on its units among them, and is as
  it was read;
- figures that one is made of, or that are compared with one another, are turned together or not at
  all: beside one that is not in the unit it is given in, or is of no one unit, the others stay as
  they are kept. So do an inner query's where the question over it turns them itself.

A number a condition compares with the column itself is in the unit it is kept in, and one compared
with a figure in the one that is given in: so its writer is told (query/intent/given-units). One
written the other way is told by the question's own number, and is turned (`_turn_written`): the
question says 500, the condition on a column of cents 500 and not 50000. A number the question
names the kept unit after ("500 cents") is in that. Those compared in one unit are turned together,
the ones it does not say with the ones it does, and with none of them said they are left as they
are written. So are the numbers code put there itself, those of a definition or of a rule.

A question that asks for the amounts as they are kept is answered so: its writer names the rule in
QuerySpec.excluded_terms. What an answer shows turned, what it shows as it is kept and which number
was turned is said with the document that says so (`notes`).

Where the document is gone, is not the person's to read or was not given with the question, its
rule is not there, and every figure is as before. Nothing here is written into the knowledge.
"""

import json
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from decimal import Decimal
from fractions import Fraction
from functools import cached_property
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel

from core.knowledge.json_columns import with_field_columns
from core.knowledge.labels import labelled
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.knowledge.sql import is_number
from core.query import uncounted_rows
from core.query.asked_words import READER
from core.query.document_units import KeptUnit, Unit
from core.query.held import held_in
from core.query.notes import Note, note
from core.query.plan.errors import PlanRefusal
from core.query.plan.expression import exact
from core.query.plan.held import decimal_of
from core.query.plan.held import placed as definitions_placed
from core.query.repeated_rows import _LETTERS, carried_out, unheld_but
from core.query.rows_counted import At
from core.query.rules_unheld import UNIT_ID
from core.query.spec import ConditionTree, Dimension, Expression, Measure, QuerySpec
from core.query.text_figures import calendar_spans, numbers
from core.query.unit_figures import (
    COUNTS,
    Column,
    Figures,
    Level,
    Number,
    Way,
    levels,
    share_of,
    values_of,
)


class GivenUnit(BaseModel):
    """What a document says of the unit of some columns, as a question is given it
    (documents.evidence.GivenRule.units)."""

    document_id: str
    document: str
    unit: KeptUnit

    @cached_property
    def id(self) -> str:
        """What its statement goes by in a spec, the same in every question."""
        said = fingerprint([self.document_id, self.unit.kept.statement])
        return UNIT_ID + said[:8].translate(_LETTERS)

    @property
    def way(self) -> Way:
        return self.unit.op, self.unit.by

    @property
    def turned_by(self) -> str:
        """What turns the one into the other, as a reader is told it."""
        return f"{'\u00f7' if self.unit.op == '/' else '\u00d7'} {self.unit.by}"

    def _said(self, of: Literal["kept", "given"]) -> Unit:
        said = self.unit.kept if of == "kept" else self.unit.given
        assert said is not None  # (only a rule that says both is one: KeptUnit.turned)
        return said

    def named(self, of: Literal["kept", "given"]) -> str:
        """What the reader calls the unit."""
        names = self._said(of).names
        return names.get(READER.get()) or names["en"]

    def called(self, of: Literal["kept", "given"]) -> str:
        """The same, and in English where that is another word."""
        return " / ".join(dict.fromkeys([self.named(of), self._said(of).names["en"]]))


def carried(snapshot: KnowledgeSnapshot) -> dict[Column, GivenUnit]:
    """The columns code turns the values of for a question read on `snapshot`, each by what a
    document given with it says: a column of numbers the knowledge shown has. One that two
    documents give in two ways is turned by neither."""
    given = [x for rule in snapshot._document_rules for x in getattr(rule, "units", ())]
    if not given:
        return {}
    tables = with_field_columns(snapshot).tables
    known = {(t.id, c.name) for t in tables for c in t.columns if is_number(c.type)}
    said: dict[Column, list[GivenUnit]] = {}
    for one in given:
        for name in one.unit.columns if one.unit.turned else ():
            if (one.unit.table, name) in known:
                said.setdefault((one.unit.table, name), []).append(one)
    return {c: found[0] for c, found in said.items() if len({x.way for x in found}) == 1}


# ---- the numbers a question says ----------------------------------------------------------------


class _Said:
    """The numbers a question says, those it names a kept unit after ("500 cents") apart: what
    tells in which of two units a number of its spec was written."""

    def __init__(self, texts: Iterable[str], units: Iterable[GivenUnit]) -> None:
        kept = {n.casefold() for x in units for n in x.unit.kept.names.values()}
        self.plain: set[Fraction] = set()
        self.of_kept: set[Fraction] = set()
        for text in texts:
            for n in numbers(text, aside=calendar_spans(text)):
                after = text[n.end :].lstrip().casefold()
                value, digits = Fraction(str(n.value)), Fraction(str(n.plain))
                if any(after.startswith(name) for name in kept):
                    self.of_kept.add(value)
                else:
                    self.plain |= {value, digits}

    def form(self, value: object, share: Fraction) -> Literal["given", "kept", "either"] | None:
        """In which unit a number was written that is compared with an amount given `share` of
        what it is kept as; None where the question says neither."""
        number = _fraction(value)
        if number is None:
            return None
        given = number in self.plain or any(k * share == number for k in self.of_kept)
        kept = number * share in self.plain or number in self.of_kept
        return "either" if given and kept else "given" if given else "kept" if kept else None


def _fraction(value: object) -> Fraction | None:
    """A number a spec writes, as text or as one; None for none, and for 0, one in every unit."""
    if isinstance(value, Decimal):
        return Fraction(value) or None
    if isinstance(value, int | float) and not isinstance(value, bool):
        return Fraction(exact(float(value))) or None
    if isinstance(value, str) and (written := decimal_of(value.strip())) is not None:
        return Fraction(written) or None
    return None


class _Compared(NamedTuple):
    """A number that a spec compares with an amount, or several: what holds them and by which
    name, what turns the amount's unit, and a column it is made of."""

    holds: dict[str, Any]
    name: str
    share: Fraction
    column: Column | None = None

    def each(self) -> list[Any]:
        found = self.holds[self.name]
        return found if isinstance(found, list) else [found]

    def turn(self, by: Fraction) -> Iterator[tuple[str, str]]:
        """Those of them in the other unit now, each with what it was."""
        now = self.each()
        for i, was in enumerate(now):
            if (number := _fraction(was)) is not None:
                text = _plain(number * by)
                now[i] = text if isinstance(was, str) else float(number * by)
                yield _plain(number), text
        self.holds[self.name] = now if isinstance(self.holds[self.name], list) else now[0]


def _plain(number: Fraction) -> str:
    """A number in digits alone."""
    if number.denominator == 1:
        return str(number.numerator)
    return format(float(number), "f").rstrip("0")


# A number of the question, by the column it is compared with: as it was written, and as it is now.
type Turned = tuple[Column, tuple[str, str]]


def _turn_written(
    said: _Said, among: Iterable[_Compared], into: Literal["kept", "given"]
) -> Iterator[Turned]:
    """The numbers compared that the question's own say were written in the other unit, turned
    into the one they are to be in: all of one unit together, for of "from 5 to 500" the latter
    alone may be either, and of steps of 500 the question says the first alone."""
    by_unit: dict[Fraction, list[_Compared]] = {}
    for one in among:
        by_unit.setdefault(one.share, []).append(one)
    other = "given" if into == "kept" else "kept"
    for share, compared in by_unit.items():
        met = {said.form(x, share) for one in compared for x in one.each()}
        if other in met and into not in met:
            for one in compared:
                turned = [*one.turn(1 / share if into == "kept" else share)]
                yield from ((one.column, x) for x in turned if one.column is not None)


def given_forms(
    snapshot: KnowledgeSnapshot, columns: Iterable[Column], number: object
) -> list[str]:
    """A number compared with one of some columns as a document gives the values of that column:
    50000, of a column of cents, is 500. What tells whose number it is reads it so too."""
    units, compared = carried(snapshot), _fraction(number)
    if not units or compared is None:
        return []
    return [_plain(compared * share_of(units[c].way)) for c in columns if c in units]


def numbers_given(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> frozenset[float]:
    """The numbers a spec compares with such columns, each as `given_forms` has it. What looks for
    a number of the question's in a spec finds it there so too."""
    units = carried(snapshot)
    if not units:
        return frozenset()
    read = Figures(spec, spec, snapshot.metrics, {c: x.way for c, x in units.items()})
    compared = _with_columns(read, _own_parts(snapshot, json.loads(spec.model_dump_json())))
    written = ((one, _fraction(x)) for one in compared for x in one.each())
    return frozenset(float(number * one.share) for one, number in written if number is not None)


# ---- put in a spec, and taken out ---------------------------------------------------------------

type OfRule[T] = tuple[tuple[GivenUnit, tuple[T, ...]], ...]


class Units(NamedTuple):
    """A spec whose figures are given in the units its documents give them in (`with_units`), and
    by which rule of theirs: the columns whose values are turned, the numbers compared that are
    (each as it was written and as it is kept), and what the answer shows as it is kept."""

    spec: QuerySpec
    turned: OfRule[Column] = ()
    compared: OfRule[tuple[str, str]] = ()
    kept: OfRule[str] = ()

    @property
    def quote(self) -> str:
        """The words of a rule it holds."""
        return next((x.unit.kept.quote for x, _ in (*self.turned, *self.compared)), "")


def with_units(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, said: Iterable[str], *, before: bool = False
) -> Units:
    """`spec` with what it makes of the columns a document gives in another unit than they are kept
    in turned, and the numbers it compares with them in the unit they are to be in (module doc).
    As it is where it reads none. `said`: the words of the question, and of those before it;
    `before`: the spec is one kept from before."""
    units = carried(snapshot)
    if not units or not spec.answerable:
        return Units(spec)
    bare = as_written(spec)
    held = held_in(snapshot)
    try:
        whole = definitions_placed(bare, held, snapshot=snapshot).spec if held else bare
    except PlanRefusal:
        return Units(spec)  # refused as it is: the plan says why
    if (whole.over is None) != (bare.over is None):
        return Units(spec)  # a definition of each thing's own, its query inside this one
    numbers_said, aside = _Said(said, units.values()), {*spec.excluded_terms}

    def asked(part: Measure | Dimension, columns: Collection[Column]) -> bool:
        own = {*part.excluded_terms} if isinstance(part, Measure) else set()
        return any(units[c].id in aside | own for c in columns)

    read = Figures(
        bare,
        whole,
        snapshot.metrics,
        {c: x.way for c, x in units.items()},
        asked=asked,
        # (One that says what was turned in it was written by one who was told of units.)
        before=before and bare is spec,
        told=lambda value, share: numbers_said.form(value, share) is not None,
    )
    written = json.loads(bare.model_dump_json())
    turned: dict[Column, list[Column]] = {}
    for at in sorted(read.open, key=str):
        columns = read.columns(at)
        turned |= {c: [c] for c in columns}
        given = _given_in(units, columns)
        _at(written, at)["given_in"] = given[0] if "dimensions" in at else given
    compared: dict[Column, list[tuple[str, str]]] = {}
    parts = _own_parts(snapshot, written)
    if not aside & {x.id for x in units.values()}:
        for column, numbers_ in _turn_written(numbers_said, _with_columns(read, parts), "kept"):
            compared.setdefault(column, []).append(numbers_)
    for _ in _turn_written(numbers_said, _with_figures(read, parts, written), "given"):
        pass
    now = QuerySpec.model_validate(written)
    return Units(
        spec if now == spec else now,
        _by_rule(units, turned),
        _by_rule(units, compared),
        _by_rule(units, _shown_as_kept(read)),
    )


def _at(written: Any, at: At) -> Any:
    for name in at:
        written = written[name]
    return written


def _given_in(units: Mapping[Column, GivenUnit], columns: Iterable[Column]) -> list[dict[str, Any]]:
    by: dict[Way, list[dict[str, str]]] = {}
    for table, column in columns:
        by.setdefault(units[table, column].way, []).append({"table": table, "column": column})
    return [{"columns": of, "op": op, "by": n} for (op, n), of in by.items()]


def _by_rule[T](units: Mapping[Column, GivenUnit], of: Mapping[Column, Sequence[T]]) -> OfRule[T]:
    """What is said of some columns, by the rule each is given by."""
    by: dict[tuple[str, Way], tuple[GivenUnit, dict[T, None]]] = {}
    for column, said in of.items():
        unit = units[column]
        by.setdefault((unit.id, unit.way), (unit, {}))[1].update(dict.fromkeys(said))
    return tuple((unit, tuple(said)) for unit, said in by.values())


# The parts of a spec written as JSON, each with whether it is of the query inside.
type Parts = Sequence[tuple[dict[str, Any], At]]


def _own_parts(snapshot: KnowledgeSnapshot, written: dict[str, Any]) -> Parts:
    """Those that are a spec's writer's: none of what code wrote there by a definition, or leaves
    rows out by. The numbers of those are in the unit their columns are kept in, whatever the
    question says; and the writer of the question after it copies them."""
    ruled = [x.rule.out for x in uncounted_rows.carried(snapshot)]
    copies = (x.repeats.left_out for x in carried_out(snapshot))
    out = {
        uncounted_rows._shape(ConditionTree(none_of=[c]))
        for c in (*ruled, *(c for c in copies if c is not None))
    }

    def parts(value: Any, inside: At = ()) -> Iterator[tuple[dict[str, Any], At]]:
        if isinstance(value, list):
            for x in value:
                yield from parts(x, inside)
        elif isinstance(value, dict) and not (value.get("held") or value.get("defined")):
            if out and value.get("none_of") and uncounted_rows._shape(value) in out:
                return
            yield value, inside
            for name, x in value.items():
                yield from parts(x, ("over",) if name == "over" else inside)

    return [*parts(written)]


def _amount(read: Figures, node: Mapping[str, Any]) -> tuple[Number, Column | None]:
    """The amount a condition of a row compares, and the first column it is made of."""
    if {"table", "column", "op", "value"} <= node.keys():
        column = (node["table"], node["column"] or "")
        return read.column(*column), column
    if isinstance(node.get("expression"), dict) and {"op", "value"} <= node.keys():
        e = Expression.model_validate(node["expression"])
        return read.value(e), next((c for c in values_of(e) if c in read.ways), None)
    return Number(), None


def _with_columns(read: Figures, parts: Parts) -> Iterator[_Compared]:
    """The numbers compared with the columns themselves, on a row or over the rows a thing has
    elsewhere."""
    for node, _ in parts:
        having = node.get("having")
        if isinstance(having, dict) and having.get("aggregation") not in COUNTS:
            column = (node["table"], having.get("column") or "")
            if (number := read.column(*column)).of:
                yield _Compared(having, "value", number.share, column)
        number, column = _amount(read, node)
        if number.plain and not number.reads:
            yield _Compared(node, "value", number.share, column)


def _with_figures(read: Figures, parts: Parts, written: dict[str, Any]) -> Iterator[_Compared]:
    """The numbers compared with a figure that is turned: by the groups kept, by a group's labels,
    by the question asked of an inner query's rows, and the edges of a breakdown's ranges."""
    for node, inside in parts:
        number, _ = _amount(read, node)
        if {"measure", "op", "value"} <= node.keys():
            number = read.number((*inside, "measures", node["measure"]))
        if number.reads and read.given(number):
            yield _Compared(node, "value", number.share)
    for at in read.places():
        if "dimensions" in at and (part := _at(written, at))["bins"]:
            number = read.own(at)
            if at in read.open or (number.reads and read.given(number)):
                yield _Compared(part, "bins", number.share)


def _shown_as_kept(read: Figures) -> dict[Column, list[str]]:
    """The labels of what the answer shows in the unit it is kept in, by a column it is made
    of."""
    found: dict[Column, list[str]] = {}
    for at in read.places():
        if "over" in at or read.shown(at) != "kept":
            continue
        made_of = [at] if read.of_data(at) else sorted(read.own(at).reads, key=str)
        column = next(c for x in made_of for c in read.columns(x))
        found.setdefault(column, []).append(read.part(at).label)
    return found


def as_written(spec: QuerySpec) -> QuerySpec:
    """A spec without the units the code gives its figures in: as its writer wrote it, and as the
    writer of the question after it is shown it. A number turned into the unit of what it is
    compared with stays."""

    def plain(level: Level) -> dict[str, Any]:
        return {
            "measures": [m.model_copy(update={"given_in": []}) for m in level.measures],
            "dimensions": [d.model_copy(update={"given_in": None}) for d in level.dimensions],
        }

    parts = [x for level, _ in levels(spec) for x in (*level.measures, *level.dimensions)]
    if not any(x.given_in for x in parts):
        return spec
    over = spec.over.model_copy(update=plain(spec.over)) if spec.over is not None else None
    return spec.model_copy(update={**plain(spec), "over": over})


# ---- what is told -------------------------------------------------------------------------------


def shown_rules(
    snapshot: KnowledgeSnapshot, rules: Sequence[dict[str, str]]
) -> list[dict[str, str]]:
    """The documents' statements as the writer of a spec reads them (`rules`, each of those of
    `snapshot` in their order): one that says in which unit columns are kept with which those are,
    the unit they are given in, and the id it is set aside by."""
    units = carried(snapshot)
    if not units:
        return [*rules]
    shown = []
    for rule, given in zip(rules, snapshot._document_rules, strict=True):
        ids = {x.id for x in getattr(given, "units", ())}
        one = next((x for x in units.values() if x.id in ids), None)
        if one is None:
            shown.append(rule)
            continue
        said = {
            "given_by_code": one.id,
            "columns": ", ".join(f"{t}.{c}" for (t, c), x in units.items() if x.id in ids),
            "kept_in": one.called("kept"),
            "given_in": one.called("given"),
            "turned_by": one.turned_by,
        }
        shown.append({k: v for k, v in rule.items() if k != "says"} | said | {"says": rule["says"]})
    return shown


def held_by_code(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> QuerySpec:
    """`spec` without what its writer says it does not hold of a unit that code turns."""
    if not spec.rules_unheld:
        return spec
    said = (u for x in carried(snapshot).values() for u in (x.unit.kept, x.unit.given))
    return unheld_but(spec, dict.fromkeys(u.quote for u in said if u is not None))


def notes(snapshot: KnowledgeSnapshot, units: Units) -> list[Note]:
    """What an answer says of the units of its figures: what was turned and by whose word, which
    number of the question was, and what it shows as it is kept."""

    def names(x: GivenUnit) -> dict[str, str]:
        return {"document": x.document, "kept": x.named("kept"), "given": x.named("given")}

    turned = [
        note(
            "document.unit_given",
            columns=", ".join(labelled(snapshot, *c) for c in columns),
            by=x.turned_by,
            **names(x),
        )
        for x, columns in units.turned
    ]
    compared = [
        note("document.unit_compared", said=was, number=now, **names(x))
        for x, each in units.compared
        for was, now in each
    ]
    kept = [
        note("document.unit_kept", figures=", ".join(labels), **names(x))
        for x, labels in units.kept
    ]
    return [*turned, *compared, *kept]
