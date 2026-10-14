"""Use the same selected dependency plan when listing and sending review units."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from application.documents import proposal_review as identity
from application.knowledge.change_store import ChangeRepository, ChangeSet
from core.knowledge.edit import Change, ConceptAdd
from core.knowledge.model import KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint


def choice_shape(change: Change) -> str:
    value = identity.meaning(change)
    if value["kind"] == "term":
        value = {key: value[key] for key in ("kind", "term", "meaning")}
    return fingerprint(value)


@dataclass
class Plan:
    unit: list[tuple[Change, list[str], str]]
    sources: str
    key: str
    selection: dict[str, str]
    primary: str
    option: str


class ReviewPlans:
    def __init__(
        self,
        project: str,
        scope: str,
        groups: list[dict],
        snapshot: KnowledgeSnapshot | None,
        changes: ChangeRepository | None,
        previous: Callable[[int], KnowledgeSnapshot | None],
    ) -> None:
        self.project, self.scope, self.snapshot = project, scope, snapshot
        self.previous = previous
        self.groups = {group["id"]: group for group in groups}
        self.options = {
            (group["id"], option["id"]): option
            for group in groups
            for option in group["alternatives"]
        }
        self.locations = {
            id(option["_change"]): pair
            for pair, option in self.options.items()
            if option["_change"] is not None
        }
        self.catalog: dict[str, list[tuple[str, str]]] = {}
        for pair, option in self.options.items():
            if option.get("_offered") is not None and not option.get("ambiguous_variants"):
                self.catalog.setdefault(choice_shape(option["_offered"]), []).append(pair)
        self.pending = (
            [change for change in changes.pending(project) if change.review_scope == scope]
            if changes
            else []
        )
        self.rejections = {}
        if changes:
            after = ""
            while True:
                page, following = changes.rejections(project, 100, after, scope=scope)
                self.rejections.update((item.key, item) for item in page)
                if following is None:
                    break
                after = following
        self.records = (
            changes.get_many(project, [item.change_id for item in self.rejections.values()])
            if changes and self.rejections
            else {}
        )
        self._selections: dict[str, dict[str, str] | None] = {}
        self.by_option: dict[tuple[str, str], list[ChangeSet]] = {}
        for stored in self.pending:
            if self.record_selection(stored) and stored.changes:
                [pair] = self.catalog[choice_shape(stored.changes[-1])]
                self.by_option.setdefault(pair, []).append(stored)

    def plans(self, selections: dict[str, str], *, historical: bool = False) -> list[Plan]:
        chosen = []
        for pair in selections.items():
            option = self.options.get(pair)
            if option is None:
                raise ValueError("제안 또는 전제 정의를 찾을 수 없습니다.")
            if (
                historical
                and self.groups[pair[0]]["kind"] == "concept"
                and option["_state"] == "applied"
            ):
                continue
            if option["_change"] is None or option["_state"] == "blocked":
                raise ValueError("선택한 정의를 지금 검토할 수 없습니다.")
            for dependency in option["requires"]:
                if selections.get(dependency["group_id"]) not in {
                    alternative["id"] for alternative in dependency["alternatives"]
                }:
                    raise ValueError(f"관계에 필요한 개념을 함께 선택하세요: {dependency['name']}")
            chosen.append((option["_change"], option["evidence"], option["_source"]))
        result = []
        for unit in identity.units(chosen):
            selection = dict(self.locations[id(change)] for change, _, _ in unit)
            primary, option = self.locations[id(unit[-1][0])]
            sources = identity.unit_sources(unit)
            key = identity.review_key(
                self.project, self.scope, [c for c, _, _ in unit], sources, self.snapshot
            )
            result.append(Plan(unit, sources, key, selection, primary, option))
        return result

    def record_selection(self, change: ChangeSet) -> dict[str, str] | None:
        if change.id in self._selections:
            return self._selections[change.id]
        selection: dict[str, str] = {}
        members = []
        for member in change.changes:
            matches = self.catalog.get(choice_shape(member), [])
            if len(matches) != 1:
                self._selections[change.id] = None
                return None
            pair = matches[0]
            if pair[0] in selection and selection[pair[0]] != pair[1]:
                self._selections[change.id] = None
                return None
            selection[pair[0]] = pair[1]
            option = self.options[pair]
            members.append((member, option["evidence"], option["_source"]))
        result = selection if identity.unit_sources(members) == change.review_sources else None
        self._selections[change.id] = result
        return result

    def pending_for(self, plan: Plan) -> ChangeSet | None:
        expected = [identity.meaning(change) for change, _, _ in plan.unit]
        concepts = {c.name: c for c in self.snapshot.concepts} if self.snapshot else {}
        for stored in self.by_option.get((plan.primary, plan.option), []):
            selection = self.record_selection(stored)
            if selection is None or selection.get(plan.primary) != plan.option:
                continue
            remaining = []
            adopted = []
            for index, change in enumerate(stored.changes):
                if index < len(stored.changes) - 1 and isinstance(change, ConceptAdd):
                    current = concepts.get(change.name)
                    # The editor's exact safe no-op. A different definition is never
                    # silently removed from a previously reviewed dependency unit.
                    if current is not None and current.description == change.description:
                        adopted.append(current)
                        continue
                remaining.append(identity.meaning(change))
            if remaining == expected:
                if stored.review_key == plan.key:
                    return stored
                if not adopted:
                    continue
                before = self.previous(stored.base_version)
                if before is None:
                    if stored.base_version:
                        continue
                    before = KnowledgeSnapshot(
                        project_id=self.project,
                        version=0,
                        created_at=stored.created_at,
                        analysis_runs=[],
                        tables=[],
                        joins=[],
                        code_domains=[],
                        concepts=[],
                        metrics=[],
                    )
                # Rebase only the identical adopted prerequisites. Other changes to
                # definitions, aliases or relevant edit history still invalidate reuse.
                rebased = before.model_copy(update={"concepts": [*before.concepts, *adopted]})
                if (
                    identity.review_key(
                        self.project,
                        self.scope,
                        [c for c, _, _ in plan.unit],
                        plan.sources,
                        rebased,
                    )
                    == plan.key
                ):
                    return stored
        return None

    def state(self, plan: Plan) -> dict[str, Any]:
        if plan.key in self.rejections:
            return {
                "state": "rejected",
                "rejection": self.rejections[plan.key].model_dump(mode="json"),
            }
        pending = self.pending_for(plan)
        return {"state": "pending", "change_id": pending.id} if pending else {"state": "new"}

    def annotate(self) -> None:
        known: dict[tuple[str, str], dict[str, dict]] = {}
        for stored in [*self.pending, *self.records.values()]:
            selection = self.record_selection(stored)
            if not selection:
                continue
            try:
                plans = self.plans(selection, historical=True)
            except ValueError:
                continue
            for plan in plans:
                status = self.state(plan)
                if status["state"] == "new":
                    continue
                option = self.options[(plan.primary, plan.option)]
                required = {
                    d["group_id"]: plan.selection[d["group_id"]] for d in option["requires"]
                }
                known.setdefault((plan.primary, plan.option), {})[fingerprint(required)] = {
                    "selection": required,
                    **status,
                }
        # Concepts are classified first, including their explicit exclusions.
        ordered = sorted(
            self.options.items(), key=lambda item: self.groups[item[0][0]]["kind"] == "relation"
        )
        for pair, option in ordered:
            option["combinations"] = list(known.get(pair, {}).values())
            if option["_state"] != "new":
                continue
            if any(
                not d["alternatives"]
                or all(a["state"] in {"rejected", "blocked"} for a in d["alternatives"])
                for d in option["requires"]
            ):
                option["state"] = "blocked"
                continue
            if any(len(d["alternatives"]) != 1 for d in option["requires"]):
                option["state"] = "choose"
                continue
            selection = {pair[0]: pair[1]}
            selection.update(
                (d["group_id"], d["alternatives"][0]["id"]) for d in option["requires"]
            )
            plan = next(p for p in self.plans(selection) if p.primary == pair[0])
            option["review_key"] = plan.key
            option.update(self.state(plan))
