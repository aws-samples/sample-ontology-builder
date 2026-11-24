"""The concepts people defined in words (TermKnowledge.structure, knowledge/concept_definitions),
applied by the code to a question that uses one, never left to the model's reading of the sentence.

A question uses a defined concept when its spec says so (QuerySpec.used_terms) or its words name it
(the term or a synonym, in any language the knowledge holds it in; a longer one named holds a
shorter one inside it, "성인 프리미엄 영화" not also "프리미엄 영화"). A concept made of others
(`uses`) is each of them too, followed to the end (edit.py refuses a cycle).

Each such concept's definition is placed where the spec counts its rows: a measure, or the inner
query under `over`, whose conditions already hold one of its columns or whose rows_in read one of
its tables (the model placed the concept there: one figure of several), else the question's whole
spec (its inner query's when it has one). There, the conditions on its columns, and the rows_in of
its tables required present or absent as it requires them, are the definition's: the model's own
are taken out, the definition's added. So a figure is counted as the person defined it, whatever
the model guessed from the sentence ("120분 이상" read as "> 120"):

- a condition ("대여 요금 = 4.99", "상영 시간 >= 120"): the spec's condition, any operator;
- rows required ("최근 90일 안에 주문이 있는", "90일 동안 대여가 없는"): a rows_in of that
  table, present or absent, of the definition's table's subjects, its rows those of its
  conditions and, of `within_days`, those on its time column in the days up to the question's
  end (the last day of its period, else the day asked), whatever the question's period
  (`within: ever`, the days its own).

A breakdown by one of its columns asks for the concept and its others side by side: nothing is
placed. A definition whose rows' days cannot be told (no time column, a date written in no form
known) leaves that requirement unplaced, and the answer says so, as it says the parts no column
says (`unmapped`): counted without them, never silently. Paths writing their own SQL (Ontop, the
model's) read the definition's sentence, as before.
"""

from datetime import date, timedelta

from pydantic import BaseModel

from core.knowledge.days import newest_day
from core.knowledge.labels import labelled, note_names
from core.knowledge.model import (
    DefinitionCondition,
    DefinitionRelated,
    KnowledgeSnapshot,
    TermKnowledge,
)
from core.knowledge.sql import date_form
from core.query.notes import Note, note
from core.query.spec import Condition, InnerQuery, Measure, QuerySpec, RowsIn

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


def used(snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str) -> list[TermKnowledge]:
    """The defined concepts the question uses (module doc), each concept it is made of after it."""
    known = defined(snapshot)
    if not known:
        return []
    found: list[TermKnowledge] = [
        known[w.casefold()] for w in spec.used_terms if w.casefold() in known
    ]
    said = question.casefold()
    # Longest first, each named span taken: a shorter one inside it is that one's.
    words = sorted(((w, t) for t in known.values() for w in _words(t)), key=lambda p: -len(p[0]))
    for word, term in words:
        at = said.find(word.casefold())
        if at >= 0:
            said = said[:at] + "\0" * len(word) + said[at + len(word) :]
            found.append(term)
    every: list[TermKnowledge] = []

    def add(term: TermKnowledge) -> None:
        if any(t.term == term.term for t in every):
            return
        every.append(term)
        for name in term.structure.uses if term.structure else []:
            if (other := known.get(name.casefold())) is not None:
                add(other)

    for term in found:
        add(term)
    return every


class _Placed(BaseModel):
    conditions: list[Condition]
    rows_in: list[RowsIn]
    notes: list[Note]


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


def _condition(c: DefinitionCondition) -> Condition:
    return Condition(table=c.table, column=c.column, op=c.op, value=c.value)  # type: ignore[arg-type]


def _said(snapshot: KnowledgeSnapshot, c: DefinitionCondition) -> str:
    values = c.value if isinstance(c.value, list) else [c.value]
    column = labelled(snapshot, c.table, c.column)
    if c.op in ("is null", "is not null"):
        return f"{column} {c.op}"
    return f"{column} {_SIGNS.get(c.op, c.op)} {', '.join(values)}"


