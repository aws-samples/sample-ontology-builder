"""Lossless exploratory projections of stored source and execution knowledge.

Source IDs agree with the existing source graph. Extra typed relations restore
information already present in DocumentAnalysis/RDF; no extraction call is made.
"""

import json
from typing import Literal

from core.documents.model import Document, DocumentAnalysis, DocumentEntity, Evidence, Segment
from core.documents.source_knowledge import PAGE_SIZE, build, node_id
from core.knowledge.model import KnowledgeSnapshot, TextForm
from core.knowledge.proposal_identity import fingerprint
from core.project_graph.model import (
    CLASSIFICATION,
    FORMAT,
    GraphFragment,
    GraphScope,
    NodeObservation,
    Provenance,
    graph_id,
    link,
)


def document_unit(document: Document) -> str:
    source = document.source
    return fingerprint(
        ["collection", source.collection_id, source.path] if source else ["document", document.id]
    )


def source_projection(
    document: Document,
    analysis: DocumentAnalysis,
    segments: list[Segment],
    *,
    source_type: Literal["document", "web"] = "document",
) -> GraphFragment:
    source = build(document, analysis, segments)
    project = document.project_id
    unit = document_unit(document)
    metadata = document.source.metadata if document.source else {}
    scope = GraphScope(
        **{key: metadata[key] for key in GraphScope.model_fields if metadata.get(key)}
    )
    # The source family resolver is conservative; content-identical copies share
    # one independence bucket even when uploaded under different IDs.
    family = source.original_family or document.sha256 or unit
    base = Provenance(
        kind="source",
        document_id=document.id,
        source_unit=unit,
        analysis_version=analysis.version,
        content_version=analysis.content_version,
        content_hash=document.sha256,
        family=family,
        family_verified=False,
    )
    text = {s.index: s.text for s in segments}

    def evidence(entries: list[Evidence]) -> tuple[Provenance, ...]:
        return tuple(
            base.model_copy(
                update={
                    "segment": e.segment,
                    "start": e.start,
                    "end": e.end,
                    "quote": e.quote,
                }
            )
            for e in entries
            if e.quote
            and 0 <= e.start < e.end <= len(text.get(e.segment, ""))
            and text[e.segment][e.start : e.end] == e.quote
        )

    group = (
        scope.service
        or scope.product
        or (f"collection:{document.source.collection_id}" if document.source else family)
    )
    document_id = graph_id(project, "document", unit)
    nodes = [
        NodeObservation(
            id=document_id,
            kind="document",
            label=document.name,
            scope=scope,
            provenance=(base,),
            origin_id=document.id,
            group=group,
            source_type=source_type,
            classification_basis="stored-document",
        )
    ]
    source_pages = {
        node.id: index // PAGE_SIZE
        for index, node in enumerate(
            sorted(source.nodes, key=lambda node: (node.kind != "entity", node.label, node.id))
        )
    }
    said = {entity.id: entity for entity in analysis.entities}
    for node in source.nodes:
        quotes = [entry.quote.casefold() for entry in node.evidence]
        independently_worded = any(node.label.casefold() in quote for quote in quotes) and (
            not node.description or any(node.description.casefold() in quote for quote in quotes)
        )
        nodes.append(
            NodeObservation(
                id=node.id,
                kind=node.kind,
                label=node.label,
                description=node.description,
                scope=scope,
                provenance=evidence(node.evidence),
                origin_id=node.origin_id,
                group=group,
                source_type=source_type,
                classification_basis="stored-analysis",
                properties={
                    "source_page": source_pages[node.id],
                    "source_concept": node.concept,
                    "requires_whole_data": bool(
                        analysis.knowledge_version is not None and not independently_worded
                    ),
                    **shown_properties(node.i18n),
                    **_entity_properties(
                        said.get(node.origin_id) if node.kind == "entity" else None
                    ),
                },
            )
        )
    available = {n.id for n in nodes}
    entities = {n.origin_id: n for n in nodes if n.kind == "entity"}
    concepts = {n.origin_id: n for n in nodes if n.kind == "concept"}
    statements = {n.origin_id: n for n in nodes if n.kind == "statement"}
    relation_type_ids = {r.name for r in analysis.relation_proposals}
    links = [
        link(
            project,
            edge.subject,
            edge.object,
            "relation_type" if edge.origin_id in relation_type_ids else "source_assertion",
            evidence(edge.evidence),
            basis="stored-analysis",
            scope=scope,
            label=edge.label,
            origin_id=edge.origin_id,
        ).model_copy(
            update={
                "requires_whole_data": bool(
                    analysis.knowledge_version is not None
                    and edge.label
                    and not any(edge.label.casefold() in p.quote.casefold() for p in edge.evidence)
                ),
            }
        )
        for edge in source.edges
        if edge.subject in available and edge.object in available
    ]
    for node in nodes[1:]:
        links.append(
            link(
                project,
                document_id,
                node.id,
                "explains" if node.kind == "concept" else "evidence_for",
                node.provenance,
                basis="exact-source-evidence",
                scope=scope,
            )
        )
    for entity in analysis.entities:
        current = entities.get(entity.id)
        if current is None:
            continue
        concept = concepts.get(entity.concept)
        if concept:
            links.append(
                link(
                    project,
                    current.id,
                    concept.id,
                    "instance_of",
                    current.provenance,
                    basis="declared-entity-type",
                    scope=scope,
                )
            )
        for attr in entity.attributes:
            proof = evidence([attr.evidence])
            if not proof:
                continue
            id = node_id(
                f"{project}:{document.id}", "attribute", [entity.id, attr.name, attr.value]
            )
            node = NodeObservation(
                id=id,
                kind="attribute",
                label=attr.name,
                description=attr.value,
                properties={
                    "value": attr.value,
                    # The reading said the value tells this one from others of its kind
                    # (core.project_graph.namesakes: what joins two documents' namesakes).
                    **({"identifies": True} if attr.identifies else {}),
                    "requires_whole_data": bool(
                        analysis.knowledge_version is not None
                        and not any(
                            attr.name.casefold() in p.quote.casefold()
                            and attr.value.casefold() in p.quote.casefold()
                            for p in proof
                        )
                    ),
                },
                scope=scope,
                provenance=proof,
                origin_id=entity.id,
                group=group,
                source_type=source_type,
                classification_basis="stored-attribute",
            )
            if id not in available:
                nodes.append(node)
                available.add(id)
            links.append(
                link(
                    project,
                    current.id,
                    id,
                    "attribute",
                    proof,
                    basis="declared-attribute",
                    scope=scope,
                )
            )
    for statement in analysis.statements:
        node = statements.get(statement.id)
        if node:
            for entity in statement.entities:
                if target := entities.get(entity):
                    links.append(
                        link(
                            project,
                            node.id,
                            target.id,
                            "about",
                            node.provenance,
                            basis="declared-statement-target",
                            scope=scope,
                        )
                    )
    return GraphFragment(
        project_id=project,
        unit=unit,
        input_fingerprint=fingerprint([FORMAT, CLASSIFICATION, source.fingerprint]),
        nodes=tuple(nodes),
        links=tuple({e.id: e for e in links}.values()),
        issues=tuple(source.issues),
    )


