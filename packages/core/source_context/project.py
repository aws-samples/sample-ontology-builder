"""Project approved descriptions into ordinary, versioned knowledge fields."""

from collections import defaultdict

from core.knowledge.model import KnowledgeSnapshot, TermKnowledge, TermRef
from core.source_context.model import BoundContext, Claim, Revision, TermChoice
from core.sources.catalog import Catalog


def context_source(revision: Revision) -> str:
    return f"source-context:{revision.source_id}:{revision.id}"


def located_context(snapshot: KnowledgeSnapshot, context: BoundContext) -> BoundContext:
    """Read immutable old revisions through the reviewed, source-qualified ID mapping."""
    if snapshot.identifier_format == "legacy":
        return context
    owned = {table.id for table in snapshot.tables if table.source_id == context.source_id}
    physical: dict[str, list[str]] = defaultdict(list)
    for table in snapshot.tables:
        if table.id in owned:
            physical[f"{table.database}.{table.name}"].append(table.id)
    datasets = {
        dataset.id for dataset in context.datasets if dataset.source_id == context.source_id
    }

    def located(table: str) -> str:
        target = snapshot.table_aliases.get(table, table)
        if target in owned:
            return target
        candidates = physical.get(table, [])
        return candidates[0] if len(candidates) == 1 else table

    return context.model_copy(
        update={
            "datasets": [
                dataset.model_copy(
                    update={
                        "root_table": located(dataset.root_table),
                        "tables": [located(table) for table in dataset.tables],
                    }
                )
                if dataset.id in datasets
                else dataset
                for dataset in context.datasets
            ],
            "bindings": [
                binding.model_copy(
                    update={
                        "targets": [
                            target.model_copy(update={"table": located(target.table)})
                            if target.dataset in datasets
                            else target
                            for target in binding.targets
                        ],
                    }
                )
                for binding in context.bindings
            ],
        }
    )


def identities(context: BoundContext) -> dict[str, dict[str, str]]:
    collections = {c.id: c for c in context.collections}
    result = {}
    for dataset in context.datasets:
        collection = collections.get(dataset.collection_id or "")
        if collection is None:
            continue
        for table in dataset.tables:
            result[table] = {
                "service": dataset.origin.service or collection.service or collection.group,
                "group": collection.group,
                "region": dataset.origin.region,
                "collection": collection.name,
                "role": "records" if table == dataset.root_table else "array",
            }
    return result


def identity_text(identity: dict[str, str]) -> str:
    return " · ".join(
        f"{key}: {value}" for key, value in identity.items() if value and key != "role"
    )


def description(claim: Claim) -> str:
    return "\n".join(
        text
        for text in [
            f"Declared key (not a measured join): {claim.key_note}" if claim.key_note else "",
            claim.description,
        ]
        if text
    )


def term_refs(context: BoundContext, choice: TermChoice) -> list[TermRef]:
    evidence = set(choice.evidence_bindings)
    fields = [
        TermRef(table=target.table, column=target.column)
        for binding in context.bindings
        if binding.id in evidence and binding.accepted and binding.status == "exact"
        for target in binding.targets
        if target.column
    ]
    return fields or [
        TermRef(table=dataset.root_table)
        for dataset in context.datasets
        if dataset.collection_id in choice.collections
    ]


def enrich_catalog(catalog: Catalog, revision: Revision) -> Catalog:
    """A copy for interpreting, never a rewrite of the captured physical catalog."""
    context = revision.context
    by_column: dict[tuple[str, str], list[str]] = defaultdict(list)
    for binding in context.bindings:
        if not binding.accepted or binding.status != "exact" or not description(binding.claim):
            continue
        for target in binding.targets:
            if target.column:
                by_column[target.table, target.column].append(description(binding.claim))
    named = identities(context)
    return catalog.model_copy(
        update={
            "tables": [
                table.model_copy(
                    update={
                        "description": "\n".join(
                            text
                            for text in [
                                identity_text(named.get(table.qualified_name, {})),
                                table.description,
                            ]
                            if text
                        ),
                        "columns": [
                            column.model_copy(
                                update={
                                    "description": "\n".join(
                                        dict.fromkeys(
                                            text
                                            for text in [
                                                column.description,
                                                *by_column.get(
                                                    (table.qualified_name, column.name), []
                                                ),
                                            ]
                                            if text
                                        )
                                    )
                                }
                            )
                            for column in table.columns
                        ],
                    }
                )
                for table in catalog.tables
            ],
        }
    )


