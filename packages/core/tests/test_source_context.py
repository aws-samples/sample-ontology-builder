import io
import re
from dataclasses import replace

import pytest
from openpyxl import Workbook

from core.source_context.bind import accept, bind, carry_resolved, open_conflicts, resolve
from core.source_context.match import compatible
from core.source_context.model import ContextError, Dataset, MaterialRef
from core.source_context.schema_sheet import SheetLimits
from core.sources.catalog import Column, Table
from core.sources.json_files import JsonManifest, prepare_json
from core.sources.json_lineage import from_catalog, from_manifest
from core.tests.header_fake import read_schema

HEAD = ["그룹", "서비스", "컬렉션", "필드 경로", "물리 필드명", "타입", "설명", "조인키"]
REF = MaterialRef(document_id="doc", purpose="schema", analysis_version=1, sha256="digest")


def workbook(sheets):
    book = Workbook()
    book.remove(book.active)
    for title, rows in sheets:
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def material(rows):
    return read_schema(workbook([("dictionary", [HEAD, *rows])]), REF)[0]


def source(value, name="devices.json"):
    import json

    manifest = prepare_json(io.BytesIO(json.dumps(value).encode()), name, "test", lambda *_: None)
    names = {t.key: f"db.{t.spec.table_name}" for t in manifest.tables}
    catalog = {
        names[t.key]: Table(
            database="db",
            name=t.spec.table_name,
            columns=[Column(name=c.name, type=c.type) for c in t.spec.columns],
        )
        for t in manifest.tables
    }
    origins = from_manifest(manifest, names, catalog)
    dataset = Dataset(
        id="upload",
        source_id="source",
        root_table=names[manifest.tables[0].key],
        tables=list(names.values()),
        file_name=name,
    )
    return manifest, dataset, origins


def test_sheet_headers_positions_and_quotes_survive_blank_rows_and_chunking():
    data = workbook(
        [
            (
                "first",
                [
                    HEAD,
                    ["A", "Enroll", "devices", "license.assignedAt", "", "Date", "할당 시각", ""],
                    [],
                    [
                        "A",
                        "Enroll",
                        "devices",
                        "id",
                        "_id",
                        "String",
                        "원본 | 식별자\n설명",
                        "주키",
                    ],
                ],
            ),
            (
                "second",
                [
                    ["그룹", "서비스", "컬렉션", "필드 경로", "타입", "설명", "조인키"],
                    ["B", "Telemetry", "assets", "state", "String", "현재 상태", ""],
                ],
            ),
        ]
    )
    found, prepared = read_schema(data, REF, replace(SheetLimits(), segment_rows=1))
    assert len(found.claims) == 3
    assert [c.citation.row for c in found.claims] == [2, 4, 2]
    assert found.claims[-1].declared_type == "String"
    assert found.claims[-1].description == "현재 상태"
    for claim in found.claims:
        e = claim.citation
        assert prepared.segments[e.segment].text[e.start : e.end] == e.quote
    assert found.claims[1].citation.cell == "G4"


def test_an_unreadable_or_over_budget_dictionary_is_not_reported_complete():
    with pytest.raises(ContextError):
        read_schema(b"not excel", REF)
    with pytest.raises(ContextError, match="행 수"):
        read_schema(
            workbook([("x", [HEAD, ["A", "A", "devices", "id", "", "String", "ID"]])]),
            REF,
            replace(SheetLimits(), rows=1),
        )


@pytest.mark.parametrize("include_references", [False, True])
def test_a_dictionary_whose_used_range_is_misreported_is_read_whole_and_entities_are_refused(
    include_references,
):
    import zipfile

    data = workbook([("dictionary", [HEAD, ["A", "Enroll", "devices", "id", "", "String", "ID"]])])
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as before, zipfile.ZipFile(out, "w") as after:
        for entry in before.infolist():
            body = before.read(entry)
            if entry.filename.startswith("xl/worksheets/"):
                body = re.sub(rb'<dimension ref="[^"]*"', b'<dimension ref="A1"', body)
            after.writestr(entry, body)
    found = read_schema(out.getvalue(), REF, include_references=include_references)[0]
    assert [c.path for c in found.claims] == [["k:id"]]
    entity = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as before, zipfile.ZipFile(entity, "w") as after:
        for entry in before.infolist():
            body = before.read(entry)
            if entry.filename == "xl/workbook.xml":
                body = b'<!DOCTYPE x [<!ENTITY e "e">]>' + body.split(b"?>", 1)[-1]
            after.writestr(entry, body)
    with pytest.raises(ContextError, match="외부 정의"):
        read_schema(entity.getvalue(), REF, include_references=include_references)


