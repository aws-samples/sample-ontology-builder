"""A model may rewrite one invalid via; the server never supplies its replacement."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.query.intent import MAX_DIAGNOSTIC
from core.query.join_choice import references, signature
from core.query.plan.errors import PlanRefusal
from core.query.plan.resolve_tables import join_path, relationships
from core.query.spec import QuerySpec


@dataclass(frozen=True)
class ViaRepair:
    written: QuerySpec
    field: str
    start: str
    goal: str
    # The one relationship between the two tables: each chain of joins that is it, with what
    # it means (join_choice.signature). Several where they reach one row (plan/same_rows.py).
    paths: dict[tuple[str, ...], str]
    diagnostic: str

    def accepts(self, candidate: QuerySpec) -> bool:
        """Only this via and the prose reason may differ from the original tool input."""
        reference = dict(references(candidate)).get(self.field)
        if reference is None or tuple(reference.via) not in self.paths:
            return False
        expected = self.written.model_dump(mode="json")
        proposed = candidate.model_dump(mode="json")
        parent: Any = expected
        for part in self.field.split("."):
            parent = parent[int(part)] if isinstance(parent, list) else parent[part]
        parent["via"] = list(reference.via)
        expected["reason"] = proposed["reason"]
        return json.dumps(expected, sort_keys=True) == json.dumps(proposed, sort_keys=True)

    def still_valid(self, snapshot: KnowledgeSnapshot) -> bool:
        """Refreshes cannot change the one relationship the correction was offered for."""
        return _only(snapshot, self.start, self.goal) == self.paths


def _only(snapshot: KnowledgeSnapshot, start: str, goal: str) -> dict[tuple[str, ...], str]:
    """The one relationship between two tables, each chain that is it with what it means;
    {} where there is none, there are several, or one of them is not to be followed."""
    groups = relationships(snapshot, start, goal)
    if len(groups) != 1:
        return {}
    paths = [tuple(join.id for join in chain) for chain in groups[0]]
    try:
        for path in paths:
            join_path(snapshot, start, goal, via=path)
    except PlanRefusal:
        return {}
    return {path: signature(snapshot, path) for path in paths if path}


def prepare(
    snapshot: KnowledgeSnapshot, written: QuerySpec, params: Mapping[str, object]
) -> ViaRepair | None:
    """A single referenced table, exact field and sole structural path, before coverage.

    Multiple structural paths never become a repair opportunity because only one
    has matching data. Zero candidates also remain refused without another model call.
    The original input is copied only after this invalid-path case qualifies.
    """
    start, goal, field = (params.get(name) for name in ("start", "goal", "field"))
    if not all(isinstance(value, str) for value in (start, goal, field)):
        return None
    assert isinstance(start, str) and isinstance(goal, str) and isinstance(field, str)
    tables = {table.id for table in snapshot.tables}
    if start not in tables or goal not in tables:
        return None
    targeted = [(path, ref) for path, ref in references(written) if ref.table == goal]
    if len(targeted) != 1 or targeted[0][0] != field:
        return None
    reference = targeted[0][1]
    if not reference.via:
        return None
    try:
        join_path(snapshot, start, goal, via=reference.via)
    except PlanRefusal as error:
        if error.code != "path.invalid":
            return None
    else:
        return None
    paths = _only(snapshot, start, goal)
    if not paths:
        return None
    diagnostic = (
        f"[path.invalid] {field}.via is not a valid directed relationship path "
        f"from catalog table {start} to {goal}. "
        "Repair this via only if the user's original question independently and explicitly "
        "states the intended relationship role. Do not infer that role from the previous "
        "malformed spec, available paths or coverage. If the question does not specify "
        "the role, return a clarification. If directed catalog relations cannot express "
        "the stated role, including one requiring a registered edge in reverse, refuse it. "
        "Use nonempty catalog join IDs in child-to-parent order. Change only this via and, "
        "optionally, the prose reason. Every other JSON field must remain exactly unchanged: "
        "labels, names, filters, defaults, measures, population, period and every other via. "
        "Do not reword a label, remove via, or change another field to make it compile. "
        "No other SQL engine will replace it."
    )
    if len(diagnostic) > MAX_DIAGNOSTIC:
        return None
    return ViaRepair(
        written.model_copy(deep=True),
        field,
        start,
        goal,
        paths,
        diagnostic,
    )
