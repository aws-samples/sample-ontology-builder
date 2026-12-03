"""The relations a defined concept is made of, read onto the data (docs/CONCEPT-DEFINITIONS-
ONTOLOGY.md §4, §5, §7): a relation a person realized between two tables (RelationRealization,
reviewed like a join) is computed; any other is undecidable, as before.

A use of a relation (DefinitionRelation: 근처, 역, 500m) is the definition's rows near a
target's (spec Near): those of the definition's table within the use's distance, straight-line
on the sphere, of a row of the target's table that the target's conditions keep. The target is
read as the rows of a table, never an individual of its own:

- a defined concept ("역세권 아파트" near "스타벅스 매장"): its table and its conditions;
- a concept (역): the table of its things (the concept's identity bindings), with the use's own
  conditions if it says any;
- a named thing (이마트, 스타벅스) said by the use's conditions on the target's table
  ("brand = 이마트"); one the use says no condition of is not yet bound to a value of the data.

The realization read is the relation's one between the definition's table and the target's.
Within it ("500m 이내", no bound said), the rows near one (a distance at most it); at least so
far ("1km 이상"), those near none nearer than it. "Exactly so far" is not computed.

A use that says no distance ("역 근처") is asked at question time (a clarification of kind
value, in metres), never filled with a default: the person's answer to it in the conversation
(`answered`, the asked words and the reply) is used for that question, and a spec kept with an
answered distance keeps it. Only the engines that compute a distance on the sphere count one:
every source's queries run on Athena (a database of another engine is read through an Athena
FEDERATED catalog, its rows computed by Athena), the one engine here.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from core.knowledge.model import (
    DefinitionCondition,
    DefinitionRelation,
    KnowledgeSnapshot,
    RelationRealization,
    RelationType,
    TableKnowledge,
    condition_problem,
    normalized,
)
from core.query.notes import Note, note
from core.query.spec import Clarification, Condition, Near

# The engines a distance on the sphere is computed on, and the one each table's queries run on.
ENGINES = frozenset({"athena"})
# A use's value in its relation's unit, as metres.
METRES = {"m": 1.0, "km": 1000.0, "cm": 0.01}
_SIGNS = {"<=": "≤", ">=": "≥", "=": "="}
# A distance as a person answers one: a number and what is written right after it, a
# unit symbol of METRES (the knowledge's own units), metres when nothing is.
_ANSWER = re.compile(r"(\d+(?:\.\d+)?)\s*([^\d\s.,]*)")


def engine_of(table: TableKnowledge) -> str:
    """The engine `table`'s queries run on (module doc)."""
    return "athena"


def part_of(snapshot: KnowledgeSnapshot, r: DefinitionRelation) -> str:
    """A use as a part of its definition is said ("강남역 근처 ≤300m")."""
    units = {t.name: t.parameter.unit for t in snapshot.relation_types if t.parameter}
    said = f"{r.target} {r.relation}"
    if r.value is not None:
        said += f" {_SIGNS.get(r.op or '', '')}{r.value:g}{units.get(r.relation, '')}"
    return said


def asked_words(term: str, r: DefinitionRelation) -> str:
    """The words a use's distance is asked by, and its answer read back by."""
    return f"{term} · {r.target} {r.relation}"


def answered_metres(text: str) -> float | None:
    """The distance a person's answer says, in metres: one number, in the unit asked (m)
    or written by a unit symbol the knowledge measures in (METRES: 0.5 km). None unless it
    says one number so; a unit written in words of a language is not read (asked again),
    as no list of such words is kept."""
    found = _ANSWER.findall(unicodedata.normalize("NFKC", text))
    if len(found) != 1:
        return None
    number, unit = found[0]
    factor = METRES.get(unit.casefold() or "m")
    if factor is None:
        return None
    metres = float(number) * factor
    return metres if metres > 0 else None


@dataclass
class Reading:
    """A definition's relations read onto the data: the spec's Near of each, the notes saying
    them, the parts the data cannot decide, and the distance to ask, if any."""

    nears: list[Near] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    undecidable: list[str] = field(default_factory=list)
    asking: Clarification | None = None


@dataclass(frozen=True)
class DefinitionTarget:
    """A defined concept as a target's rows: its table and its conditions (only a concept of
    conditions alone is one)."""

    table: str
    conditions: list[DefinitionCondition]


@dataclass(frozen=True)
class _Target:
    table: str
    conditions: list[DefinitionCondition]


def _target(
    snapshot: KnowledgeSnapshot, r: DefinitionRelation, defined: Mapping[str, DefinitionTarget]
) -> _Target | str:
    """The rows `r` relates to (module doc), or why they are not known."""
    own = [normalized(c) for c in r.conditions]
    if r.target_kind == "term":
        found = defined.get(r.target.casefold())
        if found is None:
            return "대상 정의를 셀 수 없음"
        return _Target(found.table, [*found.conditions, *own])
    tables = {c.table for c in own}
    if not tables and r.target_kind == "concept":
        concept = next((c for c in snapshot.concepts if c.name == r.target), None)
        tables = {b.table for b in concept.bindings if b.identity} if concept else set()
    if not tables:
        return "데이터 값에 묶이지 않음" if r.target_kind == "individual" else "대상 테이블 없음"
    if len(tables) > 1:
        return "대상 테이블이 여럿"
    return _Target(next(iter(tables)), own)


