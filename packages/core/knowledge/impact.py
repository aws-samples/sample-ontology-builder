"""What a change to the knowledge would reach, before it is applied.

Two snapshots are compared, the active one and the candidate the change would make, so
every kind of edit is covered the same way, including what the edit sets off (rules
inherited through joins, date-aligned joins, derived concepts):

- the records that differ, and every record resting on them, followed to the end (a
  metric on a changed column, a ratio over that metric, a term that refers to a changed
  table, a concept bound to it), each said with what it does to answers: it breaks them
  (a record removed, or one a removed record held up), it may change them (a
  computation, a condition, a join, a row rule, a denominator), or it changes only how
  things are said (labels, descriptions, synonyms, other languages' forms), which
  nothing resting on the record reads;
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
from core.query.defined_concepts import with_definitions
from core.query.plan import PlanBug, PlanCompiled, PlanRefusal, compile_plan
from core.query.plan.periods import today
from core.query.refusals import KO
from core.query.settle import SenseReading, by_sense
from core.query.spec import QuerySpec
from core.query.withheld_defaults import carried

log = logging.getLogger(__name__)

RecordKind = Literal[
    "table", "column", "join", "code_list", "concept", "relation", "relation_type", "metric", "term"
]
# What a reached record does to answers: "breaks" (it, or a record it rests on, is gone),
# "answers" (what is computed may differ), "words" (only how it is said).
Effect = Literal["breaks", "answers", "words"]
EFFECTS: tuple[Effect, ...] = ("breaks", "answers", "words")

# The fields of a record that say it without computing it: a change to these alone is a
# change of words (its other languages' forms are under $i18n).
WORD_FIELDS = frozenset({"label", "description", "synonyms", "$i18n"})


class Reached(BaseModel):
    kind: RecordKind
    id: str
    label: str
    labels: dict[str, str] = {}
    how: Literal["added", "removed", "changed", "depends"]
    # For a record that depends on a changed one: the changed record it rests on, however
    # many records lie between (the first cause).
    through: str = ""
    effect: Effect = "answers"


def _records(snapshot: KnowledgeSnapshot) -> dict[tuple[str, str], tuple[str, dict[str, Any]]]:
    """Every record by (kind, id): its label and its content. Its words in other languages
    (`i18n`, forms.py) are content of their own, under `$i18n`: a record whose forms alone
    changed is changed, and nothing resting on it is reached (its meaning is the same)."""
    found: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}

    def put(kind: str, key: str, label: str, record: BaseModel) -> None:
        content = record.model_dump(mode="json")
        content["$i18n"] = content.pop("i18n", {})
        if "unknown_forms" in content:  # a metric's unknowns' (forms.unknown_id)
            content["$i18n"] = {**content["$i18n"], "$unknowns": content.pop("unknown_forms")}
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


def _computed(content: dict[str, Any]) -> dict[str, Any]:
    """A record's content without its words (WORD_FIELDS): what answers read of it."""
    return {k: v for k, v in content.items() if k not in WORD_FIELDS}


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
        key = ("term", term.term)
        for ref in term.refers:
            if ref.table:
                yield key, term.term, f"table:{ref.table}"
                if ref.column:
                    yield key, term.term, f"column:{ref.table}.{ref.column}"
        # A concept a person defined rests on all its definition reads: its table, the
        # columns of its conditions and rows, the concepts it is made of (a change to one
        # reaches every concept made of it), the relations it is put in.
        structure = term.structure
        if structure is None:
            continue
        if structure.table:
            yield key, term.term, f"table:{structure.table}"
        for c in [
            *structure.conditions,
            *(c for r in structure.related_rows for c in r.conditions),
        ]:
            yield key, term.term, f"column:{c.table}.{c.column}"
        for related in structure.related_rows:
            yield key, term.term, f"table:{related.table}"
            if related.time_column:
                yield key, term.term, f"column:{related.table}.{related.time_column}"
        for used in [*structure.uses, *structure.broader]:
            yield key, term.term, f"term:{used}"
        for relation in structure.relations:
            yield key, term.term, f"relation_type:{relation.relation}"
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
            if concept:  # "": any concept, none to rest on
                yield ("relation_type", relation.name), relation.label, f"concept:{concept}"
    for join in snapshot.joins:
        for table in (join.child_table, join.parent_table):
            yield ("join", join.id), f"{join.child_table} → {join.parent_table}", f"table:{table}"


