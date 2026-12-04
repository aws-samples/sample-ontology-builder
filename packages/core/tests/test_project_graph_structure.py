import json
from datetime import UTC, datetime

from core.documents.model import Document, DocumentAnalysis, DocumentCell, Segment
from core.project_graph import structure
from core.project_graph.projection import source_projection
from core.tests.header_fake import segment_roles


def structured(fragment, segments, materials=()):
    # The sheet's headers as the header-role model reads them (header_fake).
    return structure.structured(fragment, segments, materials, segment_roles(segments))


def structured_segments(segments):
    return structure.structured_segments(segments, segment_roles(segments))


def document_graph(segments):
    document = Document(
        id="spec",
        project_id="p",
        name="Specification",
        media_type="text/plain",
        uploaded_by="owner",
        uploaded_at=datetime.now(UTC),
        analysis_version=1,
    )
    analysis = DocumentAnalysis(
        project_id="p",
        document_id="spec",
        version=1,
        created_at=datetime.now(UTC),
        model="stored",
        prompt_version="stored",
    )
    return source_projection(document, analysis, segments)


def sheet(index, rows, first_row=1):
    text, cells = "", []
    for row, values in enumerate(rows, first_row):
        for col, value in enumerate(values):
            start = len(text)
            text += value
            cells.append(
                DocumentCell(
                    address=f"{chr(65 + col)}{row}",
                    value=value,
                    start=start,
                    end=len(text),
                )
            )
            text += "\t"
        text += "\n"
    return Segment(index=index, kind="sheet", title="Codes", text=text, cells=cells)


def test_code_sheet_headers_continue_across_segments_and_columns_keep_separate_literal_meanings():
    segments = [
        sheet(
            0,
            [
                ["Field name", "Code", "Description"],
                ["state", "_", "Normal"],
                ["state", "A", "Active"],
            ],
        ),
        sheet(1, [["other_state", "_", "Unknown"]], first_row=4),
    ]
    graph = structured(document_graph(segments), segments)
    values = [n for n in graph.nodes if n.kind == "code_value"]
    assert len(values) == 3
    assert {(n.scope.column, n.label, n.description) for n in values} == {
        ("state", "_", "Normal"),
        ("state", "A", "Active"),
        ("other_state", "_", "Unknown"),
    }
    assert len({n.id for n in values if n.label == "_"}) == 2
    assert not any(n.kind == "concept" for n in graph.nodes)
    assert graph.model_calls == 0
    assert structured_segments(segments) == {0, 1}


def test_structure_coverage_does_not_discard_extra_prose_or_incomplete_rows():
    complete = sheet(0, [["Field name", "Code", "Description"], ["status", "_", "Normal"]])
    extra = sheet(1, [["status", "A", "Active", "Only after approval"]], first_row=3)
    incomplete = sheet(2, [["status", "B", ""]], first_row=4)
    assert structured_segments([complete, extra, incomplete]) == {0}
    annotated = complete.model_copy(update={"text": complete.text + "\nExceptions need approval."})
    assert structured_segments([annotated]) == set()
    api = {
        "openapi": "3.0.0",
        "info": {"title": "Test", "version": "1"},
        "paths": {"/enroll": {"post": {"summary": "Enroll"}}},
    }
    part = Segment(index=0, kind="section", text=json.dumps(api))
    assert structured_segments([part]) == {0}
    api["paths"]["/enroll"]["post"]["requestBody"] = {"description": "Business conditions"}
    assert structured_segments([part.model_copy(update={"text": json.dumps(api)})]) == set()


def test_openapi_operations_keep_method_service_version_and_exact_path():
    segments = []
    for index, version in enumerate(["1", "2"]):
        body = {
            "openapi": "3.0.0",
            "info": {"title": "Enrollment", "version": version},
            "paths": {"/agents/enroll": {"get": {}, "post": {}, "parameters": []}},
        }
        segments.append(Segment(index=index, kind="section", text=json.dumps(body)))
    graph = structured(document_graph(segments), segments)
    operations = [n for n in graph.nodes if n.kind == "api_operation"]
    assert len(operations) == 4
    assert {
        (n.scope.version, n.properties["method"], n.properties["path"]) for n in operations
    } == {
        (version, method, "/agents/enroll") for version in ["1", "2"] for method in ["GET", "POST"]
    }
    assert all(n.scope.service == "Enrollment" for n in operations)
    ordinary = [Segment(index=0, kind="section", text="The /agents/enroll path is mentioned here.")]
    assert not any(
        n.kind == "api_operation" for n in structured(document_graph(ordinary), ordinary).nodes
    )
