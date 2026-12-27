"""What a document's definition is computed by, and whether two readings of it mean one thing.

Read again, a definition is written another way nearly every time: the rows of a condition as a
structure or as a calculation, a count of them or of their keys, a column with its codes beside
it or without. By how they are written, 64 to 96 of 403 paragraphs built twice were read two
ways, right both times (2026-12-26). They are told here by what they keep and compute, on rows
made for the two (core.query.same_figures), as two readings of one definition are when it is
read (core.query.document_calculation.alike).

A word is computed by one form, or by several of its statements' (its column, and the codes of
it). Two sets of them are `same`; one says `more` where it holds all of the other's and another
beside; they are `apart` where what each has alone is another thing, told on rows; and what these
rows do not tell is `untold`, never taken for a second meaning.

A structure is read of a definition's own sentence, a calculation of that and of every rule of
its documents that bears on it (application/documents/calculation_readings). Where the two are
not one thing, the sentence was not the whole of it (`short_of_rules`).
"""

import hashlib
import threading
from collections import OrderedDict
from collections.abc import Sequence, Set
from dataclasses import dataclass, replace
from itertools import repeat
from typing import Literal

from pydantic import BaseModel, ValidationError

from core.knowledge.definition_structure import StructuredDefinition, _counts_rows, places_of
from core.knowledge.document_definitions import (
    DocumentDefinition,
    of_each,
    one_passage,
    together,
)
from core.knowledge.json_columns import with_field_columns
from core.knowledge.model import KnowledgeSnapshot
from core.query.document_calculation import (
    _of_days,
    _rooted,
    _rows_counted,
    alike,
    as_read,
    one_relation,
)
from core.query.document_held import minted
from core.query.document_one_row import told_by_columns
from core.query.held import HeldDefinition
from core.query.plan.held import _walk
from core.query.same_figures import (
    conditions_alike,
    conditions_apart,
    measures_alike,
    measures_apart,
)
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    DatePoint,
    Expression,
    Measure,
    NumbersCompared,
    OneRow,
)
from core.query.written_sql import told_as

type Column = tuple[str, str]
type Meaning = Literal["same", "more", "fewer", "apart", "untold"]


@dataclass(frozen=True)
class Form:
    """One thing a word is computed by: the rows a condition keeps, a figure of rows, the codes
    of a column, a column as it is, or what none of these says (`held`: a calculation)."""

    kind: Literal["rows", "figure", "codes", "column", "held", "other"]
    table: str = ""
    condition: Condition | ConditionTree | None = None
    measure: Measure | None = None
    codes: tuple[tuple[str, str, str], ...] = ()
    column: str = ""
    held: HeldDefinition | None = None
    said: str = ""
    # The rows from the day on that its document counts so, saying nothing of those before.
    since: Condition | None = None

    def columns(self) -> set[Column]:
        """The columns it reads."""
        found = {(t, c) for t, c, _ in self.codes}
        if self.column:
            found.add((self.table, self.column))
        parts = [x for x in (self.condition, self.measure) if x is not None]
        for part in [*parts, *(self.held.each_part() if self.held else [])]:
            for _, m in _walk(part):
                if isinstance(m, ColumnRef | Condition | DatePoint | Measure) and m.column:
                    found.add((m.table or "", m.column))
                if isinstance(m, OneRow):
                    found |= {(m.table, name) for name in m.columns()}
        return found


def tells_rows(snapshot: KnowledgeSnapshot, d: DocumentDefinition) -> bool:
    """Whether the structure a definition was read as whole says which rows its word means, or a
    figure of them: what a rule said elsewhere may change. What a code is called, and which
    column a word is, stand whatever is counted of its rows."""
    if not d.structure or not d.structure.get("mapped"):
        return False
    read = StructuredDefinition.model_validate(d.structure)
    return _of_structure(snapshot, read).kind in ("rows", "figure")