def reached(before: KnowledgeSnapshot, after: KnowledgeSnapshot) -> list[Reached]:
    """The records the change adds, removes or changes, then every record resting on them,
    followed through records resting on those (a ratio over a metric over a changed
    column), each once: a cycle of records resting on each other ends where it began."""
    old, new = _records(before), _records(after)
    found: list[Reached] = []
    # The records answers may read differently: target -> (first cause's label, effect).
    touched: dict[str, tuple[str, Effect]] = {}
    for key in dict.fromkeys([*old, *new]):
        kind, record_id = key
        effect: Effect
        if key not in old:
            how, effect = "added", "answers"
        elif key not in new:
            how, effect = "removed", "breaks"
        elif old[key][1] != new[key][1]:
            how = "changed"
            words = _computed(old[key][1]) == _computed(new[key][1])
            effect = "words" if words else "answers"
        else:
            continue
        label = (new.get(key) or old[key])[0]
        found.append(Reached(kind=kind, id=record_id, label=label, how=how, effect=effect))
        if effect != "words":
            touched[f"{kind}:{record_id}"] = (label, effect)
    # A record that rests on a removed one may itself be gone: both snapshots' edges.
    resting: dict[str, list[tuple[tuple[str, str], str]]] = {}
    for snapshot in (after, before):
        for key, label, target in _depends_on(snapshot):
            entries = resting.setdefault(target, [])
            if all(k != key for k, _ in entries):
                entries.append((key, label))
    seen = {(r.kind, r.id) for r in found}
    queue = list(touched)
    while queue:
        target = queue.pop(0)
        cause, effect = touched[target]
        for key, label in resting.get(target, []):
            if key in seen:
                continue
            seen.add(key)
            found.append(
                Reached(
                    kind=key[0], id=key[1], label=label, how="depends", through=cause, effect=effect
                )
            )
            following = f"{key[0]}:{key[1]}"
            if following not in touched:
                touched[following] = (cause, effect)
                queue.append(following)
    for record in found:
        key = (record.kind, record.id)
        forms = (new.get(key) or old[key])[1]["$i18n"]
        record.labels = {
            language: form["label"]
            for language, form in forms.items()
            if language != "$unknowns" and form.get("label")
        }
    return found


def effects(found: Iterable[Reached]) -> dict[str, int]:
    """How many reached records break answers, may change them, or change only words."""
    counted = dict.fromkeys(EFFECTS, 0)
    for record in found:
        counted[record.effect] += 1
    return counted


class Reread(BaseModel):
    """A question read on both snapshots."""

    question_id: str
    question: str
    confirmed: bool
    how: Literal["same", "changes", "breaks", "mends"]
    # A reference case was saved from it (its origin_question): a test someone kept.
    referenced: bool = False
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
    # A reference case was saved from it.
    referenced: bool = False


def planned(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str, day: date
) -> PlanCompiled | str:
    """A stored answer's spec compiled as the answer path compiles it: the concepts people
    defined held to their definitions as this snapshot says them (defined_concepts), each
    metric read by the question's sense of time (settle.by_sense), then the plan. Why it
    cannot be written, its refusal or a plan's mistake (logged), is said as "[code] words"."""
    defined = with_definitions(snapshot, spec, question, day)
    if defined.refused is not None:
        said = defined.refused
        return f"[{said.code}] {KO[said.code].format(**said.params)}"
    spec = defined.spec
    reading = by_sense(snapshot, spec) if spec.answerable else SenseReading(spec)
    if reading.refused:
        return f"[{reading.code}] {reading.refused}"
    try:
        return compile_plan(
            snapshot, reading.spec, today_is=day, question=question, sense_read=reading.read
        )
    except PlanRefusal as error:
        return f"[{error.code}] {error.text}"
    except PlanBug as error:
        log.error("impact: the plan's mistake on a saved question: %s", error)
        return f"[{error.code}] {error.text}"
    except (KeyError, ValueError) as error:
        return str(error)


def compiled(
    snapshot: KnowledgeSnapshot, spec: QuerySpec, question: str, day: date
) -> tuple[str, str, str]:
    """`planned`'s SQL, its base table, and why it cannot be written."""
    made = planned(snapshot, spec, question, day)
    return ("", "", made) if isinstance(made, str) else (made.sql, made.base_table, "")


def reread(
    before: KnowledgeSnapshot, after: KnowledgeSnapshot, asked: Iterable[Asked]
) -> list[Reread]:
    """Each question compiled on both snapshots, on one day; those whose SQL differs come
    first."""
    day = today()
    found = []
    for question in asked:
        old_sql, old_table, old_error = compiled(before, question.spec, question.question, day)
        spec = carried(question.spec, before, after)
        new_sql, new_table, new_error = compiled(after, spec, question.question, day)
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
                referenced=question.referenced,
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
    return sorted(found, key=lambda r: (order[r.how], not r.confirmed, not r.referenced))
