"""What a change to the knowledge would reach, before it is applied.

Two snapshots are compared, the active one and the candidate the change would make, so
every kind of edit is covered the same way, including what the edit sets off (rules
inherited through joins, date-aligned joins, derived concepts):

- the records that differ, and the records that depend on them (a metric on a changed
  column, a term that refers to a changed table, a concept bound to it);
- the questions people asked, read again: each saved QuerySpec is compiled on both by the
  plan compiler, which answers questions, and a question whose SQL differs is one whose
  answer may change, or can no longer be given.

Running the differing SQL to compare results is the caller's: it reaches the data.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel

from core.knowledge.model import KnowledgeSnapshot
from core.query.plan import PlanBug, PlanRefusal, compile_plan
from core.query.plan.periods import today
from core.query.settle import SenseReading, by_sense
from core.query.spec import QuerySpec

log = logging.getLogger(__name__)

RecordKind = Literal[
    "table", "column", "join", "code_list", "concept", "relation", "relation_type", "metric", "term"
]


class Reached(BaseModel):
    kind: RecordKind
    id: str
    label: str
    how: Literal["added", "removed", "changed", "depends"]
    # For a record that depends on a changed one: which one.
    through: str = ""


def _records(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], tuple[str, dict[str, Any]]]:
    """Every record by (kind, id): its label and its content. Its words in other languages
    (`i18n`, forms.py) are content of their own, under `$i18n`: a record whose forms alone
    changed is changed, and nothing resting on it is reached (its meaning is the same)."""
    found: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}

    def put(kind: str, key: str, label: str, record: BaseModel) -> None:
        content = record.model_dump(mode="json")
        content["$i18n"] = content.pop("i18n", {})
        found[(kind, key)] = (label, content)

    for table in snapshot.tables:
        put("table", table.id, table.label or table.name, table.model_copy(update={"columns": []}))
        for column in table.columns:
            put("column", f"{table.id}.{column.name}", column.label or column.name, column)
    for join in snapshot.joins:
        put("join", join.id, f"{join.child_table} → {join.parent_table}", join)
    for domain in snapshot.code_domains:
        put("code_list", domain.id, domain.id, domain)
    for concept in snapshot.concepts:
        put("concept", concept.name, concept.label, concept)
    for relation in snapshot.concept_relations:
        put("relation", relation.id, relation.id, relation)
    for kind in snapshot.relation_types:
        put("relation_type", kind.name, kind.label, kind)
    for metric in snapshot.metrics:
        put("metric", metric.id, metric.label, metric)
    for term in snapshot.terms:
        put("term", term.term, term.term, term)
    return found


def _without_forms(content: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in content.items() if k != "$i18n"}


def _depends_on(snapshot: KnowledgeSnapshot) -> Iterable[tuple[tuple[str, str], str, str]]:
    """(record, its label, what it depends on) for records that rest on others."""
    for metric in snapshot.metrics:
        key = ("metric", metric.id)
        yield key, metric.label, f"table:{metric.table}"
        for column in [
            metric.target_column,
            metric.time_column,
            *(f.column for f in metric.filters),
        ]:
            if column:
                yield key, metric.label, f"column:{metric.table}.{column}"
        if metric.divide_by:
            yield key, metric.label, f"metric:{metric.divide_by}"
    for term in snapshot.terms:
        for ref in term.refers:
            if ref.table:
                yield ("term", term.term), term.term, f"table:{ref.table}"
                if ref.column:
                    yield ("term", term.term), term.term, f"column:{ref.table}.{ref.column}"
    for concept in snapshot.concepts:
        for binding in concept.bindings:
            yield ("concept", concept.name), concept.label, f"table:{binding.table}"
            for column in binding.columns:
                yield ("concept", concept.name), concept.label, f"column:{binding.table}.{column}"
    for relation in snapshot.concept_relations:
        for concept in (relation.subject, relation.object):
            yield ("relation", relation.id), relation.id, f"concept:{concept}"
    for relation in snapshot.relation_types:
        for concept in (relation.domain, relation.range):
            yield ("relation_type", relation.name), relation.label, f"concept:{concept}"
    for join in snapshot.joins:
        for table in (join.child_table, join.parent_table):
            yield ("join", join.id), f"{join.child_table} → {join.parent_table}", f"table:{table}"


def reached(before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> list[Reached]:
    """The records the change adds, removes or changes, then those resting on them."""
    old, new = _records(before), _records(after)
    found: list[Reached] = []
    touched: dict[str, str] = {}
    for key in dict.fromkeys([*old, *new]):
        kind, record_id = key
        if key not in old:
            how = "added"
        elif key not in new:
            how = "removed"
        elif old[key][1] != new[key][1]:
            how = "changed"
        else:
            continue
        label = (new.get(key) or old[key])[0]
        found.append(Reached(kind=kind, id=record_id, label=label, how=how))
        if how == "changed" and _without_forms(old[key][1]) == _without_forms(new[key][1]):
            continue  # its words in another language alone: nothing rests on those
        touched[f"{kind}:{record_id}"] = label
    seen = {(r.kind, r.id) for r in found}
    for key, label, target in _depends_on(after):
        if target in touched and key not in seen:
            seen.add(key)
            found.append(
                Reached(kind=key[0], id=key[1], label=label, how="depends", through=touched[target])
            )
    return found


class Reread(BaseModel):
    """A question read on both snapshots."""

    question_id: str
    question: str
    confirmed: bool
    how: Literal["same", "changes", "breaks", "mends"]
    before_sql: str = ""
    after_sql: str = ""
    # Where both read: the source that runs them.
    table: str = ""
    before_table: str = ""
    after_table: str = ""
    error: str = ""


@dataclass
class Asked:
    question_id: str
    question: str
    spec: QuerySpec
    # Confirmed by its person: what the knowledge must keep answering the same way.
    confirmed: bool = False


def _compiled(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str, day: date
) -> tuple[str, str, str]:
    """The SQL, its base table, and why it cannot be written, as the answer path compiles
    a spec: each metric read by the question's sense of time (settle.by_sense), then the
    plan. Its refusal, or a plan's mistake (logged), is said as "[code] words"."""
    reading = by_sense(snapshot, spec) if spec.answerable else SenseReading(spec)
    if reading.refused:
        return "", "", f"[{reading.code}] {reading.refused}"
    try:
        compiled = compile_plan(
            snapshot, reading.spec, today_is=day, question=question, sense_read=reading.read
        )
    except PlanRefusal as error:
        return "", "", f"[{error.code}] {error.text}"
    except PlanBug as error:
        log.error("impact: the plan's mistake on a saved question: %s", error)
        return "", "", f"[{error.code}] {error.text}"
    except (KeyError, ValueError) as error:
        return "", "", str(error)
    return compiled.sql, compiled.base_table, ""


def reread(
    before: KnowledgeSnapshot, after: KnowledgeSnapshot, asked: Iterable[Asked]
) -> list[Reread]:
    """Each question compiled on both snapshots, on one day; those whose SQL differs come
    first."""
    day = today()
    found = []
    for question in asked:
        old_sql, old_table, old_error = _compiled(before, question.spec, question.question, day)
        new_sql, new_table, new_error = _compiled(after, question.spec, question.question, day)
        if old_sql and not new_sql:
            how = "breaks"
        elif new_sql and not old_sql:
            how = "mends"
        elif old_sql == new_sql:
            how = "same"
        else:
            how = "changes"
        found.append(
            Reread(
                question_id=question.question_id,
                question=question.question,
                confirmed=question.confirmed,
                how=how,
                before_sql=old_sql,
                after_sql=new_sql,
                before_table=old_table,
                after_table=new_table,
                table=new_table or old_table,
                error=new_error or old_error,
            )
        )
    order = {"breaks": 0, "changes": 1, "mends": 2, "same": 3}
    return sorted(found, key=lambda r: (order[r.how], not r.confirmed))