def short_of_rules(snapshot: KnowledgeSnapshot, found: Sequence[DocumentDefinition]) -> set[int]:
    """The definitions, by their place in `found`, whose structure is less than what their
    documents say: read with the rules that bear on them they compute another thing, or
    nothing that could be held. A question is given such a one by its words and by what was
    read of all of it, never by its sentence alone (still_held). One that no rule bears on and
    that could not be held is not: its sentence is all there is (ReadCalculation.unruled)."""
    read = [i for i, d in enumerate(found) if d.calculation is not None and d.structure]
    if not read:
        return set()
    view = with_field_columns(snapshot)
    return {i for i in read if tells_rows(view, found[i]) and not _says_as_much(view, found[i])}


def _says_as_much(view: KnowledgeSnapshot, d: DocumentDefinition) -> bool:
    """Whether a structure is the calculation read of the same definition; not where either reads
    a column that is not in `view`."""
    if d.calculation is None or d.calculation.held is None:
        return d.calculation is not None and d.calculation.unruled
    try:
        held = _of_held(HeldDefinition.model_validate(d.calculation.held))
    except ValidationError:
        return False
    sentence = _of_structure(view, StructuredDefinition.model_validate(d.structure))
    there = {(t.id, c.name) for t in view.tables for c in t.columns}
    seen = held.columns() | sentence.columns() <= there
    return seen and _means(view, sentence, held) == "same"


def forms_of(
    snapshot: KnowledgeSnapshot,
    stated: Sequence[DocumentDefinition],
    others: Sequence[DocumentDefinition],
) -> list[Form]:
    """What the statements of one word of one document are computed by: the calculation read of
    them all or its formula, else the structures they were read as whole, none of them less than
    what the document rules of it. None of a word that is its words alone. `others`: the
    definitions they are held among."""
    if not stated:
        return []
    return _forms(snapshot, stated, _calculated(snapshot, together(stated), others))


def _calculated(
    snapshot: KnowledgeSnapshot, whole: DocumentDefinition, others: Sequence[DocumentDefinition]
) -> HeldDefinition | None:
    by_code = minted(snapshot, whole, others).held if one_passage(whole.parts) else None
    return by_code or as_read(snapshot, whole, others)


def _forms(
    snapshot: KnowledgeSnapshot, stated: Sequence[DocumentDefinition], held: HeldDefinition | None
) -> list[Form]:
    if held is not None:
        return [_of_held(held)]
    short = short_of_rules(snapshot, stated)
    return by_structure(snapshot, [d for i, d in enumerate(stated) if i not in short])


# Which of several documents' definitions of a word is the one they all are (one_of_documents), by
# all it is told from: a question reads its words several times over, each time on a copy of the
# same knowledge, and telling it computes each of them on rows (0.1 s).
_TOLD: OrderedDict[str, int | None] = OrderedDict()
_TOLD_MOST = 256
_TOLD_LOCK = threading.Lock()


def _told_from(
    snapshot: KnowledgeSnapshot,
    stated: Sequence[DocumentDefinition],
    others: Sequence[DocumentDefinition],
) -> str:
    """A digest of all that is read to tell whether `stated` is one definition: the statements,
    the definitions they are held among, and the catalog but for its terms, to which a question
    adds what it is given of these very documents."""
    digest = hashlib.blake2b(digest_size=20)
    digest.update(snapshot.model_dump_json(exclude={"terms"}).encode())
    for d in [*stated, None, *others]:
        digest.update(b"\0")
        for part in d.parts if d is not None else ():
            digest.update(f"{part.of_another}{part.model_dump_json()}".encode())
    return digest.hexdigest()


def one_of_documents(
    snapshot: KnowledgeSnapshot,
    stated: Sequence[DocumentDefinition],
    others: Sequence[DocumentDefinition],
) -> DocumentDefinition | None:
    """What several documents state of one word as the one definition it is, each a document it
    is of: where it is known what the statements of each are computed by, and that is one thing,
    read by the same relations. A handbook says how a figure is made and a memo from which day it
    is made otherwise; each is read with the rules of both, and comes to the same. It is
    computed as the first of them that is held as a calculation. None where one of them was not
    read, or is computed by another thing: which is meant is then to be asked. `others`: the
    definitions they are held among."""
    of: dict[str, list[DocumentDefinition]] = {}
    for d in stated:
        of.setdefault(d.document_id, []).append(d)
    if len(of) < 2:
        return None
    key = _told_from(snapshot, stated, others)
    with _TOLD_LOCK:
        known = key in _TOLD
        at = _TOLD.pop(key, None)
    if not known:
        at = _held_for_all(snapshot, [*of.values()], others)
    with _TOLD_LOCK:
        _TOLD[key] = at
        while len(_TOLD) > _TOLD_MOST:
            _TOLD.popitem(last=False)
    if at is None:
        return None
    each = [together(those) for those in of.values()]
    return of_each(each[at], each)


