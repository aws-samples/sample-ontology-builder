"""Exact path binding within a chosen logical collection.

The collection is the person's choice, or one chosen automatically where its name and
fields agree with the dataset well ahead of any other (source_context.match). Field
overlap alone only proposes. Every declaration then binds by exact path and compatible
type, and no declaration changes the physical column's type. A warehouse's own columns
are met by the declared path flattened and lower-cased, as a flattened document export
names them (match.flattened); two paths of a dictionary meeting one column there are
ambiguous.
"""

import re
from collections import defaultdict

from core.source_context.code_table import merged, split
from core.source_context.match import (
    Matcher,
    coded_collections,
    collection_name,
    compatible,
    flattened,
    in_scope,
    paths_of,
    relevant,
    within,
    written_path,
)
from core.source_context.model import (
    Binding,
    BoundContext,
    Claim,
    Collection,
    CollectionChoice,
    CollectionEvidence,
    ContextError,
    Dataset,
    DatasetMatch,
    Material,
    PhysicalField,
    TableOrigin,
    Target,
    TermChoice,
    stable_id,
)
from core.source_context.qualified_fields import qualified_collection_id


def normalized(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def _targets(
    claim: Claim, dataset: Dataset, origins: list[TableOrigin]
) -> tuple[list[Target], bool]:
    """The physical columns (or, structural, the arrays and objects) a declaration meets.
    A column name written in path notation that meets nothing as one literal name meets
    what its path does (match.written_path)."""
    found = _meet(claim, paths_of(claim), claim.path, dataset, origins)
    written = written_path(claim)
    if found[0] or not written:
        return found
    return _meet(claim, {tuple(written)}, written, dataset, origins)


def _meet(
    claim: Claim,
    paths: set[tuple[str, ...]],
    declared: list[str],
    dataset: Dataset,
    origins: list[TableOrigin],
) -> tuple[list[Target], bool]:
    exact = {False: paths, True: {flat for p in paths if (flat := flattened(p))}}
    # An array as a whole has a child table, not a scalar column in its parent.
    arrays = {False: {(*p, "[]") for p in paths}, True: {flattened((*p, "[]")) for p in paths}}
    values: dict[tuple[str, str], PhysicalField] = {}
    structural = []
    for origin in origins:
        if origin.table not in dataset.tables:
            continue
        if claim.kind == "table":
            if origin.table == dataset.root_table:
                structural.append(Target(dataset=dataset.id, table=origin.table))
            continue
        flat = origin.flattened
        if origin.path and (flattened(origin.path) if flat else tuple(origin.path)) in arrays[flat]:
            structural.append(Target(dataset=dataset.id, table=origin.table, path=origin.path))
        for field in origin.fields:
            if field.kind != "value":
                continue
            at = flattened(field.path) if flat else tuple(field.path)
            if at in exact[flat]:
                values[field.table, field.column] = field
            elif within(at, flat) & exact[flat]:
                structural.append(Target(dataset=dataset.id, table=origin.table, path=declared))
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


def _scoped(dataset: Dataset, choice: CollectionChoice | None) -> Dataset:
    if choice is None:
        return dataset
    return dataset.model_copy(
        update={
            "origin": dataset.origin.model_copy(
                update={
                    **({"service": choice.service} if choice.service is not None else {}),
                    **({"region": choice.region} if choice.region is not None else {}),
                }
            ),
        }
    )


def bind(
    source_id: str,
    catalog_key: str,
    materials: list[Material],
    datasets: list[Dataset],
    origins: list[TableOrigin],
    choices: list[CollectionChoice] = (),
    terms: list[TermChoice] = (),
) -> BoundContext:
    return bind_matched(source_id, catalog_key, materials, datasets, origins, choices, terms)[0]


def bind_matched(
    source_id: str,
    catalog_key: str,
    materials: list[Material],
    datasets: list[Dataset],
    origins: list[TableOrigin],
    choices: list[CollectionChoice] = (),
    terms: list[TermChoice] = (),
) -> tuple[BoundContext, list[DatasetMatch]]:
    """The bound context, and how each of its datasets' collections was chosen."""
    choices_by_id = {c.dataset: c for c in choices}
    if len(choices_by_id) != len(choices):
        raise ContextError("같은 데이터셋을 두 번 지정했습니다.")
    if set(choices_by_id) - {d.id for d in datasets}:
        raise ContextError("이 소스에 없는 데이터셋입니다.")
    all_collections = {c.id: c for m in materials for c in m.collections}
    if any(
        c.pin and c.collection is not None and c.collection not in all_collections for c in choices
    ):
        raise ContextError("자료에 없는 컬렉션을 선택했습니다.")
    tables: dict[str, list[TableOrigin]] = defaultdict(list)
    for origin in origins:
        tables[origin.table].append(origin)
    of = {d.id: [o for t in dict.fromkeys(d.tables) for o in tables[t]] for d in datasets}
    selected, matches = [], []
    if all_collections:
        matcher = Matcher(materials)
        for dataset in datasets:
            scoped = _scoped(dataset, choices_by_id.get(dataset.id))
            found, every = matcher.match(scoped, of[dataset.id], choices_by_id.get(dataset.id))
            matches.append(found)
            selected.append(
                scoped.model_copy(
                    update={
                        "collection_id": found.collection,
                        "suggested_collections": [e.collection for e in every if relevant(e)][:5],
                    }
                )
            )
    else:
        # A guide without a data dictionary can still ground its terms to the captured
        # physical tables. No schema claim is fabricated for these collections.
        for dataset in datasets:
            collection = Collection(
                id=stable_id(source_id, dataset.id),
                name=collection_name(dataset.file_name),
                service=dataset.origin.service,
                label=dataset.root_table,
            )
            all_collections[collection.id] = collection
            selected.append(
                _scoped(dataset, choices_by_id.get(dataset.id)).model_copy(
                    update={"collection_id": collection.id}
                )
            )
            matches.append(
                DatasetMatch(
                    dataset=dataset.id,
                    basis="auto",
                    collection=collection.id,
                    candidates=[CollectionEvidence(collection=collection.id, name="exact")],
                )
            )
    assigned: dict[str, list[Dataset]] = defaultdict(list)
    for dataset in selected:
        if dataset.collection_id:
            assigned[dataset.collection_id].append(dataset)
    services = _borrow_datasets(materials, all_collections, assigned)
    if any(set(t.collections) - set(all_collections) for t in terms):
        raise ContextError("용어가 자료에 없는 컬렉션을 가리킵니다.")
    bindings = []
    for material in materials:
        for claim in material.claims:
            if claim.collection not in all_collections:
                continue
            collection = all_collections[claim.collection]
            base = {"material": material.ref.document_id, "claim": claim, "collection": collection}
            if collection.id in services:
                found, why = _within_service(claim, services[collection.id], of)
            else:
                found = [(d, *_targets(claim, d, of[d.id])) for d in assigned[collection.id]]
                why = "이 컬렉션에 연결된 데이터셋이 없습니다."
            if not found:
                bindings.append(
                    Binding(
                        **base,
                        id=stable_id(material.ref.document_id, claim.id, ""),
                        status="unavailable",
                        reason=why,
                    )
                )
            for dataset, targets, structural in found:
                if collection.id == qualified_collection_id(collection.name):
                    # A person may select a workbook collection for another dataset. A
                    # literal text heading still names only the table.column it spells.
                    targets = [
                        t
                        for t in targets
                        if t.column
                        and t.table.rsplit(".", 1)[-1].casefold() == collection.name.casefold()
                        and t.column.casefold() == claim.physical_name.casefold()
                    ]
                    structural = False
                if collection.id in services and len(found) > 1 and why:
                    status, reason = "ambiguous", why
                elif structural:
                    status, reason = "structural", "배열 또는 객체 구조에 대한 설명입니다."
                elif not targets:
                    status, reason = "unavailable", "원본 경로와 일치하는 컬럼이 없습니다."
                elif len(targets) > 1:
                    status, reason = "ambiguous", "일치하는 물리 컬럼이 여러 개입니다."
                elif not compatible(claim.declared_type, targets[0].type):
                    status, reason = "conflict", "명세 타입과 실제 컬럼 타입의 확인이 필요합니다."
                else:
                    status, reason = "exact", ""
                bindings.append(
                    Binding(
                        **base,
                        id=stable_id(material.ref.document_id, claim.id, dataset.id),
                        targets=targets,
                        status=status,
                        reason=reason,
                    )
                )
    # Two paths of one dictionary that flatten to one column (`meta.createdOn` and
    # `meta_createdOn`) cannot say which of them the column holds.
    flat = {origin.table for origin in origins if origin.flattened}
    collided: dict[tuple[str, str, str], list[Binding]] = defaultdict(list)
    for binding in bindings:
        if binding.status == "exact":
            for target in binding.targets:
                if target.column and target.table in flat:
                    collided[binding.material, target.table, target.column].append(binding)
    for declarations in collided.values():
        if len({tuple(b.claim.path) for b in declarations}) > 1:
            for binding in declarations:
                binding.status = "ambiguous"
                binding.reason = "여러 명세 경로가 같은 물리 컬럼에 해당합니다."
    columns: dict[tuple[str, str], list[Binding]] = defaultdict(list)
    for binding in bindings:
        if binding.status == "exact":
            for target in binding.targets:
                if target.column:
                    columns[target.table, target.column].append(binding)
    for declarations in columns.values():
        # A code table's entries are not another description of the column: only the
        # declarations' own words compete, and codes given two meanings (code_table).
        own = [split(b.claim.description) for b in declarations]
        meanings = {
            (words.strip(), b.claim.key_note.strip())
            for b, (words, _) in zip(declarations, own, strict=True)
            if words.strip() or b.claim.key_note.strip()
        }
        _, contradicted = merged([entries for _, entries in own])
        if len(meanings) > 1 or contradicted:
            # Where only the words differ, a declaration of codes alone has no side to
            # take: its codes apply whichever words a person keeps.
            competing = [
                b
                for b, (words, _) in zip(declarations, own, strict=True)
                if contradicted or words.strip() or b.claim.key_note.strip()
            ]
            for binding in competing:
                binding.status = "conflict"
                binding.reason = "같은 컬럼을 서로 다르게 설명한 자료가 있습니다."
                binding.conflicts = [b.id for b in competing if b.id != binding.id]
    context = BoundContext(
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
    return context, matches


def _borrow_datasets(
    materials: list[Material],
    collections: dict[str, Collection],
    assigned: dict[str, list[Dataset]],
) -> dict[str, list[list[Dataset]]]:
    """A collection only a code table names (match.coded_collections) binds to the
    datasets chosen for the collections of its name within its scope (the group and
    service its rows, sheet or section give: match.in_scope), when they are of one group
    and service: codes of a name two services use are not guessed to be either's. Where
    the scope still holds several services' collections of the name, their datasets by
    service, for each field to bind within the one service that has it (_within_service)."""
    coded = coded_collections(materials)
    every = [c for c in collections.values() if c.id not in coded]
    services: dict[str, list[list[Dataset]]] = {}
    for id in coded:
        own = collections.get(id)
        if own is None or assigned.get(id):
            continue
        alike, scoped = in_scope(
            own,
            [c for c in every if assigned.get(c.id) and normalized(c.name) == normalized(own.name)],
            every,
        )
        by_service: dict[tuple[str, str], list[Dataset]] = defaultdict(list)
        for c in alike:
            by_service[normalized(c.group), normalized(c.service)].extend(assigned[c.id])
        if len(by_service) == 1:
            assigned[id] = [d for found in by_service.values() for d in found]
        elif scoped and by_service:
            services[id] = list(by_service.values())
    return services


def _within_service(
    claim: Claim, services: list[list[Dataset]], of: dict[str, list[TableOrigin]]
) -> tuple[list[tuple[Dataset, list[Target], bool]], str]:
    """A code table's field, where its scope holds several services' collections of its
    name: bound within the one service whose datasets have the field. One the datasets of
    several services have stays ambiguous; one none has, unbound. The reason with it."""
    met = []
    for datasets in services:
        found = [(d, *_targets(claim, d, of[d.id])) for d in datasets]
        if any(targets for _, targets, _ in found):
            met.append(found)
    if len(met) == 1:
        return met[0], ""
    if not met:
        return [], "같은 이름의 컬렉션 중 이 필드가 있는 서비스의 데이터셋이 없습니다."
    return (
        [item for found in met for item in found if item[1]],
        "같은 이름의 여러 서비스 컬렉션에 이 필드가 있습니다.",
    )


def open_conflicts(bindings: list[Binding]) -> set[str]:
    """Declarations that contradict others on a column, where none has been chosen."""
    at = {b.id: b for b in bindings}
    return {
        b.id
        for b in bindings
        if b.conflicts and not any(at[id].resolved for id in [b.id, *b.conflicts] if id in at)
    }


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