def _shown(snapshot: KnowledgeSnapshot, r: DefinitionRelation) -> str:
    """What a use relates to, as a note names it: a concept by its label, else its word."""
    if r.target_kind == "concept":
        concept = next((c for c in snapshot.concepts if c.name == r.target), None)
        if concept is not None and concept.label:
            return concept.label
    return r.target


def _realization(relation: RelationType, table: str, target: str) -> RelationRealization | None:
    return next(
        (z for z in relation.realizations if (z.domain_table, z.range_table) == (table, target)),
        None,
    )


def _distance(
    term: str,
    r: DefinitionRelation,
    relation: RelationType,
    answered: Sequence[Mapping[str, str]],
    before: Sequence[Near],
    target: _Target,
) -> tuple[float, bool] | str | Clarification:
    """The use's distance in metres and whether the person answered it; why it is none; or
    the question asking it."""
    if r.value is not None:
        unit = relation.parameter.unit if relation.parameter else "m"
        if unit not in METRES:
            return f"단위 {unit}"
        if r.value <= 0:
            return "거리 없음"
        return r.value * METRES[unit], False
    words = asked_words(term, r)
    said = [answered_metres(a.get("meaning", "")) for a in answered if a.get("term") == words]
    if said and said[-1] is not None:
        return said[-1], True
    kept = next(
        (
            n.within_m
            for n in before
            if n.defined == term
            and n.answered
            and n.target == target.table
            and n.filters == [_condition(c) for c in target.conditions]
        ),
        None,
    )
    if kept is not None:
        return kept, True
    return Clarification(
        kind="value",
        term=words,
        question=f"'{term}' 정의의 '{r.target} {r.relation}'은(는) 몇 m 이내인가요?",
        unit="m",
    )


def _condition(c: DefinitionCondition) -> Condition:
    return Condition(table=c.table, column=c.column, op=c.op, value=c.value)  # type: ignore[arg-type]


def realized(
    snapshot: KnowledgeSnapshot,
    term: str,
    table: str | None,
    relations: Sequence[DefinitionRelation],
    defined: Mapping[str, DefinitionTarget],
    answered: Sequence[Mapping[str, str]] = (),
    before: Sequence[Near] = (),
) -> Reading:
    """The relations of the definition of `term` (of the rows of `table`) read onto the data
    (module doc). `defined`: the defined concepts a use may relate to, by their folded word."""
    reading = Reading()
    types = {t.name: t for t in snapshot.relation_types}
    tables = {t.id: t for t in snapshot.tables}
    for r in relations:
        part = part_of(snapshot, r)
        relation = types.get(r.relation)
        if relation is None or not relation.realizations:
            reading.undecidable.append(part)
            continue
        target = _target(snapshot, r, defined)
        if table is None or isinstance(target, str):
            reading.undecidable.append(f"{part} ({target if table else '정의의 테이블 없음'})")
            continue
        problems = [p for c in target.conditions if (p := condition_problem(c))]
        problems += [f"{c.table}.{c.column}" for c in target.conditions if c.table != target.table]
        if problems:
            reading.undecidable.append(f"{part} ({', '.join(problems)})")
            continue
        if _realization(relation, table, target.table) is None:
            reading.undecidable.append(f"{part} ({table}→{target.table} 실현 없음)")
            continue
        ends = [tables.get(table), tables.get(target.table)]
        missing = [t.id for t in ends if t is not None and t.geo is None]
        if None in ends or missing:
            reading.undecidable.append(f"{part} (좌표 없음: {', '.join(missing) or target.table})")
            continue
        engines = sorted({engine_of(t) for t in ends if t is not None} - ENGINES)
        if engines:
            reading.undecidable.append(f"{part} ({', '.join(engines)}에서는 거리를 재지 않음)")
            continue
        if r.op == "=":
            reading.undecidable.append(f"{part} (거리가 꼭 그만큼인 곳)")
            continue
        distance = _distance(term, r, relation, answered, before, target)
        if isinstance(distance, str):
            reading.undecidable.append(f"{part} ({distance})")
            continue
        if isinstance(distance, Clarification):
            reading.asking = reading.asking or distance
            continue
        metres, asked = distance
        far = r.op == ">="
        near = Near(
            table=table,
            target=target.table,
            filters=[_condition(c) for c in target.conditions],
            within_m=metres,
            inclusive=not far,
            present=not far,
            defined=term,
            answered=asked,
        )
        if near not in reading.nears:
            reading.nears.append(near)
        within = note("near.less_than" if far else "near.at_most", metres=f"{metres:g}")
        code = "defined.near_none" if far else "defined.near"
        reading.notes.append(note(code, term=term, target=_shown(snapshot, r), within=within))
        if asked:
            words = f"{r.target} {r.relation}"
            reading.notes.append(
                note("defined.near_answered", term=term, part=words, metres=f"{metres:g}")
            )
    return reading
