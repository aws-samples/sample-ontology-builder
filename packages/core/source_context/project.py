"""Project approved descriptions into ordinary, versioned knowledge fields."""

from collections import defaultdict
from collections.abc import Collection, Mapping
from typing import TYPE_CHECKING

from core.knowledge.model import (
    KnowledgeSnapshot,
    TableKnowledge,
    TermKnowledge,
    TermRef,
    ValueLabel,
)
from core.source_context.bind import normalized
from core.source_context.code_table import merged, split
from core.source_context.match import names_scope
from core.source_context.model import BoundContext, Claim, Revision, TermChoice
from core.source_context.model import Collection as ContextCollection
from core.source_context.terms import LISTED, OTHER_DEFINITION, groups_collections, name_parts
from core.sources.catalog import Catalog, SourceValueLabel
from core.sources.comment_codes import comment_labels, with_comment_labels

if TYPE_CHECKING:
    from core.analysis.profile import TableProfile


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
    """The declaration's words, without its code table's entries (value_labels)."""
    return "\n".join(
        text
        for text in [
            f"Declared key (not a measured join): {claim.key_note}" if claim.key_note else "",
            split(claim.description)[0],
        ]
        if text
    )


def value_labels(claims: list[Claim]) -> dict[str, ValueLabel]:
    """The code tables' entries of a column's declarations, by value (code_table). A code
    the declarations give two meanings has none: binding marks them a conflict, and a
    person's choice of one leaves only its own."""
    entries, contradicted = merged([split(claim.description)[1] for claim in claims])
    return {
        e.code: ValueLabel(meaning=e.meaning, display=e.display, category=e.category)
        for e in entries
        if e.code not in contradicted
    }


def comment_value_labels(
    comment: str, observed: Collection[str] | None = None, complete: bool = False
) -> dict[str, ValueLabel]:
    """The code list a catalog comment carries, as knowledge labels (comment_codes), kept
    to the codes the column holds where its values are known (`observed`)."""
    return {
        code: ValueLabel(**label.model_dump())
        for code, label in comment_labels(comment, observed, complete).items()
    }


def _declared(context: BoundContext) -> dict[tuple[str, str], list[Claim]]:
    """The approved declarations of each column, in binding order."""
    found: dict[tuple[str, str], list[Claim]] = defaultdict(list)
    for binding in context.bindings:
        if binding.accepted and binding.status == "exact":
            for target in binding.targets:
                if target.column:
                    found[target.table, target.column].append(binding.claim)
    return found


