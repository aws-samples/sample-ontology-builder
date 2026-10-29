"""Navigation groups only: a shared metric does not establish an equivalent decision."""

from typing import Any


def related_groups(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parents: dict[str, str] = {}

    def root(member: str) -> str:
        parents.setdefault(member, member)
        while parents[member] != member:
            parents[member] = parents[parents[member]]
            member = parents[member]
        return member

    for item in items:
        if item["id"].startswith("definition_pair:") and item["members"]:
            first, *rest = item["members"]
            for member in rest:
                left, right = root(first), root(member)
                parents[max(left, right)] = min(left, right)

    groups: dict[str, dict[str, Any]] = {}
    for item in items:
        pair = item["id"].startswith("definition_pair:") and bool(item["members"])
        calculation = len(item["members"]) == 1 and (
            item["id"].startswith("metric:")
            or (item.get("kind") == "registry" and not item.get("definitions"))
        )
        key = (
            "related:" + root(item["members"][0])
            if pair
            else "table:" + item["members"][0]
            if calculation
            else item["id"]
        )
        kind = "comparisons" if pair else "calculations" if calculation else "single"
        group = groups.setdefault(key, {"id": key, "kind": kind, "members": [], "items": []})
        group["items"].append(item)
        if pair or calculation:
            group["members"].extend(item["members"])
    for group in groups.values():
        group["members"] = sorted(set(group["members"]))
    return list(groups.values())
