"""Classify explicit structures using stored cells, declarations and OpenAPI syntax.

A sheet's header row is read by the role a model gives each column (core.documents.
header_roles), never by its words. Code literals, paths and scopes remain exact.
Unrecognized prose remains in the original source projection, without a review case.
"""

import json
import re

from core.documents.header_roles import HeaderRoles
from core.documents.model import DocumentCell, Segment
from core.knowledge.proposal_identity import fingerprint
from core.project_graph.model import (
    CLASSIFICATION,
    GraphFragment,
    GraphScope,
    NodeObservation,
    graph_id,
    link,
)
from core.source_context.model import Claim, Material

# A code table's columns by the role its header's reading gives them (core.documents.
# header_roles, read by a model): the graph's role -> the reading's roles, the first given.
ROLES = {
    "code": ("code",),
    "label": ("meaning",),
    "set": ("code_set",),
    "column": ("path", "column"),
    "collection": ("collection",),
    "service": ("service",),
    "version": ("version",),
    "product": ("product",),
    "period": ("period",),
    "issuer": ("issuer",),
}
HTTP_METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})


def _columns(
    headers: HeaderRoles, sheet: str, number: int, cells: dict[str, DocumentCell]
) -> dict[str, str]:
    """The row's columns (by letter) by the graph's role, where its header's reading
    (`headers`) makes it a header row; empty for any other row."""
    from openpyxl.utils import column_index_from_string, get_column_letter

    values = [""] * max((column_index_from_string(c) for c in cells), default=0)
    for letter, cell in cells.items():
        values[column_index_from_string(letter) - 1] = cell.value
    read = headers.roles(sheet, number, values)
    return {
        role: get_column_letter(read[found] + 1)
        for role, names in ROLES.items()
        for found in [next((n for n in names if n in read), None)]
        if found is not None
    }


def declaration_key(claim: Claim) -> str:
    return fingerprint([claim.id, claim.collection, claim.path, claim.physical_name])


def structured_segments(segments: list[Segment], headers: HeaderRoles) -> set[int]:
    """Only skip model extraction where the typed reader accounts for every value, its
    code tables read by their headers as `headers` reads them.

    Extra columns, formulas and incomplete rows stay in model input. Complex API
    schemas/descriptions also remain there until their reader has explicit coverage.
    This is intentionally more conservative than recognizing a structure in a page.
    """
    covered, sheets = set(), {}
    for segment in segments:
        if segment.cells:
            columns = sheets.get(segment.title, {})
            rows = {}
            complete = True
            for cell in segment.cells:
                match = re.fullmatch(r"([A-Z]+)([0-9]+)", cell.address)
                if not match or cell.formula:
                    complete = False
                    break
                if cell.value:
                    rows.setdefault(int(match[2]), {})[match[1]] = cell
            if complete:
                for number, cells in rows.items():
                    possible = _columns(headers, segment.title, number, cells)
                    if "code" in possible and "label" in possible:
                        columns = possible
                        sheets[segment.title] = columns
                    elif (
                        not columns
                        or not all(columns[role] in cells for role in ("code", "label"))
                        or ("column" in columns and columns["column"] not in cells)
                    ):
                        complete = False
                    if any(column not in columns.values() for column in cells):
                        complete = False
                    if any(
                        not (0 <= cell.start < cell.end <= len(segment.text))
                        or segment.text[cell.start : cell.end] != cell.value
                        for cell in cells.values()
                    ):
                        complete = False
                remainder = segment.text
                for cell in sorted(segment.cells, key=lambda cell: cell.start, reverse=True):
                    remainder = remainder[: cell.start] + remainder[cell.end :]
                remainder = re.sub(r"\b[A-Z]+[0-9]+\b", "", remainder)
                if remainder.strip(" \t\r\n|:;,"):
                    complete = False
                if complete and rows:
                    covered.add(segment.index)
            continue
        try:
            spec = json.loads(segment.source_text or segment.text)
        except ValueError, TypeError:
            continue
        if (
            isinstance(spec, dict)
            and (spec.get("openapi") or spec.get("swagger"))
            and set(spec) <= {"openapi", "swagger", "info", "paths"}
            and isinstance(spec.get("info"), dict)
            and set(spec["info"]) <= {"title", "version"}
            and all(isinstance(value, str) for value in spec["info"].values())
            and isinstance(spec.get("paths"), dict)
            and spec["paths"]
            and all(
                path.startswith("/")
                and isinstance(operations, dict)
                and operations
                and all(
                    method in HTTP_METHODS
                    and isinstance(operation, dict)
                    and set(operation) <= {"summary"}
                    and all(isinstance(value, str) for value in operation.values())
                    for method, operation in operations.items()
                )
                for path, operations in spec["paths"].items()
            )
        ):
            covered.add(segment.index)
    return covered


