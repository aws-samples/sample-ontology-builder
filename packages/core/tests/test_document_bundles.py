import csv
import io
import json
from datetime import UTC, datetime

import pytest

from core.documents.bundle import (
    INSPECT_BYTES,
    MAX_FILE_BYTES,
    TABLE_DOCUMENT_BYTES,
    Stored,
    digest,
    inspect,
    listing,
)
from core.documents.bundle_reading import METADATA_ONLY, read_bundle_document
from core.documents.bundle_tables import aggregate, row_grouping, table_rows
from core.documents.collection_knowledge import proposal_groups
from core.documents.model import (
    Document,
    DocumentAnalysis,
    DocumentSource,
    DocumentStatement,
    Evidence,
)


def csv_file(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def folder(files: dict[str, str | bytes]):
    """The uploaded files and what reads one, as the import's preparation gives them."""
    data = {p: b.encode() if isinstance(b, str) else b for p, b in files.items()}
    return [Stored(p, len(b), digest(b)) for p, b in data.items()], data.__getitem__


def grouping_of(data: bytes):
    columns, rows = table_rows(io.BytesIO(data))
    return row_grouping(columns, rows)


def test_a_listing_keeps_paths_as_structure_and_says_why_a_file_is_not_uploaded():
    picked = listing(
        [
            ("Docs/guide/setup.md", 10),
            ("Docs/guide/.DS_Store", 1),
            ("Docs/export.zip", 10),
            ("Docs/old.tar.gz", 10),
            ("Docs/video.pdf", MAX_FILE_BYTES + 1),
            ("Docs/notes.exe", 1),
            ("Docs/catalog.json", 1),
        ]
    )
    # The folder picked is no part of any path; nothing else is changed or read into.
    assert [f.path for f in picked.files] == ["catalog.json", "guide/setup.md"]
    assert {s["path"]: s["reason"] for s in picked.skipped} == {
        "export.zip": "archive",
        "old.tar.gz": "archive",
        "video.pdf": "too_large",
        "notes.exe": "unsupported",
        "guide/.DS_Store": "hidden",
    }
    assert listing([("a.pdf", MAX_FILE_BYTES)]).files[0].size == MAX_FILE_BYTES


@pytest.mark.parametrize(
    "path", ["../escape.md", "/absolute.md", "a/../escape.md", "C:/escape.md", "a\\..\\escape.md"]
)
def test_a_listed_path_cannot_escape_its_collection(path):
    with pytest.raises(ValueError, match="path"):
        listing([(path, 1)])


def test_a_listing_refuses_two_files_of_one_path_and_too_many_files():
    with pytest.raises(ValueError, match="same path"):
        listing([("a/b.md", 1), ("a/b.md", 2), ("c.md", 1)])
    with pytest.raises(ValueError, match="at most"):
        listing([(f"{i}.md", 1) for i in range(5001)])


def test_no_folder_name_means_anything_and_front_matter_is_the_document_s_own_metadata():
    stored, read = folder(
        {
            "admin/product/setup.md": "---\ntitle: Setup\nreviewed: 2026-01-02\n---\n# Setup\nText",
            "partner/x/notes.md": "# Notes\nText",
        }
    )
    bundle = inspect(stored, read)
    by_path = {u.path: u for u in bundle.units}
    setup = by_path["admin/product/setup.md"]
    assert setup.title == "Setup"
    assert setup.metadata == {"title": "Setup", "reviewed": "2026-01-02"}
    # A folder of any name is structure only: no audience, product or kind from it.
    assert by_path["partner/x/notes.md"].metadata == {}
    assert by_path["partner/x/notes.md"].title == "notes"
    assert {u.document_type for u in bundle.units} == {"document"}


def test_a_manifest_is_found_by_a_column_naming_the_folder_s_files_whatever_it_is_called():
    listed = csv_file(
        [
            {"Pfad": "guide/a.md", "Owner": "Team A", "Stage": "draft"},
            {"Pfad": "guide/b.md", "Owner": "Team B", "Stage": "final"},
        ]
    )
    as_json = json.dumps({"items": [{"doc": "./c.md", "label": "Third", "n": 3}]})
    stored, read = folder(
        {
            "guide/a.md": "# A\nText",
            "guide/b.md": "# B\nText",
            "c.md": "# C\nText",
            "lists/catalog.csv": listed,
            "catalog.json": as_json,
            "data.csv": csv_file([{"id": "1", "value": "x"}]),
        }
    )
    bundle = inspect(stored, read)
    assert sorted(bundle.manifests) == ["catalog.json", "lists/catalog.csv"]
    meta = {u.path: u.metadata for u in bundle.units}
    assert meta["guide/a.md"] == {"Owner": "Team A", "Stage": "draft"}
    assert meta["c.md"] == {"label": "Third", "n": "3"}
    # A table naming no file is no manifest: a table, and a document.
    assert "data.csv" in bundle.tables and "data.csv" in meta
    assert {"path": "lists/catalog.csv", "reason": "manifest"} in bundle.skipped
    assert all(isinstance(v, str) for m in meta.values() for v in m.values())


def test_a_column_naming_some_files_by_chance_is_not_a_manifest():
    rows = [{"name": "a.md", "note": "x"}] + [{"name": f"other {i}", "note": "y"} for i in range(5)]
    stored, read = folder({"a.md": "# A\nText", "people.csv": csv_file(rows)})
    bundle = inspect(stored, read)
    assert bundle.manifests == []
    assert {u.path for u in bundle.units} == {"a.md", "people.csv"}


def test_large_files_are_taken_by_their_type_never_read_whole():
    stored = [
        Stored("big.pdf", MAX_FILE_BYTES, "a" * 64),
        Stored("big.csv", INSPECT_BYTES + 1, "b" * 64),
        Stored("mid.csv", TABLE_DOCUMENT_BYTES + 1, "c" * 64),
        Stored("small.md", 9, digest(b"# A\nText.")),
    ]

    def read(path):
        assert path in {"small.md", "mid.csv"}, f"{path} was read whole"
        return b"# A\nText." if path == "small.md" else b"a,b\n1,2\n"

    bundle = inspect(stored, read)
    assert {u.path for u in bundle.units} == {"big.pdf", "small.md"}
    assert set(bundle.tables) == {"big.csv", "mid.csv"}
    assert {"path": "big.csv", "reason": "table_only"} in bundle.skipped


def test_rows_that_repeat_a_record_identifier_are_grouped_by_it_and_said_why():
    rows = []
    for record in range(10):
        for event in range(3):
            rows.append(
                {
                    "Ref": f"R-{1000 + record}",
                    "When": f"2026-01-{event + 1:02d}",
                    "Kind": ["open", "note", "close"][event],
                    "Qty": str(event + 1),
                    "Text": f"Event {event} of record {record}",
                }
            )
    data = csv_file(rows).encode()
    grouping = grouping_of(data)
    # Dates, a category of three values and small numbers repeat too, but are no record.
    assert (grouping.column, grouping.groups, grouping.smallest, grouping.largest) == (
        "Ref",
        10,
        3,
        3,
    )
    assert "grouped by 'Ref'" in grouping.metadata()["row_grouping"]
    reading = read_bundle_document("text/csv", data, "events/log.csv")
    text = "\n\n".join(s.text for s in reading.segments)
    assert (
        text.index("## Ref: R-1000")
        < text.index("Event 2 of record 0")
        < text.index("## Ref: R-1001")
    )
    locations = [loc for s in reading.segments for loc in s.source_locations]
    assert {(loc.path, loc.source_sha256) for loc in locations} == {
        ("events/log.csv", digest(data))
    }
    assert any(loc.row == 2 and loc.column == "Text" for loc in locations)


def test_rows_without_an_obvious_record_stand_alone_the_same_way_each_time():
    rows = [{"Id": str(i), "Status": ["a", "b"][i % 2], "Day": "2026-01-01"} for i in range(9)]
    data = csv_file(rows).encode()
    grouping = grouping_of(data)
    assert grouping.column == "" and "stands alone" in grouping.reason
    assert "## Row 2" in read_bundle_document("text/csv", data, "t.csv").segments[0].text
    # Two columns tied: the leftmost groups the rows, every time.
    tied = [{"A": f"x{i // 2}", "B": f"y{i // 2}"} for i in range(16)]
    assert grouping_of(csv_file(tied).encode()).column == "A"


def test_a_table_is_read_as_a_stream_in_either_encoding_and_a_ragged_one_is_refused():
    columns, rows = table_rows(io.BytesIO("제품,시간\nA,2\nB,3\n".encode("cp949")))
    assert columns == ["제품", "시간"] and list(rows) == [["A", "2"], ["B", "3"]]
    columns, rows = table_rows(io.BytesIO(b"a,b\n1,2,3\n"))
    with pytest.raises(ValueError, match="shape"):
        list(rows)
    with pytest.raises(ValueError, match="unique named columns"):
        table_rows(io.BytesIO(b"a,a\n1,2\n"))


def test_calculations_use_the_rows_as_written_and_never_take_a_blank_as_zero():
    rows = [["A", "2"], ["A", "4"], ["A", ""], ["B", "1"]]
    _fields, result = aggregate(["Group", "Hours"], iter(rows), "Group", "average", "Hours")
    assert result == [
        {"Group": "A", "average(Hours)": "3", "numeric_rows": 2},
        {"Group": "B", "average(Hours)": "1", "numeric_rows": 1},
    ]
    assert aggregate(["Group", "Hours"], iter(rows), "Group", "count", "")[1] == [
        {"Group": "A", "count": 3},
        {"Group": "B", "count": 1},
    ]
    assert aggregate(["Group", "Hours"], iter(rows), "", "max", "Hours")[1] == [
        {"max(Hours)": "4", "numeric_rows": 3}
    ]
    with pytest.raises(ValueError, match="non-numeric"):
        aggregate(["Group", "Hours"], iter(rows), "", "average", "Group")


def test_openapi_is_read_as_operations_and_schemas_without_fetching_refs():
    spec = (
        'openapi: 3.0.0\ninfo: {title: Device API, version: "2"}\n'
        "paths:\n  /devices:\n    get:\n      summary: List devices\n"
        "components:\n  schemas:\n    Device:\n"
        "      $ref: https://never-fetch.example/model\n"
    )
    stored, read = folder({"api.yml": spec, "settings.yaml": "a: 1\n"})
    bundle = inspect(stored, read)
    [unit] = bundle.units
    assert unit.document_type == "api_spec" and unit.title == "Device API"
    assert unit.metadata == {"api_version": "2"}
    assert {"path": "settings.yaml", "reason": "configuration"} in bundle.skipped
    text = "\n".join(s.text for s in read_bundle_document(unit.media_type, spec.encode()).segments)
    assert "List devices" in text and "https://never-fetch.example/model" in text


def test_a_page_of_front_matter_alone_is_read_as_that_metadata_said_once_not_partial():
    page = b"---\ntitle: API reference\nspec: ../assets/api.yml\ndescription: REST.\n---\n"
    stored, read = folder({"api.md": page, "empty.md": ""})
    bundle = inspect(stored, read)
    assert [u.path for u in bundle.units] == ["api.md"]
    assert {"path": "empty.md", "reason": "empty_document"} in bundle.skipped
    [segment] = read_bundle_document("text/markdown", page).segments
    assert "../assets/api.yml" in segment.text and "description: REST." in segment.text
    assert segment.document_context == {"source_format": METADATA_ONLY}
    assert segment.issues == []


def test_many_short_headings_are_packed_without_inventing_body():
    content = "\n\n".join(f"## Policy {i}\nUnique condition {i}." for i in range(900))
    packed = read_bundle_document("text/markdown", content.encode())
    assert len(packed.segments) < 300
    assert all(len(s.text) <= 6000 for s in packed.segments)
    text = "\n\n".join(s.text for s in packed.segments)
    for i in range(900):
        assert f"Unique condition {i}." in text


def test_conflicting_definitions_are_grouped_with_their_evidence_and_sources():
    now = datetime.now(UTC)

    def entry(id, path, meaning):
        doc = Document(
            id=id,
            project_id="p",
            name="profile.md",
            media_type="text/markdown",
            uploaded_by="u",
            uploaded_at=now,
            source=DocumentSource(collection_id="c", import_id="i", path=path),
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

    [group] = proposal_groups(
        [
            entry("1", "a/profile.md", "Enrollment configuration"),
            entry("2", "b/profile.md", "Another definition"),
            entry("3", "c/profile.md", "Enrollment configuration"),
        ]
    )
    assert group["conflict"] and len(group["alternatives"]) == 2
    assert "product" not in group
    first = next(a for a in group["alternatives"] if a["value"]["meaning"].startswith("Enroll"))
    assert [s["path"] for s in first["sources"]] == ["a/profile.md", "c/profile.md"]
    assert {ref for a in group["alternatives"] for ref in a["evidence"]} == {
        "document:1#analysis-1/segment-0",
        "document:2#analysis-1/segment-0",
        "document:3#analysis-1/segment-0",
    }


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

    assert scoped_name("c", "a" * 40 + "x") != scoped_name("c", "a" * 40 + "y")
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
        source=DocumentSource(collection_id="collection-1", import_id="i", path="a.md"),
    )
    a, b = scoped_parts([first, second], doc)
    assert b.relation_proposals[0].domain == a.class_proposals[0].name
    assert a.class_proposals[0].name.startswith("collection_1_")
    assert b.relation_proposals[0].range == "device"


def test_a_collection_markdown_file_is_read_as_a_standalone_one_its_pictures_kept_in_place():
    page = b"# Setup\nOpen the console.\n\n## Profiles\nSee ![the profile screen](img/p.png).\n"
    [segment] = read_bundle_document("text/markdown", page).segments
    # The standalone reading (core.documents.markdown), its two sections packed into one.
    assert segment.prepared_by.startswith("markdown-")
    assert "Open the console." in segment.text and "## Profiles" in segment.text
    [image] = segment.referenced_images
    assert image.src == "img/p.png"
    assert segment.text[image.start : image.end] == "![the profile screen](img/p.png)"
    assert segment.issues == []


def test_one_unreadable_table_or_spec_does_not_refuse_its_whole_bundle():
    stored, read = folder(
        {
            "guide.md": "# Guide\nText",
            "ragged.csv": "a,b\n1,2,3\n",
            "config.yaml": "a: &x 1\nb: *x\n",
        }
    )
    bundle = inspect(stored, read)
    assert {"path": "config.yaml", "reason": "unreadable_yaml"} in bundle.skipped
    assert {u.path for u in bundle.units} == {"guide.md", "ragged.csv"}
    reading = read_bundle_document("text/csv", b"a,b\n1,2,3\n", "ragged.csv")
    assert "1,2,3" in reading.segments[0].text