def _entity_properties(entity: DocumentEntity | None) -> dict[str, str | bool]:
    """What a document's entity is matched with another document's by (namesakes): the
    other names its document calls it by (found by them too), and whether its kind is
    one its document proposed."""
    if entity is None:
        return {}
    found: dict[str, str | bool] = {"source_proposed": entity.proposed_concept}
    if entity.aliases:
        found["aliases"] = json.dumps(entity.aliases, ensure_ascii=False)
        found["search_text"] = " ".join(entity.aliases)
    return found


def shown_properties(forms: dict[str, TextForm]) -> dict[str, str]:
    """A node's words in the project's other languages, as prepared with its analysis
    (core.documents.texts), kept as properties (`label@en`, `description@en`): what a
    screen in that language shows for it, its own label and description the base words."""
    found = {}
    for lang, form in sorted(forms.items()):
        if form.label:
            found[f"label@{lang}"] = form.label
        if form.description:
            found[f"description@{lang}"] = form.description
    return found


def _search_text(item, *identifiers: str) -> str:
    """Its names a search finds it by: identifiers and synonyms, in every language. Its
    words in other languages are searched as kept (`label@`, `description@`), so a reader
    to whom those are withheld (a scoped read drops them) does not find it by them."""
    words = [*identifiers, *getattr(item, "synonyms", ())]
    for form in item.i18n.values():
        words.extend(form.synonyms)
    return " ".join(words)


