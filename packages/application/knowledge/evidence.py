"""The evidence of a definition, kept beside immutable knowledge versions.

Source availability is deliberately not cached in this manifest: removing a document
or excluding it from a collection changes today's support, including for old versions.
An editor approving a document proposal is not its author.
"""

import hashlib
import json
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, Field

from application.artifacts import ArtifactStore
from application.knowledge.change_store import ChangeSet
from core.knowledge.edit import Change, apply_changes
from core.knowledge.model import KnowledgeSnapshot
from core.outside_errors import error_code


class Support(BaseModel):
    meaning: str
    ownership: Literal["document", "person", "unknown"] = "unknown"
    references: list[str] = Field(default_factory=list)
    decided_by: str = ""
    decision: str = ""
    reason: str = ""


class EvidenceLedger(BaseModel):
    format: Literal[1] = 1
    project_id: str
    version: int
    definitions: dict[str, Support] = Field(default_factory=dict)
    # Missing old records must not turn into an assertion of personal authorship.
    complete: bool = True


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def meanings(snapshot: KnowledgeSnapshot) -> dict[str, str]:
    """Identity of the definition, excluding spelling, translations and derived checks."""
    found = {}
    for term in snapshot.terms:
        found[f"term:{term.term.strip().casefold()}"] = digest(
            [
                term.meaning.strip(),
                sorted(r.model_dump_json() for r in term.refers),
                term.default_scope,
                # A default filter (2026-10-19) only where set: the digest of every other
                # term is the one stored before it.
                *(["default_filter"] if term.default_filter else []),
            ]
        )
    for concept in snapshot.concepts:
        found[f"concept:{concept.name}"] = digest(concept.description.strip())
    for relation in snapshot.relation_types:
        found[f"relation_type:{relation.name}"] = digest(
            [relation.description.strip(), relation.domain, relation.range]
        )
    for metric in snapshot.metrics:
        found[f"metric:{metric.id}"] = digest(
            metric.model_dump(
                include={
                    "table",
                    "aggregation",
                    "target_column",
                    "filters",
                    "time_column",
                    "divide_by",
                },
                mode="json",
            )
        )
    return found


def key(project: str, version: int) -> str:
    return f"projects/{project}/knowledge/v{version:04d}/evidence.json"


def read(artifacts: ArtifactStore, project: str, version: int) -> EvidenceLedger | None:
    try:
        ledger = EvidenceLedger.model_validate_json(artifacts.get_json(key(project, version)))
    except KeyError:
        return None
    except Exception as error:
        if error_code(error) in ("NoSuchKey", "404"):
            return None
        raise
    if (ledger.project_id, ledger.version) != (project, version):
        raise ValueError("근거 기록의 프로젝트 또는 지식 버전이 맞지 않습니다.")
    return ledger


def carry(previous: EvidenceLedger | None, snapshot: KnowledgeSnapshot) -> EvidenceLedger:
    values = meanings(snapshot)
    definitions = {
        target: value.model_copy(deep=True)
        for target, value in (previous.definitions.items() if previous else ())
        if values.get(target) == value.meaning
    }
    # A legacy source string is a useful association, but cannot prove that nobody
    # subsequently wrote a personal definition while retaining that string.
    for kind, items in (
        ("term", snapshot.terms),
        ("concept", snapshot.concepts),
        ("relation_type", snapshot.relation_types),
    ):
        for item in items:
            name = item.term.strip().casefold() if kind == "term" else item.name
            target = f"{kind}:{name}"
            if target not in definitions and item.source.startswith(("document:", "collection:")):
                definitions[target] = Support(
                    meaning=values[target], references=[item.source], ownership="unknown"
                )
    return EvidenceLedger(
        project_id=snapshot.project_id,
        version=snapshot.version,
        definitions=definitions,
        complete=(previous.complete if previous else True)
        and all(value.ownership != "unknown" for value in definitions.values()),
    )


def target_of(change: Change) -> str | None:
    kind = change.kind
    if kind == "term.add":
        return f"term:{change.term.term.strip().casefold()}"
    if kind.startswith("term."):
        return f"term:{change.term.strip().casefold()}"
    if kind == "concept.add":
        return f"concept:{change.name}"
    if kind.startswith("concept.") and hasattr(change, "concept"):
        return f"concept:{change.concept}"
    if kind == "relation_type.add":
        return f"relation_type:{change.relation.name}"
    if kind.startswith("relation_type.") and hasattr(change, "name"):
        return f"relation_type:{change.name}"
    if kind == "metric.add":
        return f"metric:{change.table}.{change.name}"
    if kind.startswith("metric.") or kind == "proposal.accept":
        return f"metric:{change.metric}"
    return None