def _held_for_all(
    snapshot: KnowledgeSnapshot,
    of: Sequence[Sequence[DocumentDefinition]],
    others: Sequence[DocumentDefinition],
) -> int | None:
    """The first of the documents, each with its statements of a word, whose calculation is
    held, where all of them say that one thing."""
    held = [_calculated(snapshot, together(those), others) for those in of]
    if not any(held):
        return None
    view = with_field_columns(snapshot)
    first, *more = map(_forms, repeat(snapshot), of, held)
    if not all(_one_thing(view, first, forms) for forms in more):
        return None
    return next(i for i, its in enumerate(held) if its)


def _one_thing(view: KnowledgeSnapshot, a: Sequence[Form], b: Sequence[Form]) -> bool:
    """Whether two documents say one thing of a word: computed alike, by the same relations."""
    if not a or not b or compared(view, a, b) != "same":
        return False
    return one_relation(view, _read_on(a), _read_on(b))


def _read_on(forms: Sequence[Form]) -> list[tuple[str, BaseModel]]:
    """The parts of what a word is computed by, each with the table it is read on."""
    found: list[tuple[str, BaseModel]] = []
    for f in forms:
        if f.held is not None:
            found += _rooted(f.held)
        if f.condition is not None:
            found.append((f.table, f.condition))
        if f.measure is not None:
            found.append((f.measure.table or f.table, f.measure))
    return found


def by_structure(snapshot: KnowledgeSnapshot, stated: Sequence[DocumentDefinition]) -> list[Form]:
    """What statements of one word are computed by as each sentence was read, by itself."""
    view = with_field_columns(snapshot)
    found: list[Form] = []
    for d in stated:
        if d.members:
            form = Form("other", said=str(sorted(m.get("word", "") for m in d.members)))
        elif d.usable and d.structure:
            form = _of_structure(view, StructuredDefinition.model_validate(d.structure))
        else:
            continue
        if all(_means(view, form, other) != "same" for other in found):
            found.append(form)
    return found


def compared(view: KnowledgeSnapshot, now: Sequence[Form], before: Sequence[Form]) -> Meaning:
    """What `now` is beside `before` (module doc). `view`: with its JSON columns' fields."""
    more = [f for f in now if not _said_by(view, f, before)]
    fewer = [f for f in before if not _said_by(view, f, now)]
    if not more and not fewer:
        return "same"
    if not more or not fewer:
        return "more" if more else "fewer"
    apart = all(any(_means(view, f, g) == "apart" for g in fewer) for f in more)
    return "apart" if apart else "untold"


def _said_by(view: KnowledgeSnapshot, f: Form, others: Sequence[Form]) -> bool:
    """Whether a form is one of `others`, or a column one of them reads and says more of."""
    if f.kind == "column":
        return any((f.table, f.column) in g.columns() for g in others)
    return any(_means(view, f, g) == "same" for g in others)


def _of_held(held: HeldDefinition) -> Form:
    form = _computed_as(held)
    return form if held.since is None else replace(form, since=held.since.rows)


def _computed_as(held: HeldDefinition) -> Form:
    if held.kind == "condition" and held.condition is not None and not held.rows_in:
        return Form("rows", held.table, condition=held.condition)
    if held.figure is not None and (column := held.figure.column) is not None and not column.via:
        return Form("column", column.table, column=column.column)
    if held.over is None and len(held.measures) == 1 and held.measures[0].derive is None:
        return Form("figure", held.table, measure=held.measures[0])
    return Form("held", held.table, held=held)


