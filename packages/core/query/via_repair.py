"""A model may rewrite one invalid via; the server never supplies its replacement."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.knowledge.model import KnowledgeSnapshot
from core.query.intent import MAX_DIAGNOSTIC
from core.query.join_choice import references, signature
from core.query.plan.errors import PlanRefusal
from core.query.plan.resolve_tables import candidate_paths, join_path
from core.query.spec import QuerySpec


@dataclass(frozen=True)
class ViaRepair:
    written: QuerySpec
    field: str
    start: str
    goal: str
    path: tuple[str, ...]
    meaning: str
    diagnostic: str

    def accepts(self, candidate: QuerySpec) -> bool:
        """Only this via and the prose reason may differ from the original tool input."""
        reference = dict(references(candidate)).get(self.field)
        if reference is None or tuple(reference.via) != self.path:
            return False
        expected = self.written.model_dump(mode="json")
        proposed = candidate.model_dump(mode="json")
        parent: Any = expected
        for part in self.field.split("."):
            parent = parent[int(part)] if isinstance(parent, list) else parent[part]
        parent["via"] = list(self.path)
        expected["reason"] = proposed["reason"]
        return json.dumps(expected, sort_keys=True) == json.dumps(proposed, sort_keys=True)

    def still_valid(self, snapshot: KnowledgeSnapshot) -> bool:
        """Refreshes cannot change the one relationship the correction was offered for."""
        if candidate_paths(snapshot, self.start, self.goal) != (self.path,):
            return False
        try:
            if signature(snapshot, self.path) != self.meaning:
                return False
            join_path(snapshot, self.start, self.goal, via=self.path)
        except KeyError, PlanRefusal:
            return False
        return True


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
    paths = candidate_paths(snapshot, start, goal)
    if len(paths) != 1 or not paths[0]:
        return None
    path = paths[0]
    try:
        join_path(snapshot, start, goal, via=path)
    except PlanRefusal:
        return None
    diagnostic = (
        f"[path.invalid] {field}.via is not a valid directed relationship path "
        f"from catalog table {start} to {goal}. "
        "Rewrite only this via as nonempty catalog join IDs in child-to-parent order. "
        "The catalog has one eligible structural path; use it only if it expresses "
        "the relationship the question asks for. Do not choose a role from coverage "
        "or invent a relationship. Keep every other executable field and every other "
        "via unchanged; only the prose reason may also change. Do not remove via or "
        "change the counted population, measures, filters or period to make it compile. "
        "If the question's role is unclear, return a clarification; if this relationship "
        "cannot express the question, refuse it. No other SQL engine will replace it."
    )
    if len(diagnostic) > MAX_DIAGNOSTIC:
        return None
    return ViaRepair(
        written.model_copy(deep=True),
        field,
        start,
        goal,
        path,
        signature(snapshot, path),
        diagnostic,
    )