def _placed(snapshot: KnowledgeSnapshot, term: TermKnowledge, end: date) -> _Placed:
    """What the definition holds a spec to: its conditions, its rows required, and the notes
    saying them (and what it could not place)."""
    structure = term.structure
    assert structure is not None
    names = note_names(snapshot)
    conditions = [_condition(c) for c in structure.conditions]
    notes: list[Note] = []
    if structure.conditions:
        notes.append(
            note(
                "defined.conditions",
                term=term.term,
                conditions=", ".join(_said(snapshot, c) for c in structure.conditions),
            )
        )
    rows: list[RowsIn] = []
    for related in structure.related_rows:
        filters = [_condition(c) for c in related.conditions]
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
                notes.append(
                    note("defined.undated", term=term.term, other=other, days=related.within_days)
                )
                continue
            filters += [
                Condition(table=related.table, column=column, op=">=", value=low),
                Condition(table=related.table, column=column, op="<", value=high),
            ]
            notes.append(note(code, term=term.term, other=other, start=str(start), end=str(end)))
            held = next((t for t in snapshot.tables if t.id == related.table), None)
            newest = newest_day(held) if held is not None else None
            if newest is not None and newest < end:
                # Days past the data are no rows: said, never moved to the data's own days.
                notes.append(
                    note("defined.data_ends", term=term.term, other=other, newest=str(newest))
                )
        else:
            notes.append(note(f"{code}_ever", term=term.term, other=other))
        rows.append(
            RowsIn(
                table=related.table,
                filters=filters,
                present=not related.absent,
                subject=structure.table,
                within="ever",
            )
        )
    if unsaid := _unsaid(snapshot, term):
        notes.append(note("defined.unplaced", term=term.term, parts=unsaid))
    return _Placed(conditions=conditions, rows_in=rows, notes=notes)


def _unsaid(snapshot: KnowledgeSnapshot, term: TermKnowledge) -> str:
    """What of the definition no column says, in words: its words left unsaid, and each
    relation it is put in (no relation is realized over the data yet), with its value."""
    structure = term.structure
    assert structure is not None
    units = {r.name: r.parameter.unit for r in snapshot.relation_types if r.parameter}
    signs = {"<=": "≤", ">=": "≥", "=": "="}
    related = [
        f"{r.target} {r.relation}"
        + (
            f" {signs.get(r.op or '', '')}{r.value:g}{units.get(r.relation, '')}"
            if r.value is not None
            else ""
        )
        for r in structure.relations
    ]
    return ", ".join([*structure.unmapped, *related])


def _holders(spec: QuerySpec) -> list[QuerySpec | InnerQuery | Measure]:
    inner: list[QuerySpec | InnerQuery | Measure] = [spec.over] if spec.over else []
    return [*(spec.over.measures if spec.over else []), *spec.measures, *inner, spec]


def _holds(
    holder: QuerySpec | InnerQuery | Measure, columns: set[tuple[str, str]], tables: set[str]
) -> bool:
    return any((c.table, c.column) in columns for c in holder.filters) or any(
        r.table in tables for r in holder.rows_in
    )


def _broken_down(spec: QuerySpec, columns: set[tuple[str, str]], tables: set[str]) -> bool:
    dimensions = [*spec.dimensions, *(spec.over.dimensions if spec.over else [])]
    return any(
        (d.table, d.column) in columns or (d.rows_in is not None and d.rows_in.table in tables)
        for d in dimensions
    )


def _end(spec: QuerySpec, today: date) -> date:
    period = spec.over.period if spec.over and spec.over.period else spec.period
    return period.end if period is not None else today


def with_definitions(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str, today: date
) -> tuple[QuerySpec, list[Note]]:
    """`spec` held to the definitions of the defined concepts it uses (module doc), and the
    notes saying each. A spec using none, or not answerable, is as it was."""
    if not spec.answerable or spec.funnel is not None:
        return spec, []
    terms = used(snapshot, spec, question)
    if not terms:
        return spec, []
    spec = spec.model_copy(deep=True)
    said: list[Note] = []
    end = _end(spec, today)
    for term in terms:
        structure = term.structure
        assert structure is not None
        columns = {(c.table, c.column) for c in structure.conditions}
        required = {(r.table, not r.absent) for r in structure.related_rows}
        tables = {t for t, _ in required}
        if not columns and not tables:
            if unsaid := _unsaid(snapshot, term):
                said.append(note("defined.unplaced", term=term.term, parts=unsaid))
            continue
        if _broken_down(spec, columns, tables):
            continue
        placed = _placed(snapshot, term, end)
        holders = [h for h in _holders(spec) if _holds(h, columns, tables)]
        if not holders:
            holders = [spec.over if spec.over else spec]
        for holder in holders:
            holder.filters = [c for c in holder.filters if (c.table, c.column) not in columns] + [
                c.model_copy() for c in placed.conditions
            ]
            holder.rows_in = [r for r in holder.rows_in if (r.table, r.present) not in required] + [
                r.model_copy(deep=True) for r in placed.rows_in
            ]
        said.extend(n for n in placed.notes if n not in said)
    return spec, said
