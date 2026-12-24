"""Explicit source-to-project correspondences, without changing executable bindings."""

import json
from collections.abc import Iterable
from typing import TYPE_CHECKING

from core.documents.model import DocumentAnalysis, EntityLink
from core.documents.resolve import instance_names, own_keys
from core.documents.resolve import link as resolve_link
from core.knowledge.concepts import entity_template
from core.knowledge.model import Concept, KnowledgeSnapshot
from core.knowledge.proposal_identity import fingerprint
from core.project_graph.model import (
    LINKING,
    GraphFragment,
    GraphScope,
    LinkObservation,
    NodeObservation,
    Provenance,
    RelationKind,
    graph_id,
    link,
)
from core.project_graph.structure import declaration_key
from core.source_context.model import Binding

if TYPE_CHECKING:
    from core.documents.links import DocumentLinks


def connections(
    source: GraphFragment,
    snapshot: KnowledgeSnapshot,
    analysis: DocumentAnalysis,
    *,
    bindings: Iterable[Binding] = (),
    reviewed_mappings: Iterable[dict] = (),
    judged: DocumentLinks | None = None,
) -> GraphFragment:
    """Readers supply only applied, still-valid mapping records and source-context bindings.

    No name-similarity fallback. A canonical entity IRI becomes an entity node, never
    the concept itself. Reproducing that IRI from the current catalog is required.
    """
    if source.project_id != snapshot.project_id or analysis.project_id != snapshot.project_id:
        raise ValueError("Connection inputs belong to different projects")
    project = snapshot.project_id
    tables = {t.id: t for t in snapshot.tables}
    concepts = {c.name: c for c in snapshot.concepts}
    source_nodes = {n.id: n for n in source.nodes}
    origins = {n.origin_id: n for n in source.nodes if n.kind == "entity"}
    nodes, links = {}, {}
    document = next(n for n in source.nodes if n.kind == "document")
    declarations = {}
    for node in sorted(source.nodes, key=lambda n: bool(n.properties.get("previous_kind"))):
        if node.kind in {"declared_table", "declared_column"}:
            for p in node.provenance:
                for key in json.loads(node.properties.get("declaration_keys", "[]")):
                    declarations[
                        (
                            node.kind,
                            key,
                            p.document_id,
                            p.analysis_version,
                            p.segment,
                            p.start,
                            p.end,
                            p.quote,
                        )
                    ] = node
    catalog = instance_names(snapshot)
    own = own_keys(snapshot)
    for entity in analysis.entities:
        original = origins.get(entity.id)
        concept = concepts.get(entity.concept)
        resolved = resolve_link(entity, project, catalog, document_id=document.origin_id, own=own)
        judged_row = (judged.instances.get(entity.id) if judged else None) or []
        if resolved.by == "document" and len(judged_row) == 2:
            # The row its judged kind's lookup found it to be: the kind its link says.
            concept = concepts.get(
                next(
                    (
                        x.item
                        for x in judged.links  # type: ignore[union-attr]
                        if x.entity == entity.id and x.relation == "kind_of"
                    ),
                    "",
                )
            )
            found = EntityLink(iri=judged_row[0], by="key", reason=judged_row[1])
            entity = entity.model_copy(update={"link": found})
        looked_up = bool(
            concept and resolved.by == "document" and _looked_up(entity.link, project, concept)
        )
        if looked_up:
            # Found by the publish's own lookup in the data (a key no catalog lists): the
            # identity rule that made its IRI is the concept's still, so it holds.
            resolved = entity.link
        iri = resolved.iri
        if (
            not original
            or not concept
            or not iri
            or resolved.model_read
            or resolved.by not in {"key", "code", "term"}
            or not iri.startswith(f"urn:knoria:{project}:")
        ):
            continue
        # An old resolved IRI is evidence, not perpetual authorization to use a
        # changed identity rule. Only current explicit dictionary/key evidence qualifies.
        matches = {
            found for values in catalog.get(entity.concept, {}).values() for found, _ in values
        }
        if iri not in matches and not looked_up:
            continue
        valid_bindings = [b for b in concept.bindings if b.aligned and b.table in tables]
        if not valid_bindings:
            continue
        db = tuple(
            Provenance(
                kind="database",
                knowledge_version=snapshot.version,
                tables=(b.table,),
                columns=tuple(f"{b.table}.{c}" for c in b.columns),
            )
            for b in valid_bindings
        )
        evidence = (*original.provenance, *db)
        id = graph_id(project, "entity", iri)
        scope = GraphScope(namespace=f"project:{project}", issuer=iri.rsplit("/", 1)[0])
        nodes[id] = NodeObservation(
            id=id,
            kind="entity",
            label=original.label,
            provenance=evidence,
            scope=scope,
            origin_id=iri,
            source_type="database",
            classification_basis="current-explicit-iri",
            properties={"iri": iri},
        )
        for edge in [
            link(
                project,
                original.id,
                id,
                "entity_identity",
                evidence,
                basis=f"current-{resolved.by}-iri",
                scope=scope,
            ),
            link(
                project,
                id,
                graph_id(project, "concept", concept.name),
                "instance_of",
                evidence,
                basis="current-entity-type",
                scope=scope,
            ),
        ]:
            links[edge.id] = edge
    for edge in _judged(project, snapshot, origins, judged):
        links[edge.id] = edge
    for mapping in reviewed_mappings:
        original = source_nodes.get(mapping["node"])
        concept = concepts.get(mapping["concept"])
        table = tables.get(mapping["table"])
        if (
            not original
            or mapping["document_id"] != document.origin_id
            or mapping["analysis_version"] != document.provenance[0].analysis_version
            or not concept
            or not table
            or not mapping["columns"]
            or not all(f"{table.id}.{c}" in concept.identifiers for c in mapping["columns"])
        ):
            continue
        evidence = (
            *original.provenance,
            Provenance(
                kind="database",
                knowledge_version=snapshot.version,
                tables=(table.id,),
                columns=tuple(f"{table.id}.{c}" for c in mapping["columns"]),
            ),
        )
        edge = link(
            project,
            original.id,
            graph_id(project, "concept", concept.name),
            "concept_correspondence" if original.kind == "concept" else "explains",
            evidence,
            basis="applied-source-mapping",
            scope=original.scope,
        ).model_copy(
            update={
                "decision_id": mapping["change_id"],
                "decision_revision": mapping.get("revision", 0),
            }
        )
        links[edge.id] = edge
    for binding in bindings:
        if (
            not binding.accepted
            or binding.status not in {"exact", "structural"}
            or binding.claim.citation.document_id != document.origin_id
        ):
            continue
        citation = binding.claim.citation
        expected_kind = "declared_column" if binding.claim.kind == "field" else "declared_table"
        original = declarations.get(
            (
                expected_kind,
                declaration_key(binding.claim),
                citation.document_id,
                citation.analysis_version,
                citation.segment,
                citation.start,
                citation.end,
                citation.quote,
            )
        )
        if not original:
            continue
        for target in binding.targets:
            table = tables.get(target.table)
            if not table:
                continue
            if target.column and target.column not in {c.name for c in table.columns}:
                continue
            target_id = (
                graph_id(project, "column", [table.id, target.column])
                if target.column
                else graph_id(project, "table", table.id)
            )
            evidence = (
                *original.provenance,
                Provenance(
                    kind="database",
                    knowledge_version=snapshot.version,
                    tables=(table.id,),
                    columns=(f"{table.id}.{target.column}",) if target.column else (),
                ),
            )
            for edge in [
                link(
                    project,
                    original.id,
                    target_id,
                    "explains"
                    if expected_kind == "declared_column" and not target.column
                    else "structure_correspondence",
                    evidence,
                    basis="applied-source-context",
                    scope=original.scope,
                    origin_id=binding.id,
                ),
                link(
                    project,
                    document.id,
                    graph_id(project, "table", table.id),
                    "explains",
                    evidence,
                    basis="applied-source-context",
                    scope=original.scope,
                    origin_id=binding.id,
                ),
            ]:
                previous = links.get(edge.id)
                if previous:
                    supports = (*(previous.supports or (previous.provenance,)), edge.provenance)
                    unique = {
                        fingerprint([p.model_dump(mode="json") for p in group]): group
                        for group in supports
                    }
                    edge = edge.model_copy(update={"supports": tuple(unique.values())})
                links[edge.id] = edge
    return GraphFragment(
        project_id=project,
        unit=f"links:{source.unit}",
        nodes=tuple(nodes.values()),
        links=tuple(links.values()),
        input_fingerprint=fingerprint(
            [
                LINKING,
                source.input_fingerprint,
                snapshot.version,
                [e.model_dump(mode="json") for e in links.values()],
            ]
        ),
    )


