"""Exact path binding within a chosen logical collection.

Filename and field overlap propose collection choices. Overlap alone never approves
a collection, and no declaration changes the physical column's type.
"""

import re
from collections import defaultdict

from core.source_context.model import (
    Binding,
    BoundContext,
    Claim,
    Collection,
    CollectionChoice,
    ContextError,
    Dataset,
    Material,
    PhysicalField,
    TableOrigin,
    Target,
    TermChoice,
    stable_id,
)


def normalized(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def collection_name(file_name: str) -> str:
    name = file_name.rsplit("/", 1)[-1]
    for suffix in (".gz", ".jsonl", ".ndjson", ".json", ".csv", ".tsv", ".txt"):
        if name.casefold().endswith(suffix):
            name = name[: -len(suffix)]
    return name


def paths_of(claim: Claim) -> set[tuple[str, ...]]:
    paths = {tuple(claim.path)}
    if (
        claim.physical_name
        and claim.path
        and claim.path[-1].startswith("k:")
        and not any(char in claim.physical_name for char in ".[]")
    ):
        paths.add((*claim.path[:-1], "k:" + claim.physical_name))
    return paths


def _type_kind(value: str) -> str:
    text = value.casefold().strip()
    if text.startswith(("array", "list", "set", "map", "object")) or text.endswith("[]"):
        return "structure"
    if any(word in text for word in ("timestamp", "datetime", "date")):
        return "time"
    if text.startswith(("decimal(", "numeric(", "int(", "number(")) or text in {
        "int",
        "integer",
        "long",
        "bigint",
        "short",
        "double",
        "float",
        "decimal",
        "number",
    }:
        return "number"
    if text in {"boolean", "bool"}:
        return "boolean"
    if not text or text in {"-", "any", "unknown"}:
        return "unknown"
    return "text"


def compatible(declared: str, actual: str) -> bool:
    expected, found = _type_kind(declared), _type_kind(actual)
    return expected == "unknown" or expected == found


def candidates(
    dataset: Dataset, materials: list[Material], origins: list[TableOrigin]
) -> list[dict[str, object]]:
    fields = {
        tuple(field.path)
        for origin in origins
        if origin.table in dataset.tables
        for field in origin.fields
        if field.kind == "value"
    }
    stem = normalized(
        dataset.origin.collection
        or collection_name(dataset.file_name)
        or dataset.root_table.rsplit(".", 1)[-1]
    )
    result = []
    for material in materials:
        for collection in material.collections:
            named = normalized(collection.name)
            paths = {
                path
                for claim in material.claims
                if claim.collection == collection.id and claim.kind == "field"
                for path in paths_of(claim)
            }
            overlap = len(fields & paths)
            exact_name = stem == named
            suffix = stem.endswith(named) and bool(named)
            if exact_name or suffix or overlap:
                result.append(
                    {
                        "collection": collection.model_dump(),
                        "exact_name": exact_name,
                        "matching_fields": overlap,
                    }
                )
    return sorted(
        result,
        key=lambda item: (
            not item["exact_name"],
            -int(item["matching_fields"]),
            str(item["collection"]),
        ),
    )


def _choose(
    dataset: Dataset, choices: dict[str, CollectionChoice], known: dict[str, Collection]
) -> Dataset:
    if dataset.id in choices:
        choice = choices[dataset.id]
        if choice.collection is not None and choice.collection not in known:
            raise ContextError("자료에 없는 컬렉션을 선택했습니다.")
        return dataset.model_copy(
            update={
                "collection_id": choice.collection,
                "origin": dataset.origin.model_copy(
                    update={
                        **({"service": choice.service} if choice.service is not None else {}),
                        **({"region": choice.region} if choice.region is not None else {}),
                    }
                ),
            }
        )
    if dataset.collection_id in known:
        return dataset
    stem = normalized(
        dataset.origin.collection
        or collection_name(dataset.file_name)
        or dataset.root_table.rsplit(".", 1)[-1]
    )
    matches = [
        c
        for c in known.values()
        if normalized(c.name) == stem
        and (
            not dataset.origin.service
            or normalized(dataset.origin.service) in {normalized(c.service), normalized(c.group)}
        )
    ]
    if len(matches) == 1:
        return dataset.model_copy(update={"collection_id": matches[0].id})
    return dataset


def _targets(
    claim: Claim, dataset: Dataset, origins: list[TableOrigin]
) -> tuple[list[Target], bool]:
    possibilities = paths_of(claim)
    values: dict[tuple[str, str], PhysicalField] = {}
    structural = []
    for origin in origins:
        if origin.table not in dataset.tables:
            continue
        if claim.kind == "table":
            if origin.table == dataset.root_table:
                structural.append(Target(dataset=dataset.id, table=origin.table))
            continue
        # An array as a whole has a child table, not a scalar column in its parent.
        if origin.path and origin.path[-1] == "[]" and tuple(origin.path[:-1]) in possibilities:
            structural.append(Target(dataset=dataset.id, table=origin.table, path=origin.path))
        for field in origin.fields:
            if field.kind != "value":
                continue
            if tuple(field.path) in possibilities:
                values[field.table, field.column] = field
            elif any(
                len(path) < len(field.path) and tuple(field.path[: len(path)]) == path
                for path in possibilities
                if path
            ):
                structural.append(Target(dataset=dataset.id, table=origin.table, path=claim.path))
    if values:
        return (
            [
                Target(
                    dataset=dataset.id,
                    table=f.table,
                    column=f.column,
                    path=f.path,
                    type=f.type,
                )
                for f in values.values()
            ],
            False,
        )
    unique = {(s.table, tuple(s.path)): s for s in structural}
    return list(unique.values()), bool(unique)


def bind(
    source_id: str,
    catalog_key: str,
    materials: list[Material],
    datasets: list[Dataset],
    origins: list[TableOrigin],
    choices: list[CollectionChoice] = (),
    terms: list[TermChoice] = (),
) -> BoundContext:
    choices_by_id = {c.dataset: c for c in choices}
    if len(choices_by_id) != len(choices):
        raise ContextError("같은 데이터셋을 두 번 지정했습니다.")
    if set(choices_by_id) - {d.id for d in datasets}:
        raise ContextError("이 소스에 없는 데이터셋입니다.")
    all_collections = {c.id: c for m in materials for c in m.collections}
    # A guide without a data dictionary can still ground its terms to the captured
    # physical tables. No schema claim is fabricated for these collections.
    if not all_collections:
        for dataset in datasets:
            collection = Collection(
                id=stable_id(source_id, dataset.id),
                name=collection_name(dataset.file_name),
                service=dataset.origin.service,
                label=dataset.root_table,
            )
            all_collections[collection.id] = collection
        datasets = [
            d.model_copy(update={"collection_id": stable_id(source_id, d.id)}) for d in datasets
        ]
    selected = [
        _choose(d, choices_by_id, all_collections).model_copy(
            update={
                "suggested_collections": [
                    c["collection"]["id"] for c in candidates(d, materials, origins)[:5]
                ],
            }
        )
        for d in datasets
    ]
    assigned: dict[str, list[Dataset]] = defaultdict(list)
    for dataset in selected:
        if dataset.collection_id:
            assigned[dataset.collection_id].append(dataset)
    if any(set(t.collections) - set(all_collections) for t in terms):
        raise ContextError("용어가 자료에 없는 컬렉션을 가리킵니다.")
    bindings = []
    for material in materials:
        for claim in material.claims:
            if claim.collection not in all_collections:
                continue
            collection = all_collections[claim.collection]
            for dataset in assigned.get(collection.id) or [None]:
                base = {
                    "id": stable_id(
                        material.ref.document_id, claim.id, dataset.id if dataset else ""
                    ),
                    "material": material.ref.document_id,
                    "claim": claim,
                    "collection": collection,
                }
                if dataset is None:
                    bindings.append(
                        Binding(
                            **base,
                            status="unavailable",
                            reason="이 컬렉션에 연결된 데이터셋이 없습니다.",
                        )
                    )
                    continue
                targets, structural = _targets(claim, dataset, origins)
                if structural:
                    status, reason = "structural", "배열 또는 객체 구조에 대한 설명입니다."
                elif not targets:
                    status, reason = "unavailable", "원본 경로와 일치하는 컬럼이 없습니다."
                elif len(targets) > 1:
                    status, reason = "ambiguous", "일치하는 물리 컬럼이 여러 개입니다."
                elif not compatible(claim.declared_type, targets[0].type):
                    status, reason = "conflict", "명세 타입과 실제 컬럼 타입의 확인이 필요합니다."
                else:
                    status, reason = "exact", ""
                bindings.append(Binding(**base, targets=targets, status=status, reason=reason))
    columns: dict[tuple[str, str], list[Binding]] = defaultdict(list)
    for binding in bindings:
        if binding.status == "exact":
            for target in binding.targets:
                if target.column:
                    columns[target.table, target.column].append(binding)
    for declarations in columns.values():
        meanings = {
            (b.claim.description.strip(), b.claim.key_note.strip())
            for b in declarations
            if b.claim.description or b.claim.key_note
        }
        if len(meanings) > 1:
            for binding in declarations:
                binding.status = "conflict"
                binding.reason = "같은 컬럼을 서로 다르게 설명한 자료가 있습니다."
                binding.conflicts = [b.id for b in declarations if b.id != binding.id]
    return BoundContext(
        source_id=source_id,
        catalog_key=catalog_key,
        materials=[m.ref for m in materials],
        datasets=selected,
        collections=list(all_collections.values()),
        bindings=bindings,
        terms=list(terms),
        warnings=[
            *[w for m in materials for w in m.warnings],
            *[
                f"{origin.table}: 원본 경로 일부를 확인할 수 없습니다."
                for origin in origins
                if not origin.complete
            ],
        ],
    )


def resolve(context: BoundContext, chosen: list[str]) -> BoundContext:
    """Choose one of contradictory declarations; a type/path mismatch cannot be waived."""
    selected = set(chosen)
    at = {b.id: b for b in context.bindings}
    if selected - set(at) or any(not at[id].conflicts for id in selected):
        raise ContextError("서로 다른 설명 중에서만 적용할 설명을 선택할 수 있습니다.")
    changed = {}
    for id in selected:
        group = {id, *at[id].conflicts}
        if len(group & selected) != 1:
            raise ContextError("같은 컬럼의 설명을 하나만 선택해 주세요.")
        for other in group:
            changed[other] = at[other].model_copy(
                update={
                    "status": "exact" if other == id else "conflict",
                    "resolved": other == id,
                    "accepted": False,
                    "reason": "검토자가 선택한 설명입니다." if other == id else at[other].reason,
                }
            )
    return context.model_copy(
        update={
            "bindings": [changed.get(b.id, b) for b in context.bindings],
        }
    )


def carry_resolved(before: BoundContext, context: BoundContext) -> BoundContext:
    """The descriptions a reviewer chose on `before`, chosen again on a re-bound `context`
    where the same claim still meets the same columns in a conflict. A choice whose
    conflict is gone (the other declaration no longer maps there) has nothing to choose."""
    old = {b.id: b for b in before.bindings}
    kept = [
        b.id
        for b in context.bindings
        if b.id in old
        and old[b.id].resolved
        and b.conflicts
        and b.targets == old[b.id].targets
        and b.claim == old[b.id].claim
    ]
    return resolve(context, kept) if kept else context


def accept(context: BoundContext, binding_ids: list[str]) -> BoundContext:
    wanted = set(binding_ids)
    at = {binding.id: binding for binding in context.bindings}
    if wanted - set(at):
        raise ContextError("없는 연결을 승인할 수 없습니다.")
    if any(at[key].status not in {"exact", "structural"} for key in wanted):
        raise ContextError("경로·타입이 맞지 않는 연결은 먼저 해결해야 합니다.")
    return context.model_copy(
        update={
            "bindings": [
                b.model_copy(update={"accepted": b.id in wanted}) for b in context.bindings
            ]
        }
    )
