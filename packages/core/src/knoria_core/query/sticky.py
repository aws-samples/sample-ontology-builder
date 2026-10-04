"""A condition on a value held on day after day is read one of two ways, chosen and said.

A daily snapshot's lifecycle code (knowledge/dynamics.lifecycle: its states entered by
events, RETURN beside CHURN; or as a person said it) whose value is a state an entity stays
in (`sticky`, CHURN) answers two questions: who entered it that day ("이탈한 유저", the day's
churns), or who holds it ("이탈 상태인 유저", every churned user). Which one a question
asks is in its language, so the model writing the spec says it (`Condition.reading`), and
says it every time: a condition on a sticky value with no reading is refused here, by its
code, the retry told the two readings; a reading on any other value is refused too, as
no reading of anything. The answer says which was read (notes `condition.entries`,
`condition.holders`). One check, before either compiler reads the spec.
"""

from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel

from knoria_core.knowledge.dynamics import lifecycle
from knoria_core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from knoria_core.query.notes import Note, note
from knoria_core.query.spec import Condition, QuerySpec

READ = ("=", "in")


def conditions(model: Any) -> Iterator[Condition]:
    """Every condition a spec holds, wherever it holds one."""
    if isinstance(model, Condition):
        yield model
    elif isinstance(model, BaseModel):
        for name in type(model).model_fields:
            yield from conditions(getattr(model, name))
    elif isinstance(model, list | tuple):
        for item in model:
            yield from conditions(item)


def _column(snapshot: KnowledgeSnapshot, c: Condition) -> ColumnKnowledge | None:
    table = next((t for t in snapshot.tables if t.id == c.table), None)
    return next((x for x in table.columns if x.name == c.column), None) if table else None


def sticky_values(snapshot: KnowledgeSnapshot, c: Condition) -> list[str]:
    """The values the condition asks for that are held on day after day."""
    column = _column(snapshot, c)
    if column is None or not column.value_dynamics or not lifecycle(column):
        return []
    asked = c.value if isinstance(c.value, list) else [c.value]
    return [v for v in asked if (d := column.value_dynamics.get(v)) and d.kind == "sticky"]


def reading_problem(snapshot: KnowledgeSnapshot, c: Condition) -> tuple[str, dict[str, str]] | None:
    """Why the condition's reading cannot be taken, as a refusal's code and values: none
    said of a sticky value, one said of anything else, or entries of a value some of whose
    values are not sticky."""
    sticky = sticky_values(snapshot, c) if c.op in READ else []
    said = {"column": c.column, "values": ", ".join(sticky)}
    if sticky and c.reading is None:
        return "condition.sticky_reading", said
    if c.reading is not None and not sticky:
        return "condition.reading_unneeded", {"column": c.column, "reading": c.reading}
    asked = c.value if isinstance(c.value, list) else [c.value]
    if c.reading == "entries" and len(sticky) < len(asked):
        return "condition.entries_mixed", said
    return None


def metric_conditions(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[tuple[str, Condition]]:
    """Each measure's metric's own conditions, as conditions read by the measure's
    reading (Measure.reading): (the measure's label, the condition)."""
    found = []
    measures = [*spec.measures, *(spec.over.measures if spec.over else [])]
    for m in measures:
        metric = next((x for x in snapshot.metrics if x.id == m.metric), None) if m.metric else None
        for f in metric.filters if metric else []:
            found.append(
                (
                    m.label,
                    Condition(
                        table=metric.table,
                        column=f.column,
                        op=f.op,
                        value=f.value,
                        reading=m.reading,
                    ),
                )
            )
    return found


def _measure_problem(
    snapshot: KnowledgeSnapshot, label: str, read: list[Condition], reading: str | None
) -> tuple[str, dict[str, str]] | None:
    sticky = [v for c in read for v in (sticky_values(snapshot, c) if c.op in READ else [])]
    if sticky and reading is None:
        return "measure.sticky_reading", {"measure": label, "values": ", ".join(sticky)}
    if reading is not None and not sticky:
        return "measure.reading_unneeded", {"measure": label, "reading": reading}
    return None


def problems(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[tuple[str, dict[str, str]]]:
    found = [p for c in conditions(spec) if (p := reading_problem(snapshot, c)) is not None]
    by_measure: dict[str, list[Condition]] = {}
    for label, c in metric_conditions(snapshot, spec):
        by_measure.setdefault(label, []).append(c)
    for m in [*spec.measures, *(spec.over.measures if spec.over else [])]:
        if p := _measure_problem(snapshot, m.label, by_measure.get(m.label, []), m.reading):
            found.append(p)
    return found


def readings_said(snapshot: KnowledgeSnapshot, spec: QuerySpec) -> list[Note]:
    """Which reading each condition on a sticky value was counted by, said once each."""
    said: dict[tuple[str, str, str], Note] = {}
    for c in [*conditions(spec), *(c for _, c in metric_conditions(snapshot, spec))]:
        if c.reading is None:
            continue
        column = _column(snapshot, c)
        label = (column.label if column else "") or c.column
        for value in sticky_values(snapshot, c):
            said.setdefault(
                (c.reading, label, value),
                note(f"condition.{c.reading}", column=label, value=value),
            )
    return list(said.values())
