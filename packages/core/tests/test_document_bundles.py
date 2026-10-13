import csv
import io
import zipfile
from datetime import UTC, datetime

import pytest

from core.documents.bundle import CASE_MEDIA, inspect, unpack
from core.documents.bundle_reading import read_bundle_document
from core.documents.collection_knowledge import proposal_groups
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentSource,
    DocumentStatement,
    Evidence,
)


def archive(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        for path, data in files.items():
            z.writestr(path, data)
    return out.getvalue()


def csv_file(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def test_folder_and_existing_zip_members_are_analyzed_once_with_metadata():
    body = (
        '---\ntitle: Profiles\naliases: ["/old-profile"]\n---\n'
        "# Profiles\n{{< note >}}Use a product profile.{{< /note >}}"
    )
    manifest = csv_file(
        [
            {
                "file": "admin/product/README.md",
                "sourceUrl": "https://docs.example/profiles",
                "title": "Profiles",
                "serviceGroup": "product",
            }
        ]
    )
    files = {
        "admin/product/README.md": body,
        "admin/_manifest.csv": manifest,
        "admin/README.md": "Bundle instructions",
    }
    bundle = inspect(
        archive(
            {**{f"bundle/{p}": b for p, b in files.items()}, "bundle/archive.zip": archive(files)}
        )
    )
    assert len(bundle.units) == 1
    [unit] = bundle.units
    assert unit.path == "admin/product/README.md"
    assert unit.metadata["product"] == "product" and unit.metadata["audience"] == "admin"
    assert unit.metadata["source_url"] == "https://docs.example/profiles"
    assert unit.metadata["aliases"] == ["/old-profile"]
    assert sum(s["reason"] == "duplicate_archive_member" for s in bundle.skipped) == 3
    read = read_bundle_document(unit.media_type, unit.data)
    assert "Use a product profile." in read.segments[0].text
    assert "{{<" not in read.segments[0].text and "aliases:" not in read.segments[0].text


@pytest.mark.parametrize(
    "path", ["../escape.md", "/absolute.md", "a/../escape.md", "C:/escape.md", "a\\..\\escape.md"]
)
def test_archive_paths_cannot_escape_their_collection(path):
    with pytest.raises(ValueError, match="path"):
        unpack(archive({path: "no"}))


def test_conflicting_duplicates_and_yaml_aliases_are_refused():
    with pytest.raises(ValueError, match="Different files"):
        inspect(archive({"a.md": "first", "copy.zip": archive({"a.md": "different"})}))
    with pytest.raises(ValueError, match="aliases"):
        inspect(archive({"a.md": "---\ntitle: &a [one]\naliases: *a\n---\ntext"}))


def cases():
    return {
        "synthetic_cases.csv": csv_file(
            [
                {
                    "Case__r.CaseNumber": "1",
                    "Case__r.Subject": "Enrollment issue",
                    "Case__r.Description__c": "<p>Cannot enroll.</p>",
                    "Case__r.Category__c": "Enrollment",
                    "Hours": "2.5",
                }
            ]
        ),
        "synthetic_comments.csv": csv_file(
            [
                {
                    "Id": "2",
                    "Case__r.CaseNumber": "1",
                    "CreatedDate": "2026-01-02T00:00:00Z",
                    "CommentBody__c": "Confirmed recovery.",
                    "IsCaseDescription__c": "False",
                },
                {
                    "Id": "0",
                    "Case__r.CaseNumber": "1",
                    "CreatedDate": "2026-01-01T00:00:00Z",
                    "CommentBody__c": "<b>[Description]</b><br><p>Cannot enroll.</p>",
                    "IsCaseDescription__c": "True",
                },
                {
                    "Id": "1",
                    "Case__r.CaseNumber": "1",
                    "CreatedDate": "2026-01-01T01:00:00Z",
                    "CommentBody__c": "Proposed a test.",
                    "IsCaseDescription__c": "False",
                },
            ]
        ),
        "synthetic_summary.csv": csv_file([{"CaseNumber": "1", "SourceRecordId": "device-123"}]),
    }


def test_case_exports_join_by_id_keep_chronology_and_original_row_locations():
    bundle = inspect(archive(cases()))
    assert len(bundle.units) == 1 and len(bundle.tables) == 3
    [unit] = bundle.units
    assert unit.media_type == CASE_MEDIA and unit.metadata["synthetic"]
    assert unit.metadata["source_record_id"] == "device-123"
    read = read_bundle_document(unit.media_type, unit.data)
    text = "\n".join(s.text for s in read.segments)
    assert text.index("Proposed a test") < text.index("Confirmed recovery")
    assert text.count("Cannot enroll") == 1
    assert any(
        loc.path == "synthetic_comments.csv" and loc.row == 3
        for loc in read.segments[0].source_locations
    )
    assert all(loc.source_sha256 for segment in read.segments for loc in segment.source_locations)


def test_orphan_comments_do_not_silently_disappear():
    files = cases()
    files["synthetic_comments.csv"] = files["synthetic_comments.csv"].replace(",1,", ",unknown,")
    with pytest.raises(ValueError, match="outside"):
        inspect(archive(files))


def test_openapi_is_read_as_operations_and_schemas_without_fetching_refs():
    unit = inspect(
        archive(
            {
                "dev/product/api.yml": (
                    'openapi: 3.0.0\ninfo: {title: Device API, version: "2"}\n'
                    "paths:\n  /devices:\n    get:\n      summary: List devices\n"
                    "components:\n  schemas:\n    Device:\n"
                    "      $ref: https://never-fetch.example/model\n"
                )
            }
        )
    ).units[0]
    assert unit.metadata["document_type"] == "api_spec"
    text = "\n".join(s.text for s in read_bundle_document(unit.media_type, unit.data).segments)
    assert "List devices" in text and "https://never-fetch.example/model" in text


def test_conflicting_definitions_are_grouped_with_scoped_products_and_evidence():
    now = datetime.now(UTC)

    def entry(id, product, meaning, synthetic=False):
        doc = Document(
            id=id,
            project_id="p",
            name="profile.md",
            media_type="text/markdown",
            uploaded_by="u",
            uploaded_at=now,
            source=DocumentSource(
                collection_id="c",
                import_id="i",
                path=f"{product}/profile.md",
                product=product,
                synthetic=synthetic,
            ),
        )
        analysis = DocumentAnalysis(
            project_id="p",
            document_id=id,
            version=1,
            created_at=now,
            model="test",
            prompt_version="test",
            statements=[
                DocumentStatement(
                    id="s",
                    kind="definition",
                    term="Profile",
                    text=meaning,
                    evidence=Evidence(segment=0, start=0, end=1, quote="x"),
                )
            ],
        )
        return doc, analysis

    groups = proposal_groups(
        [
            entry("1", "enrollment", "Enrollment configuration"),
            entry("2", "enrollment", "Another definition"),
            entry("3", "configure", "Customization configuration"),
            entry("4", "synthetic", "Unverified", True),
        ]
    )
    assert len(groups) == 2
    group = next(g for g in groups if g["product"] == "enrollment")
    assert group["conflict"] and len(group["alternatives"]) == 2
    assert {ref for a in group["alternatives"] for ref in a["evidence"]} == {
        "document:1#segment-0",
        "document:2#segment-0",
    }


def test_structured_case_metrics_use_rows_and_do_not_treat_missing_numbers_as_zero():
    from core.documents.bundle_tables import aggregate_rows

    rows = [
        {"Product": "A", "Hours": "2"},
        {"Product": "A", "Hours": "4"},
        {"Product": "A", "Hours": ""},
    ]
    _fields, result = aggregate_rows(["Product", "Hours"], rows, "Product", "average", "Hours")
    assert result == [{"Product": "A", "average(Hours)": "3", "numeric_rows": 2}]
    assert aggregate_rows(["Product", "Hours"], rows, "Product", "count", "")[1] == [
        {"Product": "A", "count": 3}
    ]
    with pytest.raises(ValueError, match="non-numeric"):
        aggregate_rows(["Product", "Hours"], rows, "", "average", "Product")


def test_template_tab_names_remain_conditions_for_their_content():
    read = read_bundle_document(
        "text/markdown",
        (
            b'# Auth\n{{< tab tab-name="OAuth 2.0" >}}Use client credentials.{{< /tab >}}\n'
            b'{{< tab tab-name="Legacy authentication" >}}Use an old key.{{< /tab >}}'
        ),
    )
    text = "\n".join(s.text for s in read.segments)
    assert (
        text.index("OAuth 2.0")
        < text.index("Use client credentials")
        < text.index("Legacy authentication")
        < text.index("Use an old key")
    )


def test_scoped_names_do_not_collapse_long_names_or_cross_batch_relations():
    from core.documents.collection_knowledge import scoped_name, scoped_parts
    from core.documents.extract import Validated
    from core.documents.model import ClassProposal, RelationProposal

    assert scoped_name("product", "a" * 40 + "x") != scoped_name("product", "a" * 40 + "y")
    evidence = Evidence(segment=0, start=0, end=1, quote="x")
    empty = Validated(
        summary="",
        entities=[],
        relations=[],
        statements=[],
        class_proposals=[],
        relation_proposals=[],
        rejected=[],
    )
    first = empty.model_copy(
        update={
            "class_proposals": [ClassProposal(name="profile", label="Profile", evidence=[evidence])]
        }
    )
    second = empty.model_copy(
        update={
            "relation_proposals": [
                RelationProposal(
                    name="enrolls",
                    label="Enrolls",
                    domain="profile",
                    range="device",
                    evidence=[evidence],
                )
            ]
        }
    )
    doc = Document(
        id="d",
        project_id="p",
        name="a.md",
        media_type="text/markdown",
        uploaded_by="u",
        uploaded_at=datetime.now(UTC),
        source=DocumentSource(collection_id="c", import_id="i", path="a.md", product="product"),
    )
    a, b = scoped_parts([first, second], doc)
    assert b.relation_proposals[0].domain == a.class_proposals[0].name
    assert b.relation_proposals[0].range == "device"


def test_metadata_only_api_pages_and_many_headings_are_read_without_inventing_body():
    page = (
        b"---\ntitle: API reference\napiReference: ../assets/api.yml\n"
        b"description: REST specification.\naliases:\n -\n---\n"
    )
    bundle = inspect(archive({"dev/api.md": page, "empty.md": ""}))
    assert bundle.units[0].metadata["aliases"] == []
    assert any(item["reason"] == "empty_document" for item in bundle.skipped)
    metadata = read_bundle_document("text/markdown", page)
    assert "../assets/api.yml" in metadata.segments[0].text
    assert metadata.segments[0].document_context["source_format"] == "metadata_only"
    content = "\n\n".join(f"## Policy {i}\nUnique condition {i}." for i in range(900))
    packed = read_bundle_document("text/markdown", content.encode())
    assert len(packed.segments) < 300
    assert all(len(s.text) <= 6000 for s in packed.segments)
    text = "\n\n".join(s.text for s in packed.segments)
    for i in range(900):
        assert f"Unique condition {i}." in text