def _of_structure(view: KnowledgeSnapshot, s: StructuredDefinition) -> Form:
    beside = [r for r in s.related_rows if r.absent or r.within_days or not r.conditions]
    if beside:
        return Form("other", said=s.model_dump_json(exclude={"left_out", "unmapped", "assigns"}))
    each: list[Condition | ConditionTree] = [
        Condition(table=c.table, column=c.column, op=c.op, value=c.value)
        for c in [*s.conditions, *(c for r in s.related_rows for c in r.conditions)]
    ]
    for c in s.comparisons:
        one, other = (
            Expression(column=ColumnRef(table=c.table, column=name)) for name in (c.column, c.other)
        )
        scaled = Expression(op="*", left=Expression(number=c.factor), right=other)
        held_to = NumbersCompared(expression=one, op=c.op, other=scaled)
        each.append(ConditionTree(compared=held_to))
    counts = s.table and s.aggregation and _counts_rows(view, s.table, s.aggregation, s.column)
    codes = {(c.table, c.column, c.value) for c in s.code_labels}
    if not each and len(codes) == 1 and (counts or not s.aggregation):
        # The name of one value is the rows that hold it.
        [(table, column, value)] = codes
        each = [Condition(table=table, column=column, op="=", value=value)]
    rows = None if not each else each[0] if len(each) == 1 else ConditionTree(all_of=each)
    if s.table and s.aggregation and not counts:
        kept = [rows] if rows is not None else []
        figure = Measure(
            table=s.table, aggregation=s.aggregation, column=s.column, filters=kept, label=s.table
        )
        return Form("figure", s.table, measure=figure)
    if rows is not None:
        return Form("rows", s.table or next(iter(_read(rows)))[0], condition=rows)
    if codes:
        return Form("codes", codes=tuple(sorted(codes)))
    if not s.aggregation and (places := places_of(s)):
        return Form("column", places[0][0], column=places[0][1])
    return Form("other", said=s.model_dump_json(exclude={"left_out", "unmapped", "assigns"}))


def _read(rows: Condition | ConditionTree) -> list[Column]:
    return [(m.table, m.column) for _, m in _walk(rows) if isinstance(m, Condition | ColumnRef)]


def _days(view: KnowledgeSnapshot, *parts: Condition | ConditionTree | Measure) -> Set[Column]:
    read = {
        (m.table or "", m.column)
        for part in parts
        for _, m in _walk(part)
        if isinstance(m, Condition | ColumnRef | DatePoint)
    }
    return {(t, c) for t, c in read if told_as(view, t, c) == "day"}


def _means(view: KnowledgeSnapshot, a: Form, b: Form) -> Literal["same", "apart", "untold"]:
    """Whether two forms are one thing, or two, told on rows."""
    if a == b:
        return "same"
    if a.since != b.since:
        return "apart"  # one of them says nothing of some rows the other counts
    if a.condition is not None and b.condition is not None:
        days = _days(view, a.condition, b.condition)
        rows, others = told_by_columns([a.condition, b.condition], days)
        if conditions_alike(rows, others, days):
            return "same" if _one_each(view, a.table, b.table) else "untold"
        return "apart" if conditions_apart(rows, others, days) else "untold"
    if a.measure is not None and b.measure is not None:
        each = [_rows_counted(view, m) for m in (a.measure, b.measure)]
        days = _days(view, *each)
        one, other = ([m] for m in told_by_columns(each, days))
        if measures_alike(one, other, days):
            return "same"
        return "apart" if measures_apart(one, other, days) else "untold"
    if a.held is not None and b.held is not None:
        if alike(view, a.held, b.held):
            return "same"
        plain = a.held.over is None and b.held.over is None
        if a.held.measures and b.held.measures and plain:
            days = _of_days(view, a.held, b.held)
            read = told_by_columns([a.held, b.held], days)
            one, other = ([_rows_counted(view, m) for m in x.measures] for x in read)
            apart = measures_apart(one, other, days)
            return "apart" if apart else "untold"
        return "apart"
    if a.kind == "codes" and b.kind == "codes":
        return "apart"
    return "untold" if "other" in (a.kind, b.kind) else "apart"


def _one_each(view: KnowledgeSnapshot, a: str, b: str) -> bool:
    """Whether the rows of two tables are one each of the same things: one table, or two a
    relation of one row to one ties, through others as well."""
    met = [a]
    for t in met:
        for j in view.joins:
            ends = (j.child_table, j.parent_table)
            if j.cardinality == "1:1" and t in ends:
                met += [x for x in ends if x not in met]
    return b in met