def snapshot_projection(snapshot: KnowledgeSnapshot) -> GraphFragment:
    """Project definitions stay separate from claims and measured instance relations.

    Callers filter database scope before building this fragment, then filter provenance
    again together with source fragments before any representative or ranking is built.
    """
    project = snapshot.project_id
    nodes, links = [], []
    tables = {t.id: t for t in snapshot.tables}
    concept_ids = {c.name: graph_id(project, "concept", c.name) for c in snapshot.concepts}
    table_ids = {t.id: graph_id(project, "table", t.id) for t in snapshot.tables}

    def proof(table: str = "", columns=()) -> tuple[Provenance, ...]:
        return (
            Provenance(
                kind="database" if table else "project",
                knowledge_version=snapshot.version,
                tables=(table,) if table else (),
                columns=tuple(f"{table}.{c}" for c in columns),
            ),
        )

    for table in snapshot.tables:
        id = table_ids[table.id]
        scope = GraphScope(namespace=table.source_id)
        nodes.append(
            NodeObservation(
                id=id,
                kind="table",
                label=table.label or table.name,
                description=table.description,
                scope=scope,
                provenance=proof(table.id),
                origin_id=table.id,
                group=table.source_id,
                source_type="database",
                applied=True,
                classification_basis="observed-schema",
                properties={
                    "database": table.database,
                    "table": table.name,
                    "rows": table.rows,
                    "search_text": _search_text(table, table.id, table.name),
                    **shown_properties(table.i18n),
                },
            )
        )
        for column in table.columns:
            cid = graph_id(project, "column", [table.id, column.name])
            cp = proof(table.id, [column.name])
            nodes.append(
                NodeObservation(
                    id=cid,
                    kind="column",
                    label=column.label or column.name,
                    description=column.description,
                    provenance=cp,
                    scope=scope,
                    origin_id=f"{table.id}.{column.name}",
                    group=table.source_id,
                    source_type="database",
                    applied=True,
                    classification_basis="observed-schema",
                    properties={
                        "name": column.name,
                        "type": column.type,
                        "search_text": _search_text(column, column.name),
                        **shown_properties(column.i18n),
                    },
                )
            )
            links.append(link(project, id, cid, "contains", cp, basis="observed-schema"))
    for concept in snapshot.concepts:
        id = concept_ids[concept.name]
        bound = {
            binding.table
            for binding in concept.bindings
            if binding.aligned and binding.table in tables
        }
        cp = tuple(p for t in sorted(bound) for p in proof(t)) or proof()
        nodes.append(
            NodeObservation(
                id=id,
                kind="concept",
                label=concept.label,
                description=concept.description,
                provenance=cp,
                origin_id=concept.name,
                applied=True,
                group=min((tables[t].source_id for t in bound), default="project"),
                source_type="database",
                classification_basis="applied-project-concept",
                scope=GraphScope(namespace=f"project:{project}"),
                properties={
                    "search_text": _search_text(concept, concept.name),
                    **shown_properties(concept.i18n),
                },
            )
        )
        for binding in concept.bindings:
            if not binding.aligned or binding.table not in tables:
                continue
            links.append(
                link(
                    project,
                    id,
                    table_ids[binding.table],
                    "stored_in",
                    proof(binding.table, binding.columns),
                    basis="applied-concept-binding",
                )
            )
    for metric in snapshot.metrics:
        if metric.table not in tables:
            continue
        id = graph_id(project, "metric", metric.id)
        columns = [c for c in [metric.target_column, metric.time_column] if c]
        columns.extend(f.column for f in metric.filters)
        mp = proof(metric.table, columns)
        nodes.append(
            NodeObservation(
                id=id,
                kind="metric",
                label=metric.label,
                description=metric.description,
                provenance=mp,
                origin_id=metric.id,
                applied=True,
                source_type="database",
                group=tables[metric.table].source_id,
                classification_basis="applied-metric",
                properties={
                    "status": metric.status,
                    "search_text": _search_text(metric, metric.name),
                    **shown_properties(metric.i18n),
                },
            )
        )
        links.append(link(project, id, table_ids[metric.table], "uses", mp, basis="applied-metric"))
        for concept in snapshot.concepts:
            if (
                metric.target_column
                and f"{metric.table}.{metric.target_column}" in concept.identifiers
            ):
                links.append(
                    link(
                        project,
                        id,
                        concept_ids[concept.name],
                        "computes",
                        mp,
                        basis="applied-metric-identifier",
                    )
                )
        for column in columns:
            if column in {c.name for c in tables[metric.table].columns}:
                links.append(
                    link(
                        project,
                        id,
                        graph_id(project, "column", [metric.table, column]),
                        "uses",
                        mp,
                        basis="applied-metric-column",
                    )
                )
    for join in snapshot.joins:
        if join.child_table in tables and join.parent_table in tables:
            jp = (
                *proof(join.child_table, [c for c, _ in join.pairs]),
                *proof(join.parent_table, [c for _, c in join.pairs]),
            )
            links.append(
                link(
                    project,
                    table_ids[join.child_table],
                    table_ids[join.parent_table],
                    "measured_join",
                    jp,
                    basis="applied-join",
                    label=join.cardinality,
                    origin_id=join.id,
                )
            )
    for relation in snapshot.concept_relations:
        if relation.subject in concept_ids and relation.object in concept_ids:
            links.append(
                link(
                    project,
                    concept_ids[relation.subject],
                    concept_ids[relation.object],
                    "relation_type",
                    proof(relation.table, relation.columns),
                    basis="applied-concept-relation",
                    label=relation.label,
                    origin_id=relation.id,
                )
            )
    for relation in snapshot.relation_types:
        if relation.domain in concept_ids and relation.range in concept_ids:
            links.append(
                link(
                    project,
                    concept_ids[relation.domain],
                    concept_ids[relation.range],
                    "relation_type",
                    proof(),
                    basis="applied-relation-type",
                    label=relation.label,
                    origin_id=relation.name,
                )
            )
    for term in snapshot.terms:
        if any(ref.table and ref.table not in tables for ref in term.refers):
            continue
        tp = (
            tuple(
                p
                for ref in term.refers
                if ref.table
                for p in proof(ref.table, [ref.column] if ref.column else ())
            )
            or proof()
        )
        id = graph_id(project, "term", term.term)
        nodes.append(
            NodeObservation(
                id=id,
                kind="statement",
                label=term.term,
                description=term.meaning,
                provenance=tp,
                origin_id=term.term,
                applied=True,
                source_type="database",
                classification_basis="applied-term",
                properties={"role": "term", "search_text": _search_text(term, term.term)},
            )
        )
        for ref in term.refers:
            if ref.table:
                links.append(
                    link(project, id, table_ids[ref.table], "about", tp, basis="applied-term")
                )
    for domain in snapshot.code_domains:
        if domain.table not in tables:
            continue
        dp = proof(
            domain.table,
            [domain.code_column, *([domain.label_column] if domain.label_column else [])],
        )
        scope = GraphScope(
            namespace=domain.table,
            column=domain.code_column,
            code_set=domain.id,
        )
        set_id = graph_id(project, "code_set", domain.id)
        properties = {"table": domain.table, "column": domain.code_column}
        nodes.append(
            NodeObservation(
                id=set_id,
                kind="code_set",
                label=domain.code_column,
                scope=scope,
                provenance=dp,
                origin_id=domain.id,
                applied=True,
                source_type="database",
                classification_basis="applied-code-domain",
                properties=properties,
            )
        )
        for value, label in domain.values.items():
            value_id = graph_id(project, "code_value", [domain.id, value])
            nodes.append(
                NodeObservation(
                    id=value_id,
                    kind="code_value",
                    label=value,
                    description=label,
                    scope=scope,
                    provenance=dp,
                    origin_id=value,
                    applied=True,
                    source_type="database",
                    classification_basis="applied-code-value",
                    properties={**properties, "literal": value},
                )
            )
            links.append(
                link(project, set_id, value_id, "contains", dp, basis="applied-code-domain")
            )
        links.append(
            link(
                project,
                set_id,
                table_ids[domain.table],
                "stored_in",
                dp,
                basis="applied-code-domain",
            )
        )
    content = [n.model_dump(mode="json") for n in nodes]
    return GraphFragment(
        project_id=project,
        unit="project",
        input_fingerprint=fingerprint(
            [FORMAT, snapshot.version, content, [e.model_dump(mode="json") for e in links]]
        ),
        nodes=tuple(nodes),
        links=tuple({e.id: e for e in links}.values()),
    )
