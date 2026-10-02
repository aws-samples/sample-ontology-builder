"""What changed between two knowledge versions, record by record: for an operator
deciding on a candidate, and for the record of what a promotion changed.

Joins with what was measured of them (cardinality, safety, coverage) and, when the
analyses' relationships are given, the status each analysis gave the pair and why;
metrics and terms field by field; each table's fields but its columns (the partition
lag, the latest partition, a field a newer release added); each column's exclusion
rule and its scope.
"""

import json
from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel

from knoria_core.knowledge.labels import a_name
from knoria_core.knowledge.model import KnowledgeSnapshot

Kind = Literal["join", "metric", "term", "table", "exclusion"]

# A column's fields that say which of its rows are left out, and of whom.
EXCLUSION_FIELDS = (
    "excludes_rows_when",
    "excluded_rows",
    "exclusion_scope",
    "proposed_exclusion",
    "proposed_exclusion_by",
    "declined_exclusions",
)


class Difference(BaseModel):
    kind: Kind
    id: str
    how: Literal["added", "removed", "changed"]
    # field -> (before, after), for a changed record; every field, for one added or removed.
    fields: dict[str, tuple[Any, Any]] = {}
    # The analyses' word on a join: "status cardinality: why", before -> after.
    measured: tuple[str, str] = ("", "")


class VersionDiff(BaseModel):
    before: int
    after: int
    counts: dict[str, tuple[int, int]]
    differences: list[Difference]


def relationship_id(relationship: dict[str, Any]) -> str:
    """A relationship's id as the join it becomes (knowledge/assemble.py)."""
    pairs = "+".join(p["child"] for p in relationship.get("pairs", []))
    return f"{relationship['child_table']}->{relationship['parent_table']}:{pairs}"


def _said(relationship: dict[str, Any] | None) -> str:
    if relationship is None:
        return ""
    why = relationship.get("why") or relationship.get("error") or ""
    said = f"{relationship.get('status', '?')} {relationship.get('cardinality', '?')}"
    return f"{said}: {why}" if why else said


def _records(items: Iterable[BaseModel], key: str, drop: tuple[str, ...] = ()) -> dict:
    return {
        getattr(item, key): {k: v for k, v in item.model_dump(mode="json").items() if k not in drop}
        for item in items
    }


def _compare(
    kind: Kind, before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]
) -> list[Difference]:
    found = []
    for key in sorted(before.keys() | after.keys()):
        a, b = before.get(key), after.get(key)
        if a is None or b is None:
            record = b if a is None else a
            assert record is not None
            fields = {k: (None, v) if a is None else (v, None) for k, v in record.items()}
            found.append(
                Difference(
                    kind=kind, id=key, how="added" if a is None else "removed", fields=fields
                )
            )
            continue
        changed = {
            k: (a.get(k), b.get(k)) for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)
        }
        if changed:
            found.append(Difference(kind=kind, id=key, how="changed", fields=changed))
    return found


def _exclusions(snapshot: KnowledgeSnapshot) -> dict[str, dict[str, Any]]:
    found = {}
    for table in snapshot.tables:
        for column in table.columns:
            rule = {
                k: v
                for k, v in column.model_dump(mode="json").items()
                if k in EXCLUSION_FIELDS and v not in (None, [], "")
            }
            if rule:
                found[f"{table.id}.{column.name}"] = rule
    return found


def diff_versions(
    before: KnowledgeSnapshot,
    after: KnowledgeSnapshot,
    relationships_before: list[dict[str, Any]] | None = None,
    relationships_after: list[dict[str, Any]] | None = None,
) -> VersionDiff:
    """`relationships_*`: what the analyses behind each version said of each pair (the
    link stage's relationships.json), to say why a join came or went."""
    joins = _compare("join", _records(before.joins, "id"), _records(after.joins, "id"))
    said_before = {relationship_id(r): r for r in relationships_before or []}
    said_after = {relationship_id(r): r for r in relationships_after or []}
    for join in joins:
        join.measured = (_said(said_before.get(join.id)), _said(said_after.get(join.id)))
    differences = [
        *joins,
        *_compare("metric", _records(before.metrics, "id"), _records(after.metrics, "id")),
        *_compare("term", _records(before.terms, "term"), _records(after.terms, "term")),
        *_compare(
            "table",
            _records(before.tables, "id", ("columns",)),
            _records(after.tables, "id", ("columns",)),
        ),
        *_compare("exclusion", _exclusions(before), _exclusions(after)),
    ]
    counts = {
        name: (len(getattr(before, name)), len(getattr(after, name)))
        for name in ("tables", "joins", "metrics", "terms", "concepts", "edits")
    }
    counts["unnamed"] = (unnamed(before), unnamed(after))
    return VersionDiff(
        before=before.version, after=after.version, counts=counts, differences=differences
    )


def unnamed(snapshot: KnowledgeSnapshot) -> int:
    """Tables and columns whose label is no name (empty, or a sentence: labels.a_name)
    or their description again: what every prompt reads them by, left to the interpreting
    model's omission."""
    found = 0
    for table in snapshot.tables:
        found += not a_name(table.label) or table.label == table.description
        found += sum(not a_name(c.label) or c.label == c.description for c in table.columns)
    return found


def _value(value: Any, width: int = 70) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= width else text[: width - 1] + "…"


# What a join added or removed is told by: the rest is in the record.
_JOIN_SHOWN = ("cardinality", "inner_safe", "coverage", "parent_unique", "aligned_on")


def render(diff: VersionDiff) -> list[str]:
    """The diff as lines of text, a heading per kind of record."""
    lines = [f"knowledge v{diff.before} -> v{diff.after}"]
    lines.append("  " + ", ".join(f"{name} {a} -> {b}" for name, (a, b) in diff.counts.items()))
    marks = {"added": "+", "removed": "-", "changed": "~"}
    for kind in ("join", "metric", "term", "exclusion", "table"):
        found = [d for d in diff.differences if d.kind == kind]
        if not found:
            continue
        tally = {how: sum(d.how == how for d in found) for how in marks}
        lines.append(f"{kind}s: " + " ".join(f"{marks[h]}{n}" for h, n in tally.items() if n))
        for difference in found:
            lines.append(f"  {marks[difference.how]} {difference.id}")
            if difference.how == "changed":
                for name, (a, b) in difference.fields.items():
                    lines.append(f"      {name}: {_value(a, 50)} -> {_value(b, 50)}")
            elif kind == "join":
                side = 1 if difference.how == "added" else 0
                shown = ", ".join(
                    f"{k} {_value(difference.fields[k][side], 30)}"
                    for k in _JOIN_SHOWN
                    if k in difference.fields
                )
                lines.append(f"      {shown}")
            elif kind == "exclusion":
                side = 1 if difference.how == "added" else 0
                for name, values in difference.fields.items():
                    lines.append(f"      {name}: {_value(values[side])}")
            if kind == "join" and any(difference.measured):
                before, after = difference.measured
                lines.append(f"      measured: {before or '-'} -> {after or '-'}")
    if len(lines) == 2:
        lines.append("no record differs")
    return lines
