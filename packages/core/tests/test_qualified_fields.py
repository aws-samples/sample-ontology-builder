from core.documents.model import GeneratedSpan, Segment
from core.documents.prepare import Prepared, prepare
from core.source_context.model import Material, MaterialRef
from core.source_context.qualified_fields import with_qualified_fields


def test_only_separate_native_headings_supply_column_evidence():
    words = (
        "    Prose mentions rates.value: reference\n"
        "~~~\norders.duplicate: in a code example\n~~~\n"
        "Orders.Value: Full name: 'Charged amount'. Includes tax.\n"
        "Orders.Value: Full name: 'Charged amount'. Includes tax.\n"
        "Other.Value: a generated reading"
    )
    tail = words.index("Other.Value")
    segments = [
        Segment(
            index=5,
            kind="section",
            text=words,
            generated=[GeneratedSpan(start=tail, end=len(words))],
        ),
        Segment(index=6, kind="section", text="Wrong.value: an OCR reading", origin="vision"),
    ]
    result = with_qualified_fields(
        Material(ref=MaterialRef(document_id="dictionary", analysis_version=2, purpose="guide")),
        Prepared(segments=segments, section_text=words),
    )
    [item] = result.claims
    assert (
        item.citation.segment == 5
        and item.citation.document_id == "dictionary"
        and item.citation.analysis_version == 2
    )
    assert (
        item.citation.quote
        == words[item.citation.start : item.citation.end]
        == "Orders.Value: Full name: 'Charged amount'. Includes tax."
    )
    assert (
        item.physical_name == "Value"
        and item.path == ["k:Value"]
        and item.synonyms == ["Charged amount"]
    )
    assert result.collections[0].name == "Orders"


def test_conflicting_document_descriptions_remain_unapplied_and_preserve_the_captured_comment():
    from datetime import UTC, datetime

    from core.source_context.bind import accept, bind
    from core.source_context.model import Dataset, Revision
    from core.source_context.project import interpreted_catalog
    from core.sources.catalog import Catalog, Column, Table
    from core.sources.json_lineage import physical_catalog

    table = Table(
        database="work",
        name="events",
        columns=[Column(name="value", type="double", description="Warehouse definition")],
    )
    catalog = Catalog(databases=["work"], tables=[table], captured_at=datetime.now(UTC))
    datasets = [
        Dataset(
            id="upload",
            source_id="source",
            file_name="events.csv",
            root_table=table.qualified_name,
            tables=[table.qualified_name],
        )
    ]
    materials = [
        with_qualified_fields(
            Material(ref=MaterialRef(document_id=doc, purpose="guide", analysis_version=1)),
            prepare("fields.txt", "text/plain", ("events.value: " + meaning).encode()),
        )
        for doc, meaning in (
            ("guide-a", "Pulse width in seconds"),
            ("guide-b", "Delay in milliseconds"),
        )
    ]

    def revision(selected):
        context = bind("source", "capture", selected, datasets, [physical_catalog(table)])
        return Revision(
            id="revision",
            project_id="project",
            source_id="source",
            created_by="editor",
            created_at=datetime.now(UTC),
            context=context,
        )

    conflicting = revision(materials)
    assert [b.status for b in conflicting.context.bindings] == ["conflict", "conflict"]
    assert (
        interpreted_catalog(catalog, conflicting).tables[0].columns[0].description
        == "Warehouse definition"
    )
    one = revision(materials[:1])
    [exact] = one.context.bindings
    one.context = accept(one.context, [exact.id])
    enriched = interpreted_catalog(catalog, one).tables[0].columns[0].description
    assert "Warehouse definition" in enriched and "Pulse width in seconds" in enriched
    assert catalog.tables[0].columns[0].description == "Warehouse definition"


def test_a_fenced_or_split_long_example_cannot_become_a_source_declaration():
    from core.documents.prepare import MAX_SECTION_CHARS

    # Long paragraph splitting can create a segment that starts inside a physical line.
    fence = chr(96) * 3
    text = (
        "# Rates\n\n"
        + fence
        + "sql\n\n"
        + "x" * MAX_SECTION_CHARS
        + "\n\n"
        + "History.hidden: example in another segment\n"
        + fence
        + "\n\n"
        + "y" * MAX_SECTION_CHARS
        + "History.fragment: continuation of the same line\n\n"
        + "History.amount: Real observation in kWh"
    )
    prepared = prepare("fields.md", "text/markdown", text.encode())
    assert len(prepared.segments) > 3
    assert any(s.text.startswith("History.fragment:") for s in prepared.segments)
    result = with_qualified_fields(
        Material(ref=MaterialRef(document_id="fields", purpose="glossary", analysis_version=2)),
        prepared,
    )
    [field] = result.claims
    assert field.physical_name == "amount"
    c = field.citation
    assert (
        prepared.segments[c.segment].text[c.start : c.end]
        == "History.amount: Real observation in kWh"
    )


def test_a_physical_heading_never_labels_a_similarly_named_table():
    from core.source_context.bind import bind_matched
    from core.source_context.model import CollectionChoice, Dataset
    from core.sources.catalog import Column, Table
    from core.sources.json_lineage import physical_catalog

    cols = ["rate", "hours", "cycles", "value"]
    words = "\n".join("Billing." + col + ": Meaning on Billing only." for col in cols)
    mat = with_qualified_fields(
        Material(ref=MaterialRef(document_id="dict", purpose="glossary", analysis_version=1)),
        prepare("guide.txt", "text/plain", words.encode()),
    )
    tables = [
        Table(database="example", name=label, columns=[Column(name=c, type="double") for c in cols])
        for label in ("audit_billing", "billing_events", "billing")
    ]
    files = [
        Dataset(
            id=t.name,
            source_id="s",
            file_name="original.csv",
            root_table=t.qualified_name,
            tables=[t.qualified_name],
        )
        for t in tables
    ]
    origins = [physical_catalog(t) for t in tables]
    bound, matches = bind_matched("s", "capture", [mat], files, origins)
    assert [m.basis for m in matches] == ["none", "none", "auto"]
    assert {t.table for b in bound.bindings for t in b.targets} == {"example.billing"}

    chosen = [CollectionChoice(dataset="audit_billing", collection=mat.collections[0].id)]
    forced, _ = bind_matched("s", "capture", [mat], files, origins, chosen)
    assert all(t.table == "example.billing" for b in forced.bindings for t in b.targets)
    assert sum(b.status == "unavailable" for b in forced.bindings) == len(cols)


def test_a_long_structured_column_dictionary_keeps_its_complete_native_citation():
    import json

    word = "Observed while the device is running. " * 10
    full = json.dumps({"fields_meaning": {f"reading{i}": word for i in range(4)}})
    note = "Table.note: " + "A" * 1200
    broken = "Table.broken: " + full[:-1]
    prepared = prepare(
        "guide.txt", "text/plain", f"Table.properties: {full}\n{note}\n{broken}".encode()
    )
    result = with_qualified_fields(
        Material(ref=MaterialRef(document_id="fields", purpose="guide", analysis_version=2)),
        prepared,
    )
    [item] = result.claims
    assert item.description == full
    cite = item.citation
    assert (
        prepared.segments[cite.segment].text[cite.start : cite.end] == f"Table.properties: {full}"
    )