def _looked_up(found: EntityLink, project: str, concept: Concept) -> bool:
    """Whether an entity's stored link is a key the publish found in the data that the
    concept's identity rule makes now: read in the document's own words (not the model's),
    under the IRI of one of its aligned single-column identity bindings, scope included."""
    if found.by != "key" or found.model_read or not found.iri:
        return False
    prefixes = {
        entity_template(project, concept.name, [], scope=b.identity_scope)
        for b in concept.bindings
        if b.identity and b.aligned and len(b.columns) == 1
    }
    return any(found.iri.startswith(p) and "/" not in found.iri[len(p) :] for p in prefixes)


# The basis of a link a model judged, whose label says why.
JUDGED = "judged-"
# A judged link as the project graph says it: the item a document entity is the same as
# or a kind of corresponds to it; one it is about, the entity explains.
_JUDGED_KIND: dict[str, RelationKind] = {
    "same": "concept_correspondence",
    "kind_of": "concept_correspondence",
    "related": "explains",
}
_NODE_KIND = {"concept": "concept", "table": "table", "term": "term", "metric": "metric"}


def _judged(
    project: str,
    snapshot: KnowledgeSnapshot,
    origins: dict[str, NodeObservation],
    judged: DocumentLinks | None,
) -> list[LinkObservation]:
    """The document's judged links (core.documents.links) to items of the snapshot: a link
    taken, confirmed; a `related` one at RELATED_EVIDENCE or surer, a candidate a person may
    confirm. Each with the judge as its decision (model and prompt) and how sure."""
    from core.documents.evidence import RELATED_EVIDENCE

    if judged is None or judged.knowledge_version is None:
        return []
    tables = {t.id: t for t in snapshot.tables}
    present = {
        "concept": {c.name for c in snapshot.concepts},
        "term": {t.term for t in snapshot.terms},
        "metric": {m.id for m in snapshot.metrics},
        "table": set(tables),
    }
    concepts = {c.name: c for c in snapshot.concepts}
    terms = {t.term: t for t in snapshot.terms}
    metrics = {m.id: m for m in snapshot.metrics}

    def needs(kind: str, item: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The tables and columns a person must read to see the item (its access)."""
        if kind == "column":
            return (item.rpartition(".")[0],), (item,)
        if kind == "table":
            return (item,), ()
        if kind == "concept":
            ids = concepts[item].identifiers
            return tuple(dict.fromkeys(i.rsplit(".", 1)[0] for i in ids if "." in i)), tuple(ids)
        if kind == "term":
            refs = terms[item].refers
            return (
                tuple(dict.fromkeys(r.table for r in refs if r.table)),
                tuple(f"{r.table}.{r.column}" for r in refs if r.table and r.column),
            )
        metric = metrics[item]
        return (metric.table,), tuple(
            f"{metric.table}.{c}" for c in (metric.target_column, metric.time_column) if c
        )

    found = []
    for item in judged.links:
        original = origins.get(item.entity)
        taken = item.status == "accepted"
        sure = item.relation == "related" and item.confidence >= RELATED_EVIDENCE
        if original is None or not (taken or sure):
            continue
        if item.kind == "column":
            table, _, column = item.item.rpartition(".")
            if table not in tables or column not in {c.name for c in tables[table].columns}:
                continue
            target = graph_id(project, "column", [table, column])
        elif item.item in present.get(item.kind, set()):
            target = graph_id(project, _NODE_KIND[item.kind], item.item)
        else:
            continue
        tables_read, columns_read = needs(item.kind, item.item)
        if not tables_read:
            continue  # an item no table backs: nothing a person's access could say of it
        evidence = (
            *original.provenance,
            Provenance(
                kind="database",
                knowledge_version=judged.knowledge_version,
                tables=tables_read,
                columns=columns_read,
            ),
        )
        found.append(
            link(
                project,
                original.id,
                target,
                _JUDGED_KIND[item.relation],
                evidence,
                basis=f"{JUDGED}{item.relation}:{item.confidence:.2f}:{judged.prompt_version}",
                scope=original.scope,
                label=item.why[:200],
                judgment="confirmed" if taken else "candidate",
            )
        )
    return found
