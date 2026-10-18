"""Reuse an applied mapping only for unchanged source meaning in its original scope."""

import json

from application.documents.document_store import document_prefix
from application.projects.source_context_objects import missing
from core.project_graph.model import GraphScope


def validated(files, project, document, source, mappings):
    current = {n.id: n for n in source.nodes}
    version = next(n for n in source.nodes if n.kind == "document").provenance[0].analysis_version
    accepted = []
    for mapping in mappings:
        found = current.get(mapping["node"])
        if (mapping["document_id"], mapping["analysis_version"]) != (document.id, version):
            root = (
                f"{document_prefix(project, mapping['document_id'])}/source-knowledge/"
                f"v{mapping['analysis_version']:04d}"
            )
            try:
                previous = json.loads(files.get_json(f"{root}/{mapping['page']:05d}.json"))
                manifest = json.loads(files.get_json(f"{root}/manifest.json"))
            except Exception as error:
                if missing(error):
                    continue
                raise
            old = next((n for n in previous["nodes"] if n["id"] == mapping["node"]), None)
            metadata = document.source.metadata if document.source else {}
            if not old or any(
                manifest["scope"].get(key, "") != metadata.get(key, "")
                for key in GraphScope.model_fields
            ):
                continue
            if document.source and (
                manifest["scope"].get("collection_id") != document.source.collection_id
                or manifest["scope"].get("path") != document.source.path
            ):
                continue
            if mapping["document_id"] != document.id and (
                not document.source
                or mapping["document_id"] not in document.source.previous_document_ids
            ):
                continue
            matches = [
                n
                for n in source.nodes
                if (n.properties.get("previous_kind") or n.kind) == old["kind"]
                and n.label == old["label"]
                and " ".join(n.description.split()) == " ".join(old.get("description", "").split())
                and {p.quote for p in n.provenance if p.quote}
                == {p["quote"] for p in old["evidence"]}
            ]
            found = matches[0] if len(matches) == 1 else None
        if found:
            accepted.append(
                {
                    **mapping,
                    "node": found.id,
                    "document_id": document.id,
                    "analysis_version": version,
                }
            )
    return accepted
