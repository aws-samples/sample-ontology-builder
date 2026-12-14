"""Bind a physical column's structured dictionary to its profiled JSON paths."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from core.analysis.field_dictionary import field_descriptions
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot
from core.source_context.display_names import with_document_names
from core.source_context.model import Revision
from core.source_context.project import description, located_context

type SourceWords = tuple[str, str]


def with_field_descriptions(
    snapshot: KnowledgeSnapshot,
    revisions: Sequence[Revision],
    edits: Sequence[dict[str, Any]],
    *,
    ordinary: Mapping[tuple[str, str], set[SourceWords]] | None = None,
) -> KnowledgeSnapshot:
    """Read the effective dictionary on visible physical columns at the question's version.

    A published correction of the parent's description supersedes its previous
    dictionary, including when the correction leaves no structured definitions. A
    model-generated description has no source authority. A source binding contributes
    its own words and citation only when it matches the currently published description.
    """
    snapshot = with_document_names(snapshot, edits, ordinary)
    parents = {
        (table.id, column.name): (table.source_id, column)
        for table in snapshot.tables
        for column in table.columns
        if column.json_fields
    }
    if not parents:
        return snapshot
    documents: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    reviewed: set[tuple[str, str]] = set()
    for revision in revisions:
        if (
            revision.project_id != snapshot.project_id
            or revision.context.source_id != revision.source_id
            or snapshot.source_context.get(revision.source_id) != revision.id
        ):
            continue
        context = located_context(snapshot, revision.context)
        owned = {
            dataset.id: set(dataset.tables)
            for dataset in context.datasets
            if dataset.source_id == revision.source_id
        }
        for binding in context.bindings:
            if binding.claim.kind != "field":
                continue
            for target in binding.targets:
                place = target.table, target.column or ""
                parent = parents.get(place)
                if (
                    parent
                    and parent[0] == revision.source_id
                    and target.table in owned.get(target.dataset, ())
                ):
                    reviewed.add(place)
                    if not (
                        binding.accepted
                        and binding.status == "exact"
                        and (words := description(binding.claim))
                    ):
                        continue
                    cite = binding.claim.citation
                    origin = (
                        f"source-context:{revision.id}/{binding.id}, "
                        f"segment {cite.segment} [{cite.start},{cite.end})"
                    )
                    documents[place].add((words, origin))
    edited = {
        (snapshot.table_aliases.get(edit["table"], edit["table"]), edit.get("column")): edited_words
        for edit in edits
        if edit.get("kind") == "column.update"
        and isinstance(edit.get("table"), str)
        and isinstance(edited_words := edit.get("description"), str)
    }
    changed: dict[tuple[str, str], ColumnKnowledge] = {}
    for place, (_, column) in parents.items():
        words, origin = column.source_description, "catalog"
        if place in edited and edited[place] == column.description:
            words, origin = column.description, "published column edit"
        elif claims := documents.get(place):
            words = ""
            if len({word for word, _ in claims}) == 1:
                declared, origin = min(claims)
                if declared == column.description:
                    words = declared
        elif (
            ordinary
            and place not in reviewed
            and place not in edited
            and words.strip().casefold() in {"", column.name.casefold()}
            and (sources := ordinary.get(place))
            and len({text for text, _ in sources}) == 1
        ):
            words, origin = min(sources)
        meanings = field_descriptions(words, column.json_fields)
        if meanings or column._field_descriptions:
            copy = column.model_copy()
            copy._field_descriptions = {
                name: (meaning, origin) for name, meaning in meanings.items()
            }
            changed[place] = copy
    if not changed:
        return snapshot
    return snapshot.model_copy(
        update={
            "tables": [
                table.model_copy(
                    update={"columns": [changed.get((table.id, c.name), c) for c in table.columns]}
                )
                for table in snapshot.tables
            ],
        }
    )