def structured(
    fragment: GraphFragment,
    segments: list[Segment],
    materials: tuple[Material, ...] = (),
    headers: HeaderRoles | None = None,
) -> GraphFragment:
    """Add typed structure and reclassify only original nodes at the exact same evidence.
    A sheet's code table is read by its header as `headers` reads it (header_roles);
    none read without one."""
    headers = headers or HeaderRoles()
    nodes, links = {n.id: n for n in fragment.nodes}, {e.id: e for e in fragment.links}
    document = next(n for n in fragment.nodes if n.kind == "document")
    base = document.provenance[0]
    project = fragment.project_id
    texts = {s.index: s.text for s in segments}
    classifications: dict[tuple[int, int, int], tuple[str, GraphScope]] = {}

    def proof(segment, start, end):
        text = texts.get(segment, "")
        if not 0 <= start < end <= len(text):
            return ()
        return (
            base.model_copy(
                update={
                    "segment": segment,
                    "start": start,
                    "end": end,
                    "quote": text[start:end],
                }
            ),
        )

    def add(kind, identity, label, evidence, scope, *, description="", properties=None):
        id = graph_id(project, kind, [fragment.unit, identity])
        value = NodeObservation(
            id=id,
            kind=kind,
            label=label,
            description=description,
            provenance=evidence,
            scope=scope,
            origin_id=document.origin_id,
            group=document.group,
            source_type=document.source_type,
            classification_basis="explicit-structure",
            properties=properties or {},
        )
        if id in nodes:
            combined = {p.model_dump_json(): p for p in (*nodes[id].provenance, *evidence)}
            previous = json.loads(nodes[id].properties.get("declaration_keys", "[]"))
            incoming = json.loads(value.properties.get("declaration_keys", "[]"))
            value = value.model_copy(
                update={
                    "provenance": tuple(combined.values()),
                    "properties": {
                        **value.properties,
                        **(
                            {"declaration_keys": json.dumps(sorted(set(previous + incoming)))}
                            if previous or incoming
                            else {}
                        ),
                    },
                }
            )
        nodes[id] = value
        relation = link(
            project,
            document.id,
            id,
            "explains",
            evidence,
            basis="explicit-structure",
            scope=scope,
        )
        links[relation.id] = relation
        return id

    def connect(subject, object, evidence, scope):
        relation = link(
            project,
            subject,
            object,
            "contains",
            evidence,
            basis="explicit-structure",
            scope=scope,
        )
        links[relation.id] = relation

    for material in materials:
        if (
            material.ref.document_id != base.document_id
            or material.ref.analysis_version != base.analysis_version
        ):
            raise ValueError("Material and source publication differ")
        collections = {c.id: c for c in material.collections}
        for claim in material.claims:
            cite = claim.citation
            evidence = proof(cite.segment, cite.start, cite.end)
            if not evidence or evidence[0].quote != cite.quote:
                continue
            collection = collections.get(claim.collection)
            if collection is None:
                continue
            scope = document.scope.model_copy(
                update={
                    "service": collection.service or document.scope.service,
                    "namespace": collection.group or document.scope.namespace,
                }
            )
            table = add(
                "declared_table",
                collection.id,
                collection.label or collection.name,
                evidence,
                scope,
                description=collection.description,
                properties={
                    "declared_name": collection.name,
                    "observed": False,
                    "declaration_keys": json.dumps([declaration_key(claim)]),
                },
            )
            if claim.kind == "field":
                column = add(
                    "declared_column",
                    [collection.id, claim.path, claim.physical_name],
                    claim.physical_name or ".".join(claim.path),
                    evidence,
                    scope,
                    description=claim.description,
                    properties={
                        "declared_type": claim.declared_type,
                        "observed": False,
                        "declaration_keys": json.dumps([declaration_key(claim)]),
                    },
                )
                connect(table, column, evidence, scope)
                statement = add(
                    "statement",
                    ["declared-claim", claim.id],
                    claim.physical_name or ".".join(claim.path),
                    evidence,
                    scope,
                    description=claim.description or cite.quote,
                    properties={"declared_type": claim.declared_type, "key_note": claim.key_note},
                )
                about = link(
                    project,
                    statement,
                    column,
                    "about",
                    evidence,
                    basis="explicit-declaration",
                    scope=scope,
                )
                links[about.id] = about
                classifications[(cite.segment, cite.start, cite.end)] = ("declared_column", scope)
            elif claim.kind == "table":
                classifications[(cite.segment, cite.start, cite.end)] = ("declared_table", scope)

    sheet_columns = {}
    for segment in segments:
        if segment.cells:
            rows = {}
            for cell in segment.cells:
                match = re.fullmatch(r"([A-Z]+)([0-9]+)", cell.address)
                if match:
                    rows.setdefault(int(match[2]), {})[match[1]] = cell
            columns = sheet_columns.get(segment.title, {})
            for number, cells in sorted(rows.items()):
                possible = _columns(headers, segment.title, number, cells)
                if "code" in possible and "label" in possible:
                    columns = possible
                    sheet_columns[segment.title] = columns
                    continue
                if not columns:
                    continue
                code, label = cells.get(columns["code"]), cells.get(columns["label"])
                if not code or not label or not code.value or code.formula:
                    continue
                group_cell = cells.get(columns.get("set"))
                group = group_cell.value if group_cell and group_cell.value else segment.title
                if not group:
                    continue
                evidence = proof(segment.index, code.start, code.end)
                label_evidence = proof(segment.index, label.start, label.end)
                if not evidence or not label_evidence:
                    continue
                field = cells.get(columns.get("column"))
                collection = cells.get(columns.get("collection"))
                service = cells.get(columns.get("service"))
                scoped = {
                    role: cells[columns[role]].value
                    for role in ("version", "product", "period", "issuer")
                    if role in columns and columns[role] in cells
                }
                scope_evidence = tuple(
                    item
                    for role in (
                        "version",
                        "product",
                        "period",
                        "issuer",
                        "column",
                        "collection",
                        "service",
                    )
                    if role in columns and columns[role] in cells
                    for cell in [cells[columns[role]]]
                    for item in proof(segment.index, cell.start, cell.end)
                )
                if "column" in columns and (not field or not field.value):
                    continue
                scope = document.scope.model_copy(
                    update={
                        "code_set": group,
                        "column": field.value if field else "",
                        "namespace": collection.value if collection else document.scope.namespace,
                        "service": service.value if service else document.scope.service,
                        **scoped,
                    }
                )
                set_label = f"{group} · {field.value}" if field else group
                set_id = add("code_set", [scope.model_dump(), group], set_label, evidence, scope)
                value_id = add(
                    "code_value",
                    [scope.model_dump(), code.value, label.value],
                    code.value,
                    (*evidence, *label_evidence, *scope_evidence),
                    scope,
                    description=label.value,
                    properties={"literal": code.value},
                )
                connect(set_id, value_id, evidence, scope)
                classifications[(segment.index, code.start, code.end)] = ("code_value", scope)

        # JSON OpenAPI is explicit; arbitrary path-like words in prose are not.
        try:
            spec = json.loads(segment.source_text or segment.text)
        except ValueError, TypeError:
            continue
        if (
            not isinstance(spec, dict)
            or not (spec.get("openapi") or spec.get("swagger"))
            or not isinstance(spec.get("paths"), dict)
        ):
            continue
        info = spec.get("info", {})
        if not isinstance(info, dict):
            continue
        service, version = info.get("title", ""), info.get("version", "")
        if not isinstance(service, str) or not isinstance(version, str):
            continue
        scope = document.scope.model_copy(update={"service": service, "version": version})
        whole = proof(segment.index, 0, len(segment.text))
        if not whole:
            continue
        service_id = add("api_service", scope.model_dump(), service or document.label, whole, scope)
        for path, operations in spec["paths"].items():
            if not isinstance(operations, dict) or not path.startswith("/"):
                continue
            for method, operation in operations.items():
                if method not in HTTP_METHODS or not isinstance(operation, dict):
                    continue
                description = operation.get("summary", "")
                operation_id = add(
                    "api_operation",
                    [scope.model_dump(), method, path],
                    f"{method.upper()} {path}",
                    whole,
                    scope,
                    description=description if isinstance(description, str) else "",
                    properties={"method": method.upper(), "path": path},
                )
                connect(service_id, operation_id, whole, scope)
                # Only exact, grounded path quotes are eligible for reclassification.
                for original in fragment.nodes:
                    for p in original.provenance:
                        if p.segment == segment.index and p.quote == path:
                            classifications[(p.segment, p.start, p.end)] = ("api_operation", scope)
    for original in fragment.nodes:
        matched = {
            classifications[(p.segment, p.start, p.end)][0]
            for p in original.provenance
            if (p.segment, p.start, p.end) in classifications
        }
        if len(matched) == 1 and original.kind in {"concept", "entity"}:
            scope = next(
                classifications[(p.segment, p.start, p.end)][1]
                for p in original.provenance
                if (p.segment, p.start, p.end) in classifications
            )
            nodes[original.id] = original.model_copy(
                update={
                    "kind": next(iter(matched)),
                    "scope": scope,
                    "classification_basis": "explicit-structure",
                    "properties": {**original.properties, "previous_kind": original.kind},
                }
            )
    return fragment.model_copy(
        update={
            "nodes": tuple(nodes.values()),
            "links": tuple(links.values()),
            "input_fingerprint": fingerprint(
                [
                    fragment.input_fingerprint,
                    CLASSIFICATION,
                    [m.model_dump(mode="json") for m in materials],
                    [
                        s.model_dump(mode="json", include={"index", "text", "cells"})
                        for s in segments
                    ],
                    # The header reading, where there is one (a workbook's).
                    *([headers.model_dump(mode="json")] if headers.rows else []),
                ]
            ),
        }
    )