def apply_context(snapshot: KnowledgeSnapshot, revision: Revision) -> KnowledgeSnapshot:
    """Applied before people's recorded edits are replayed, so their corrections win."""
    context = located_context(snapshot, revision.context)
    columns = {
        (target.table, target.column): binding.claim
        for binding in context.bindings
        if binding.accepted and binding.status == "exact"
        for target in binding.targets
        if target.column
    }
    named = identities(context)
    tables = [
        table.model_copy(
            update={
                "description": "\n".join(
                    text
                    for text in [identity_text(named.get(table.id, {})), table.description]
                    if text
                ),
                "columns": [
                    column.model_copy(
                        update={
                            "description": description(columns[table.id, column.name])
                            or column.description,
                            "synonyms": list(
                                dict.fromkeys(
                                    [*column.synonyms, *columns[table.id, column.name].synonyms]
                                )
                            ),
                        }
                    )
                    if (table.id, column.name) in columns
                    else column
                    for column in table.columns
                ],
            }
        )
        for table in snapshot.tables
    ]
    known_tables = {t.id for t in tables}
    # A replaced revision's own definitions can be removed. A person's later edit has
    # another source and is preserved (and replayed after this projection).
    prefix = f"source-context:{revision.source_id}:"
    edited = set()
    for edit in snapshot.edits:
        if edit.get("kind") == "term.update":
            edited.add(edit.get("term"))
        elif edit.get("kind") == "term.add" and isinstance(edit.get("term"), dict):
            edited.add(edit["term"].get("term"))
    terms = {
        t.term: t for t in snapshot.terms if not t.source.startswith(prefix) or t.term in edited
    }
    for choice in context.terms:
        if choice.term in terms:
            continue
        refs = [ref for ref in term_refs(context, choice) if ref.table in known_tables]
        terms[choice.term] = TermKnowledge(
            term=choice.term,
            meaning=choice.meaning,
            refers=refs,
            synonyms=choice.synonyms,
            source=context_source(revision),
            added_by=revision.created_by,
            added_at=revision.created_at,
        )
    return snapshot.model_copy(
        update={
            "tables": tables,
            "terms": list(terms.values()),
            "source_context": {**snapshot.source_context, revision.source_id: revision.id},
        }
    )


def runtime_view(
    snapshot: KnowledgeSnapshot, revisions: list[Revision], *, whole: bool
) -> dict[str, object]:
    """Only facts about visible bindings; full inventory/citations are editor-only."""
    visible = {table.id: table for table in snapshot.tables}
    known_terms = {term.term: term for term in snapshot.terms}
    tables = {}
    terms = []
    collections = []
    for revision in revisions:
        context = located_context(snapshot, revision.context)
        by_id = {c.id: c for c in context.collections}
        bindings = {b.id: b for b in context.bindings if b.accepted and b.status == "exact"}
        named = identities(context)
        for table_id, identity in named.items():
            if table_id in visible:
                tables[table_id] = identity
        by_collection: dict[str, list[str]] = defaultdict(list)
        for dataset in context.datasets:
            if dataset.collection_id and dataset.root_table in visible:
                by_collection[dataset.collection_id].append(dataset.root_table)
        for collection in context.collections:
            found = by_collection.get(collection.id, [])
            if found or whole:
                collections.append(
                    {
                        "id": collection.id,
                        "name": collection.name,
                        "service": collection.service or collection.group,
                        "tables": found,
                        "available": bool(found),
                    }
                )
        for choice in context.terms:
            current = known_terms.get(choice.term)
            if current is None:
                continue
            expected = sorted(
                (r.table, r.column or "")
                for r in term_refs(context, choice)
                if r.table in visible
                and (r.column is None or r.column in {c.name for c in visible[r.table].columns})
            )
            actual = sorted((r.table, r.column or "") for r in current.refers if r.table)
            # A conversation's definition or a person's explicit change supersedes these
            # requirements. The normal term catalog still carries what they chose.
            if current.source != context_source(revision) and current.refers:
                continue
            if current.source == context_source(revision) and actual != expected:
                continue
            available = [name for c in choice.collections for name in by_collection.get(c, [])]
            if choice.collections and not available and not whole:
                continue
            terms.append(
                {
                    "term": current.term,
                    "meaning": current.meaning,
                    "synonyms": current.synonyms,
                    "tables": available,
                    "collections": [
                        {"id": c, "name": by_id[c].name, "service": by_id[c].service}
                        for c in choice.collections
                        if c in by_id and (whole or c in by_collection)
                    ],
                    "available": bool(available) if choice.collections else True,
                    "requirement": choice.requirement,
                    "proof": choice.proof,
                    "evidence": [
                        {"table": target.table, "column": target.column}
                        for binding_id in choice.evidence_bindings
                        if binding_id in bindings
                        for target in bindings[binding_id].targets
                        if target.table in visible
                        and target.column in {c.name for c in visible[target.table].columns}
                    ],
                    "source": context_source(revision),
                }
            )
    return {"tables": tables, "collections": collections, "terms": terms}