def declared_keys(context: BoundContext) -> list[tuple[str, str, str]]:
    """(table, column, field name) of each accepted field the material declares a key
    (its key note): the link stage proposes joins between them (analysis/link_declared.py)."""
    return sorted(
        {
            (target.table, target.column, b.claim.physical_name or (b.claim.path or [""])[-1])
            for b in context.bindings
            if b.accepted and b.status == "exact" and b.claim.kind == "field" and b.claim.key_note
            for target in b.targets
            if target.column
        }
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


# Columns whose values are categories a term may name (linking._CATEGORY_ROLES).
_VALUE_ROLES = {"code", "dimension", "attribute"}
# A word held by more columns than this names none of them in particular.
_VALUE_COLUMNS = 3


class _ValueIndex:
    """Source-qualified value postings for one exact set of visible tables."""

    def __init__(self, tables: list[TableKnowledge]) -> None:
        self._tables = tables
        self._sources: dict[
            str, tuple[list[tuple[str, str]], dict[str, list[tuple[int, int, str]]]]
        ] = {}

    def refs(self, choice: TermChoice, source_id: str) -> list[TermRef]:
        if choice.requirement != "definition" or OTHER_DEFINITION in choice.meaning:
            return []
        words = {
            key
            for word in [choice.term, *choice.synonyms]
            if len(key := normalized(word)) >= 3 and not key.isdigit()
        }
        if not words:
            return []
        indexed = self._sources.get(source_id)
        if indexed is None:
            columns: list[tuple[str, str]] = []
            postings: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
            for table in self._tables:
                if table.source_id != source_id:
                    continue
                for column in table.columns:
                    if column.role not in _VALUE_ROLES:
                        continue
                    at = len(columns)
                    columns.append((table.id, column.name))
                    for order, value in enumerate(
                        dict.fromkeys([*column.values, *column.value_labels])
                    ):
                        postings[normalized(value)].append((at, order, value))
            indexed = (columns, postings)
            self._sources[source_id] = indexed
        columns, postings = indexed
        matched: dict[int, dict[int, str]] = defaultdict(dict)
        for word in words:
            for at, order, value in postings.get(word, []):
                matched[at][order] = value
                if len(matched) > _VALUE_COLUMNS:
                    return []
        # Posting lookup order follows the query words; public refs must keep the
        # original table/column order and each column's profiled/code-label order.
        return [
            TermRef(
                table=columns[at][0],
                column=columns[at][1],
                values=[value for _, value in sorted(values.items())],
            )
            for at, values in sorted(matched.items())
        ]


class _ContextRefs:
    """Reuse catalog normalization only inside one projection or runtime-view call."""

    def __init__(self, tables: list[TableKnowledge]) -> None:
        self._known = {table.id for table in tables}
        self._values = _ValueIndex(tables)

    def for_choice(
        self, context: BoundContext, choice: TermChoice, source_id: str
    ) -> list[TermRef]:
        return [
            *(ref for ref in term_refs(context, choice) if ref.table in self._known),
            *self._values.refs(choice, source_id),
        ]


def value_refs(tables: list[TableKnowledge], choice: TermChoice, source_id: str) -> list[TermRef]:
    """The columns of the source's tables holding the term's word (or a synonym) as a
    value, as profiled or as a code table lists it: what the term is on each. A word of
    one or two letters, a number, or one too many columns hold is no such value; nor is
    a term still waiting for one definition."""
    return _ValueIndex(tables).refs(choice, source_id)


def context_refs(
    context: BoundContext, choice: TermChoice, tables: list[TableKnowledge], source_id: str
) -> list[TermRef]:
    """What a source-context term refers to: its declared columns or collections' tables,
    and the columns holding it as a value."""
    return _ContextRefs(tables).for_choice(context, choice, source_id)


def enrich_catalog(catalog: Catalog, revision: Revision) -> Catalog:
    """A copy for interpreting, never a rewrite of the captured physical catalog."""
    context = revision.context
    declared = _declared(context)
    by_column = {
        key: [text for claim in claims if (text := description(claim))]
        for key, claims in declared.items()
    }
    labels = {key: value_labels(claims) for key, claims in declared.items()}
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
                                    ),
                                    # A code table's entry over the comment's, code
                                    # by code (comment_codes).
                                    "value_labels": {
                                        **column.value_labels,
                                        **{
                                            code: SourceValueLabel(**label.model_dump())
                                            for code, label in labels.get(
                                                (table.qualified_name, column.name), {}
                                            ).items()
                                        },
                                    },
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


def interpreted_catalog(
    catalog: Catalog,
    revision: Revision | None,
    profiles: Mapping[str, TableProfile] | None = None,
) -> Catalog:
    """The copy an analysis interprets: each column's comment code list as its labels
    (kept to the codes it holds, by `profiles`), and an approved source context's words
    and code tables over them."""
    labelled = with_comment_labels(catalog, profiles)
    return enrich_catalog(labelled, revision) if revision else labelled


def apply_context(snapshot: KnowledgeSnapshot, revision: Revision) -> KnowledgeSnapshot:
    """Applied before people's recorded edits are replayed, so their corrections win."""
    context = located_context(snapshot, revision.context)
    columns = _declared(context)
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
                            # The last declaration with words of its own, as before code
                            # tables were read: their entries are value_labels.
                            "description": next(
                                (
                                    text
                                    for claim in reversed(columns[table.id, column.name])
                                    if (text := description(claim))
                                ),
                                column.description,
                            ),
                            "synonyms": list(
                                dict.fromkeys(
                                    [
                                        *column.synonyms,
                                        *(
                                            word
                                            for claim in columns[table.id, column.name]
                                            for word in claim.synonyms
                                        ),
                                    ]
                                )
                            ),
                            # The catalog comment's list beneath, a code table's
                            # entry winning code by code (comment_codes).
                            "value_labels": {
                                **comment_value_labels(
                                    column.source_description,
                                    column.values or None,
                                    bool(column.values),
                                ),
                                **value_labels(columns[table.id, column.name]),
                            },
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
    labelled: dict[tuple[str, str], dict[str, ValueLabel]] = defaultdict(dict)
    references = _ContextRefs(tables)
    by_id = {c.id: c for c in context.collections}
    for choice in context.terms:
        if choice.term in terms:
            continue
        refs = references.for_choice(context, choice, revision.source_id)
        for ref in refs:
            for value in ref.values:
                # The term's meaning, the label of the value it is, where no code table
                # gave one.
                labelled[ref.table or "", ref.column or ""].setdefault(
                    value, ValueLabel(meaning=choice.meaning[:500])
                )
        about = [by_id[c] for c in choice.collections if c in by_id]
        terms[choice.term] = TermKnowledge(
            term=choice.term,
            meaning=choice.meaning,
            refers=refs,
            synonyms=choice.synonyms,
            describes_tables=bool(about)
            and not groups_collections([*name_parts(choice.term), *choice.synonyms], about),
            source=context_source(revision),
            added_by=revision.created_by,
            added_at=revision.created_at,
        )
    if labelled:
        tables = [
            table.model_copy(
                update={
                    "columns": [
                        column.model_copy(
                            update={
                                "value_labels": {
                                    **labelled[table.id, column.name],
                                    **column.value_labels,
                                }
                            }
                        )
                        if (table.id, column.name) in labelled
                        else column
                        for column in table.columns
                    ]
                }
            )
            for table in tables
        ]
    return snapshot.model_copy(
        update={
            "tables": tables,
            "terms": list(terms.values()),
            "source_context": {**snapshot.source_context, revision.source_id: revision.id},
        }
    )