def test_conflicting_documents_require_one_explicit_definition_and_never_waive_a_type_mismatch():
    _, dataset, origins = source([{"_id": "one"}])
    first = material([["A", "Enroll", "devices", "id", "_id", "String", "Local ID"]])
    second = read_schema(
        workbook(
            [("dictionary", [HEAD, ["A", "Enroll", "devices", "id", "_id", "String", "Global ID"]])]
        ),
        REF.model_copy(update={"document_id": "second"}),
    )[0]
    context = bind("source", "capture", [first, second], [dataset], origins)
    assert [b.status for b in context.bindings] == ["conflict", "conflict"]
    assert open_conflicts(context.bindings) == {b.id for b in context.bindings}
    with pytest.raises(ContextError):
        accept(context, [context.bindings[0].id])
    chosen = resolve(context, [context.bindings[0].id])
    assert open_conflicts(chosen.bindings) == set()
    chosen = accept(chosen, [chosen.bindings[0].id])
    assert chosen.bindings[0].accepted and not chosen.bindings[1].accepted
    with pytest.raises(ContextError):
        resolve(context, [b.id for b in context.bindings])
    wrong = material([["A", "Enroll", "devices", "id", "_id", "Date", "A date"]])
    mismatched = bind("source", "capture", [wrong], [dataset], origins)
    with pytest.raises(ContextError):
        resolve(mismatched, [mismatched.bindings[0].id])
    assert compatible("Number", "decimal(38,6)")


def test_a_chosen_description_is_carried_while_its_conflict_lasts_and_dropped_after():
    """Re-binding after a review (another collection chosen, a document removed) keeps the
    reviewer's choice where the conflict is still there, and is no error where it is gone."""
    _, dataset, origins = source([{"_id": "one"}])
    first = material([["A", "Enroll", "devices", "id", "_id", "String", "Local ID"]])
    second = read_schema(
        workbook(
            [("dictionary", [HEAD, ["A", "Enroll", "devices", "id", "_id", "String", "Global ID"]])]
        ),
        REF.model_copy(update={"document_id": "second"}),
    )[0]
    both = bind("source", "capture", [first, second], [dataset], origins)
    chosen = resolve(both, [both.bindings[1].id])
    again = carry_resolved(chosen, bind("source", "capture", [first, second], [dataset], origins))
    assert [(b.status, b.resolved) for b in again.bindings] == [
        ("conflict", False),
        ("exact", True),
    ]
    alone = carry_resolved(chosen, bind("source", "capture", [second], [dataset], origins))
    assert [(b.status, b.resolved) for b in alone.bindings] == [("exact", False)]


def test_manifest_ancestry_is_read_without_changing_its_revision():
    manifest, dataset, origins = source(
        [{"_id": "one", "items": [{"licenseId": "a"}], "a.b": "literal", "a": {"b": "nested"}}]
    )
    before = manifest.revision()
    copy = JsonManifest.model_validate_json(manifest.model_dump_json())
    assert copy.revision() == before
    paths = {tuple(f.path) for t in origins for f in t.fields if f.kind == "value"}
    assert ("k:items", "[]", "k:licenseId") in paths
    assert ("k:a.b",) in paths
    assert ("k:a", "k:b") in paths
    assert len(dataset.tables) == 2
    assert manifest.revision() == before


def test_exact_fields_and_array_elements_bind_but_array_length_is_not_a_value():
    _, dataset, origins = source([{"_id": "one", "items": [{"licenseId": "a"}]}])
    doc = material(
        [
            ["A", "Enroll", "devices", "id", "_id", "String", "문서 ID", "주키"],
            ["A", "Enroll", "devices", "items", "", "List", "항목 배열", ""],
            ["A", "Enroll", "devices", "items[].licenseId", "", "String", "라이선스 ID", ""],
        ]
    )
    context = bind("source", "capture", [doc], [dataset], origins)
    assert [b.status for b in context.bindings] == ["exact", "structural", "exact"]
    element = context.bindings[-1].targets[0]
    assert element.table == "db.devices_items"
    assert element.column == "licenseid"
    approved = accept(context, [b.id for b in context.bindings])
    assert all(b.accepted for b in approved.bindings)
    assert not any(b.accepted for b in context.bindings)


def test_namesakes_from_other_services_require_a_collection_choice():
    _, dataset, origins = source([{"id": "a"}])
    doc = material(
        [
            ["A", "Enroll", "devices", "id", "", "String", "등록 단말", ""],
            ["B", "Update", "devices", "id", "", "String", "업데이트 단말", ""],
        ]
    )
    context = bind("source", "capture", [doc], [dataset], origins)
    assert context.datasets[0].collection_id is None
    assert all(b.status == "unavailable" for b in context.bindings)


def test_missing_collection_and_wrong_type_cannot_be_approved():
    _, dataset, origins = source([{"assignedAt": 100}])
    doc = material(
        [
            ["A", "Enroll", "devices", "assignedAt", "", "Date", "할당일", ""],
            ["A", "Enroll", "profiles", "name", "", "String", "프로파일 이름", ""],
        ]
    )
    context = bind("source", "capture", [doc], [dataset], origins)
    assert [b.status for b in context.bindings] == ["conflict", "unavailable"]
    with pytest.raises(ContextError):
        accept(context, [context.bindings[0].id])


def test_catalog_fallback_does_not_invent_child_ancestry():
    table = Table(
        database="db",
        name="items",
        columns=[Column(name="id", type="string", description='JSON path ["id"]')],
    )
    assert from_catalog(table).fields[0].path == ["k:id"]
    child = from_catalog(table, root=False)
    assert not child.complete and child.fields == []
