"""Detect incompatible writes in a batch, without treating complementary edits as conflicts."""

import json
from typing import Any

from pydantic import BaseModel

from core.knowledge.edit import Change
from core.knowledge.model import KnowledgeSnapshot


class ReviewConflict(BaseModel):
    target: str
    fields: list[str]


def canonical(value: Any, field: str = "") -> str:
    if field in {"synonyms", "filters", "refers"} and isinstance(value, list):
        value = sorted(value, key=lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False))
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _write(change: Change, snapshot: KnowledgeSnapshot) -> tuple[str, dict[str, Any]]:
    from core.knowledge.identifier_references import current_change

    change = current_change(snapshot, change)
    data = change.model_dump(mode="json", exclude_none=True, exclude_unset=True)
    kind = change.kind
    data.pop("kind", None)
    if kind == "term.add":
        term = data["term"]
        return f"term:{term['term'].casefold()}", {
            k: v for k, v in term.items() if k not in {"term", "source", "added_by", "added_at"}
        }
    if kind.startswith("term."):
        target = f"term:{data.pop('term').casefold()}"
    elif kind == "metric.add":
        return f"metric:{data['table']}.{data['name']}", data["definition"]
    elif kind.startswith(("metric.", "proposal.")):
        target = f"metric:{data.pop('metric')}"
        if kind == "proposal.accept":
            metric = next((m for m in snapshot.metrics if f"metric:{m.id}" == target), None)
            data = metric.proposed.model_dump(mode="json") if metric and metric.proposed else {}
            data["$decision"] = "accept"
        elif kind == "proposal.reject":
            data["$decision"] = "reject"
        for key in ("target_column", "time_column", "divide_by"):
            flag = {"target_column": "clear_target", "time_column": "clear_time"}.get(
                key, f"clear_{key}"
            )
            if data.pop(flag, False):
                data[key] = None
    elif kind in {"column.update", "exclusion.set", "exclusion.reject"}:
        target = f"column:{data.pop('table')}.{data.pop('column')}"
        if kind == "column.update" and data.get("value_decision"):
            decision = data.pop("value_decision")
            data[f"value_decision:{canonical(decision['value'])}"] = decision
        if kind == "exclusion.set":
            data["excludes_rows_when"] = data.pop("value", None)
        if kind == "exclusion.reject":
            data["$decision"] = "reject"
    elif kind == "table.update":
        target = f"table:{data.pop('table')}"
    elif kind.startswith("definition."):
        target = "definition:" + "|".join(sorted(data.pop("metrics")))
    elif kind in {"concept.bind", "concept.unbind"}:
        target = f"binding:{data['concept']}:{data['table']}:{canonical(sorted(data['columns']))}"
        return target, {"bound": kind == "concept.bind"}
    elif kind.startswith("concept."):
        target = f"concept:{data.pop('concept', data.pop('name', ''))}"
        data.pop("source", None)
    elif kind == "join.remove":
        target = f"join:{data.pop('join')}"
    elif kind == "relation_type.add":
        relation = data["relation"]
        return f"relation_type:{relation['name']}", {
            k: v for k, v in relation.items() if k not in {"name", "source"}
        }
    elif kind == "relation_type.remove":
        target = f"relation_type:{data.pop('name')}"
    elif kind in {"relation.realize", "relation.unrealize"}:
        # One relation between one pair of tables: realized by one set, taken away by another.
        ends = data.pop("realization", data)
        target = (
            f"relation_realization:{data['relation']}:{ends['domain_table']}:{ends['range_table']}"
        )
        return target, {"realized": kind == "relation.realize"}
    elif kind == "individual.add":
        individual = data["individual"]
        return f"individual:{individual['name'].casefold()}", {
            k: v
            for k, v in individual.items()
            if k not in {"name", "source", "added_by", "added_at"}
        }
    elif kind == "individual.remove":
        target = f"individual:{data.pop('name').casefold()}"
    elif kind == "form.set":
        # One item's words in one language: two sets writing it differently conflict.
        target = f"form:{data.pop('target')}:{data.pop('id')}:{data.pop('lang')}"
    else:
        # Other independent operations are still checked by apply_changes.
        return f"{kind}:{canonical(data)}", data
    if kind.endswith(".remove"):
        data = {"$remove": True}
    return target, data


def conflicting_writes(
    snapshot: KnowledgeSnapshot, changes: list[Change], *, groups: list[list[Change]] | None = None
) -> list[ReviewConflict]:
    """Compare independently proposed sets; edits inside one set execute in sequence."""
    seen: dict[str, dict[str, str]] = {}
    conflicts: dict[str, set[str]] = {}
    for group in groups if groups is not None else [[c] for c in changes]:
        writes: dict[str, dict[str, Any]] = {}
        for change in group:
            target, fields = _write(change, snapshot)
            own = writes.setdefault(target, {})
            if (
                "$decision" in own
                and "$decision" in fields
                and own["$decision"] != fields["$decision"]
            ):
                conflicts.setdefault(target, set()).add("$decision")
            own.update(fields)
        for target, fields in writes.items():
            previous = seen.setdefault(target, {})
            if previous and (
                ("$remove" in fields and "$remove" not in previous)
                or ("$remove" in previous and "$remove" not in fields)
            ):
                conflicts.setdefault(target, set()).add("$remove")
            for field, value in fields.items():
                written = canonical(value, field)
                if field in previous and previous[field] != written:
                    conflicts.setdefault(target, set()).add(field)
                previous[field] = written
    return [
        ReviewConflict(target=target, fields=sorted(fields)) for target, fields in conflicts.items()
    ]