def bound_twins(
    collections: list[ContextCollection], bound: Collection[str]
) -> dict[str, list[str]]:
    """The bound collections an unbound one is the same as: one material names a
    collection by its group alone (`devices` of group `Billing`), another the same name
    by the service within it (`devices` of service `billing-api`, bound to a table). The
    unbound one's every scope (its group, each service it lists) names the other's
    service or group as whole words (match.names_scope); the twins found are of one
    group and service, or none is taken: a name two services use is not guessed to be
    either's. One that gives no scope is no one's twin."""
    by_name: dict[str, list[ContextCollection]] = defaultdict(list)
    for c in collections:
        if c.id in bound:
            by_name[normalized(c.name)].append(c)
    found: dict[str, list[str]] = {}
    for own in collections:
        if own.id in bound:
            continue
        scopes = [p.strip() for v in (own.group, own.service) for p in LISTED.split(v) if p.strip()]
        if not scopes:
            continue
        alike = [
            c
            for c in by_name.get(normalized(own.name), [])
            if all(names_scope(scope, c) for scope in scopes)
        ]
        if len({(normalized(c.group), normalized(c.service)) for c in alike}) == 1:
            found[own.id] = [c.id for c in alike]
    return found


def _record_roots(
    snapshot: KnowledgeSnapshot, revision: Revision, context: BoundContext
) -> dict[str, str]:
    """Visible array tables' exact roots in this snapshot's approved dataset revision.

    A shared collection name or a measured join does not establish ownership. Only
    the persisted dataset membership does; conflicting memberships establish none.
    """
    if (
        revision.project_id != snapshot.project_id
        or revision.context.source_id != revision.source_id
        or snapshot.source_context.get(revision.source_id) != revision.id
    ):
        return {}
    owned = {table.id for table in snapshot.tables if table.source_id == revision.source_id}
    collections = {collection.id for collection in context.collections}
    candidates: dict[str, set[str]] = defaultdict(set)
    for dataset in context.datasets:
        if (
            dataset.source_id != revision.source_id
            or dataset.collection_id not in collections
            or dataset.root_table not in owned
            or dataset.root_table not in dataset.tables
        ):
            continue
        for table in dataset.tables:
            if table in owned:
                candidates[table].add(dataset.root_table)
    return {
        table: next(iter(roots))
        for table, roots in candidates.items()
        if len(roots) == 1 and table not in roots
    }


def runtime_view(
    snapshot: KnowledgeSnapshot, revisions: list[Revision], *, whole: bool
) -> dict[str, object]:
    """Only facts about visible bindings; full inventory/citations are editor-only."""
    visible = {table.id: table for table in snapshot.tables}
    known_terms = {term.term: term for term in snapshot.terms}
    references = _ContextRefs(snapshot.tables)
    tables = {}
    terms = []
    collections = []
    for revision in revisions:
        context = located_context(snapshot, revision.context)
        by_id = {c.id: c for c in context.collections}
        bindings = {b.id: b for b in context.bindings if b.accepted and b.status == "exact"}
        named = identities(context)
        roots = _record_roots(snapshot, revision, context)
        for table_id, identity in named.items():
            if table_id in visible:
                tables[table_id] = {
                    **identity,
                    **({"root_table": roots[table_id]} if table_id in roots else {}),
                }
        by_collection: dict[str, list[str]] = defaultdict(list)
        for dataset in context.datasets:
            if dataset.collection_id and dataset.root_table in visible:
                by_collection[dataset.collection_id].append(dataset.root_table)
        # A term naming a group's collections reads the bound ones of its services.
        twins = bound_twins(context.collections, set(by_collection))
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
                for r in references.for_choice(context, choice, revision.source_id)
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
            members = list(dict.fromkeys(m for c in choice.collections for m in twins.get(c, [c])))
            available = [name for c in members for name in by_collection.get(c, [])]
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
                        for c in members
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