def defines(change: Change) -> bool:
    """A label or synonym edit alone does not make a document's definition personal."""
    if change.kind in ("term.add", "concept.add", "relation_type.add", "metric.add"):
        return True
    if change.kind == "term.update":
        return change.meaning is not None
    if change.kind == "metric.update":
        return (
            any(
                getattr(change, field) is not None
                for field in ("aggregation", "target_column", "filters", "time_column", "divide_by")
            )
            or change.clear_target
            or change.clear_time
            or change.clear_divide_by
        )
    return False


def declares(change: Change, snapshot: KnowledgeSnapshot) -> bool:
    """Whether the recorded edit actually describes the version's final definition.

    Old batches could contain superseded edits and no-op concept additions. Neither
    supplies provenance for the different value that the version ultimately kept.
    """
    if change.kind in ("term.add", "term.update"):
        name = change.term.term if change.kind == "term.add" else change.term
        term = next((t for t in snapshot.terms if t.term.casefold() == name.casefold()), None)
        if term is None:
            return False
        if change.kind == "term.add":
            return (
                term.meaning.strip() == change.term.meaning.strip()
                and sorted(r.model_dump_json() for r in term.refers)
                == sorted(r.model_dump_json() for r in change.term.refers)
                and term.default_scope == change.term.default_scope
                and term.default_filter == change.term.default_filter
            )
        return (
            change.meaning is not None
            and term.meaning.strip() == change.meaning.strip()
            and (change.refers is None or term.refers == change.refers)
            and (change.default_scope is None or term.default_scope == change.default_scope)
            and (change.default_filter is None or term.default_filter == change.default_filter)
        )
    if change.kind == "concept.add":
        return any(
            c.name == change.name and c.description.strip() == change.description.strip()
            for c in snapshot.concepts
        )
    if change.kind == "relation_type.add":
        relation = change.relation
        return any(
            r.name == relation.name
            and (r.domain, r.range, r.description.strip())
            == (relation.domain, relation.range, relation.description.strip())
            for r in snapshot.relation_types
        )
    if change.kind in ("metric.add", "metric.update"):
        id = f"{change.table}.{change.name}" if change.kind == "metric.add" else change.metric
        metric = next((m for m in snapshot.metrics if m.id == id), None)
        if metric is None:
            return False
        if change.kind == "metric.add":
            values = change.definition.model_dump(exclude={"label", "description", "synonyms"})
        else:
            values = {
                k: v
                for k, v in change.model_dump().items()
                if k in ("aggregation", "target_column", "filters", "time_column", "divide_by")
                and v is not None
            }
            for flag, field in (
                (change.clear_target, "target_column"),
                (change.clear_time, "time_column"),
                (change.clear_divide_by, "divide_by"),
            ):
                if flag:
                    values[field] = None
        actual = metric.model_dump()
        return all(actual.get(k) == v for k, v in values.items())
    return False


def references(change_set: ChangeSet, index: int) -> list[str]:
    refs = change_set.evidence_by_change.get(index)
    if refs is None:
        refs = change_set.evidence if len(change_set.changes) == 1 else []
    refs = [r for r in refs if r.startswith("document:")]
    change = change_set.changes[index]
    source = (
        change.term.source
        if change.kind == "term.add"
        else change.relation.source
        if change.kind == "relation_type.add"
        else getattr(change, "source", "")
    )
    if not refs and source.startswith("document:"):
        refs = [source]
    if not refs and change_set.origin.startswith("document:"):
        refs = [change_set.origin]
    return list(dict.fromkeys(refs))


def apply(
    ledger: EvidenceLedger, before: KnowledgeSnapshot, sets: Iterable[ChangeSet], user: str
) -> EvidenceLedger:
    current = before
    result = carry(ledger, before)
    for change_set in sets:
        document_derived = change_set.origin.startswith(("document:", "collection:"))
        for index, change in enumerate(change_set.changes):
            from core.knowledge.identifier_references import current_change

            change = current_change(current, change)
            after = apply_changes(current, [change])
            old_values, values = meanings(current), meanings(after)
            result = carry(result, after)
            target = target_of(change)
            if target and target in values and defines(change):
                # A full editor form repeats unchanged fields. Only an actual
                # definition change establishes authorship; retain is explicit.
                matches = declares(change, after) and (
                    document_derived or old_values.get(target) != values[target]
                )
                if matches:
                    refs = references(change_set, index) if document_derived else []
                    prior = (
                        result.definitions.get(target)
                        if old_values.get(target) == values[target]
                        else None
                    )
                    personal = not document_derived or bool(prior and prior.ownership == "person")
                    result.definitions[target] = Support(
                        meaning=values[target],
                        ownership=(
                            "person"
                            if personal
                            else "document"
                            if change_set.evidence_complete
                            else "unknown"
                        ),
                        references=list(
                            dict.fromkeys([*(prior.references if prior else []), *refs])
                        ),
                        decided_by=(
                            prior.decided_by if personal and document_derived and prior else user
                        ),
                        decision=(
                            prior.decision
                            if personal and document_derived and prior
                            else change_set.id
                        ),
                        reason=prior.reason if personal and document_derived and prior else "",
                    )
            current = after
    return result
