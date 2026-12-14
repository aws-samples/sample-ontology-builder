import json
from datetime import UTC, datetime

import pytest

from application.documents.collection_store import InMemoryCollectionRepository, VisibleDocuments
from application.documents.document_store import (
    InMemoryDocumentFiles,
    InMemoryDocumentRepository,
    original_key,
    save_segment,
)
from application.documents.field_dictionaries import FieldDictionaries, backfill, forget, publish
from application.documents.source_knowledge import SourceKnowledgeStore
from application.knowledge.expansion_store import InMemoryExpansionRepository
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository
from application.projects.access import Role
from application.projects.document_access import DocumentAccess
from application.projects.repository import InMemoryProjectRepository, Project
from application.questions.answer_scope import QuestionReads, batch_reads, within_scope
from application.tests.test_answer_scope import answered
from core.documents.model import Document, GeneratedSpan
from core.documents.prepare import prepare
from core.knowledge.json_columns import with_field_columns
from core.query import intent
from core.query.definitions_read import field_sources, read_with
from core.query.firewall import EVERYTHING, DataScope, visible
from core.source_context.field_descriptions import with_field_descriptions
from core.tests.test_json_field_descriptions import COLUMN, TABLE, known

NOW = datetime(2026, 1, 1, tzinfo=UTC)
PROJECT = "project"
SCOPE = DataScope(tables=frozenset({TABLE}))


@pytest.fixture
def resources():
    docs, files, records = (
        InMemoryDocumentRepository(),
        InMemoryDocumentFiles(),
        InMemoryExpansionRepository(),
    )
    projects = InMemoryProjectRepository()
    projects.create(Project(PROJECT, "Fields", "", NOW, NOW), "owner")
    projects.add_member(PROJECT, "viewer", Role.VIEWER)
    projects.set_scope(PROJECT, "viewer", SCOPE)
    access = DocumentAccess(projects, records)
    reader = FieldDictionaries(
        records, VisibleDocuments(docs, InMemoryCollectionRepository()), access
    )
    return docs, files, records, access, reader


def add(resources, word="Session event", *, id="guide", version=1, skip=False, generated=False):
    docs, files, records, _, _ = resources
    raw = (
        word
        if "\n" in word
        else f"registry.{COLUMN}: " + json.dumps({"fields_meaning": {"level": word}})
    )
    doc = Document(
        project_id=PROJECT,
        id=id,
        name=id + ".txt",
        media_type="text/plain",
        uploaded_by="owner",
        uploaded_at=NOW,
        status="analyzed",
        analysis_version=version,
    )
    files.write(original_key(doc), raw.encode(), doc.media_type)
    doc.file_version = files.stat(original_key(doc)).version
    docs.put(doc)
    segments = prepare(doc.name, doc.media_type, raw.encode()).segments
    doc.segments = len(segments)
    doc.content_version = version
    docs.put(doc)
    if generated:
        segments[0].generated = [GeneratedSpan(start=0, end=len(raw))]
    for segment in segments:
        save_segment(files, PROJECT, id, segment, version)
    if not skip:
        publish(records, files, doc, version, segments)
    return doc, raw


def read(resources, *, user="owner", scope=EVERYTHING, shot=None, revisions=(), edits=()):
    if shot is None:
        shot = known()
        shot.tables[0].columns[1].source_description = ""
    view = visible(shot, scope)
    ordinary = resources[4](shot, view, user, scope)
    view = with_field_descriptions(view, revisions, edits, ordinary=ordinary)
    return view, {
        c["name"]: c
        for t in intent.catalog(with_field_columns(view))["tables"]
        if t["id"] == TABLE
        for c in t["columns"]
    }.get(COLUMN + ".level", {})


def test_ordinary_document_needs_no_tables_at_publish_and_respects_the_question_source_scope(
    resources,
):
    doc, words = add(resources)
    view, shown = read(resources)
    assert shown["description"] == "Session event"
    citation = f"document:guide#analysis-1/segment-0@0-{len(words)}"
    assert shown["source_document"] == citation
    assert citation in read_with(view, [], "average?", 'SELECT COUNT(*) FROM "db"."registry"')
    assert "description" not in read(resources, user="viewer", scope=SCOPE)[1]
    access = resources[3]
    access.set_grant(PROJECT, "owner", "document:guide", ["viewer"], "Source reader", None)
    assert "description" not in read(resources, user="viewer", scope=SCOPE)[1]
    hidden = DataScope(denied_columns=frozenset({TABLE + "." + COLUMN}))
    assert read(resources, user="viewer", scope=hidden)[1] == {}
    access.set_grant(PROJECT, "owner", "document:guide", [], "Retired", 1)
    assert "description" not in read(resources, user="viewer", scope=SCOPE)[1]
    records = resources[2]
    records.transact(
        PROJECT, {"SOURCE_BLOCK#guide": None}, {"SOURCE_BLOCK#guide": {"reason": "rejected"}}
    )
    assert "description" not in read(resources)[1]
    forget(records, doc)


def test_changed_publications_absent_editions_and_conflicting_docs_do_not_silently_win(resources):
    add(resources)
    # An unrelated draft has not published declarations. It cannot suppress an
    # existing field on a different active document.
    add(resources, "At dispatch", id="second", skip=True)
    assert read(resources)[1]["description"] == "Session event"
    two, _ = add(resources, "At dispatch", id="second")
    assert "description" not in read(resources)[1]
    resources[0].delete(PROJECT, two.id)
    assert read(resources)[1]["description"] == "Session event"
    add(resources, "At delivery", version=2, skip=True)
    assert "description" not in read(resources)[1]
    add(resources, "At delivery", version=2)
    assert read(resources)[1]["description"] == "At delivery"
    # An unrelated, higher-priority source is never reinterpreted from this heading.
    assert read(resources, shot=known())[1]["description"] == "Physical catalog"


def test_a_stored_answer_loses_its_numbers_and_source_words_when_edition_or_scope_changes(
    resources,
):
    add(resources)
    view, _ = read(resources)
    sources = field_sources(view)
    question = answered('SELECT COUNT(*) FROM "db"."registry"', document_definitions=sources)
    reads = QuestionReads(lambda name: name, lambda: field_sources(read(resources)[0]))
    assert within_scope(question, EVERYTHING, reads).answer is not None
    assert within_scope(question, SCOPE, reads).withheld == "source.access"
    add(resources, "Replaced", version=2)
    withheld = within_scope(question, EVERYTHING, reads)
    assert withheld.withheld == "source.access" and withheld.answer is None
    assert not withheld.parts and not withheld.error


def test_generated_code_or_fragment_is_not_an_original_field_declaration(resources):
    _, line = add(resources, generated=True)
    assert "description" not in read(resources)[1]
    add(resources, "~~~\n" + line + "\n~~~", version=2)
    assert "description" not in read(resources)[1]


def test_a_hidden_table_with_the_same_physical_name_blocks_a_scoped_dictionary_match(resources):
    add(resources)
    shot = known()
    t = shot.tables[0]
    t.columns[1].source_description = ""
    shot.tables.append(t.model_copy(update={"id": "private.registry", "source_id": "elsewhere"}))
    access = resources[3]
    access.set_grant(PROJECT, "owner", "document:guide", ["viewer"], "Granted", None)
    assert "description" not in read(resources, user="viewer", scope=SCOPE, shot=shot)[1]
    assert "description" not in read(resources, shot=shot)[1]


def test_large_dictionaries_and_many_unrelated_documents_do_not_hide_the_requested_parent(
    resources,
):
    lines = [
        f"elsewhere.c{i}: " + json.dumps({"fields_meaning": {"a": "ordinary field " * 25}})
        for i in range(100)
    ]
    lines.append(f"registry.{COLUMN}: " + json.dumps({"fields_meaning": {"level": "Session"}}))
    add(resources, "\n\n".join(lines))
    for i in range(25):
        add(resources, "notes.other: no structured definitions\n", id=f"unrelated-{i}")
    assert read(resources)[1]["description"] == "Session"


def test_a_publication_with_itself_as_the_only_conflicting_source_does_not_bind(resources):
    _, words = add(resources)
    add(resources, words + "\n" + words.replace("Session event", "After dispatch"), version=2)
    assert "description" not in read(resources)[1]


def test_preexisting_editions_are_indexed_once_and_resume_after_the_last_complete_document(
    resources,
):
    docs, files, records, _, reader = resources
    a, _ = add(resources, id="a", skip=True)
    b, _ = add(resources, id="b", skip=True)
    store = SourceKnowledgeStore(
        records, files, docs, reader.documents.collections, InMemoryKnowledgeRepository()
    )
    seconds = iter([100, 1])
    first = backfill(store, PROJECT, lambda: next(seconds))
    assert first == {"indexed": 1, "skipped": 0, "more": True, "after": a.id}
    second = backfill(store, PROJECT, after=first["after"])
    assert second == {"indexed": 1, "skipped": 0, "more": False, "after": b.id}
    assert read(resources)[1]["description"] == "Session event"
    assert backfill(store, PROJECT) == {"indexed": 0, "skipped": 2, "more": False, "after": b.id}


def test_empty_and_small_indexes_read_one_page_for_many_observed_parents(resources, monkeypatch):
    from application.documents.field_dictionaries import PREFIX

    records = resources[2]
    shot = known()
    parent = shot.tables[0].columns[1]
    parent.source_description = ""
    shot.tables[0].columns.extend(
        parent.model_copy(update={"name": f"json{i}"}) for i in range(120)
    )
    queried = []
    page = records.page

    def counted(project, prefix, limit=50, after=""):
        queried.append(prefix)
        return page(project, prefix, limit, after)

    monkeypatch.setattr(records, "page", counted)
    assert "description" not in read(resources, shot=shot)[1]
    assert queried == [PREFIX]
    add(resources)
    queried.clear()
    assert read(resources, shot=shot)[1]["description"] == "Session event"
    assert queried == [PREFIX]


def test_a_disagreement_on_the_second_page_of_a_parent_prefix_prevents_selection(resources):
    for i in range(100):
        add(resources, id=f"guide-{i:03d}")
    add(resources, "Competing definition", id="guide-100")
    assert "description" not in read(resources)[1]


def test_each_batch_reads_once_and_a_new_batch_can_see_a_changed_edition():
    calls = []

    def source():
        calls.append(1)
        return {"edition": str(len(calls))}

    names = QuestionReads(lambda name: name, source)
    first = batch_reads(names)
    assert first.field_sources() == first.field_sources() == {"edition": "1"}
    assert batch_reads(names).field_sources() == {"edition": "2"}


def name_snapshot():
    from core.knowledge.model import ColumnKnowledge

    snap = known()
    table = snap.tables[0]
    table.role = "dimension"
    table.grain = "one station"
    table.key_columns = ["id"]
    table.key_verified = True
    table.repeated_names = {"id": "title"}
    table.columns = [
        table.columns[0],
        ColumnKnowledge(name="title", type="string", label="Station name", role="attribute"),
    ]
    return snap


_STATION_KEY = "registry.id: Primary key identifying one station."
_STATION_TITLE = "registry.title: Display name for the station."


def test_a_declared_measured_reference_resolves_only_a_literal_display_request(resources):
    from core.knowledge.model import ColumnKnowledge, JoinKnowledge
    from core.query.asked_outputs import AskedOutput
    from core.query.assumed_words import unasked
    from core.query.definitions_read import field_sources
    from core.query.join_contract import JoinVerification, signature
    from core.query.requested_entity import entity_reply_words
    from core.query.spec import AssumedTerm, Condition, Dimension, QuerySpec

    snap = name_snapshot()
    target = snap.tables[0]
    key = target.key_columns[0]
    kind = target.columns[0].type
    fk = "station_ref"
    row = target.model_copy(
        update=dict(
            id="dw.sensor",
            name="sensor",
            grain="one sensor",
            repeated_names={},
            columns=[
                target.columns[0].model_copy(),
                ColumnKnowledge(name=fk, type=kind, role="identifier"),
            ],
        )
    )
    pairs = [(fk, key)]
    proof = JoinVerification(
        project_id=snap.project_id,
        source_id=row.source_id,
        signature=signature(pairs, []),
        measured_at=NOW,
        child_sampled=False,
        child_types={fk: kind},
        parent_types={key: kind},
    )
    edge = JoinKnowledge(
        id="station-of-sensor",
        child_table=row.id,
        parent_table=target.id,
        pairs=pairs,
        cardinality="N:1",
        inner_safe=False,
        parent_unique=True,
        verification=proof,
    )
    snap = snap.model_copy(update={"tables": [row, target], "joins": [edge]})
    text = "\n".join(
        (
            _STATION_KEY,
            _STATION_TITLE,
            "sensor.station_ref: FK referencing registry(id) "
            "linking this sensor to a specific station.",
        )
    )
    add(resources, text)
    words = "associated station"
    guessed = AssumedTerm.model_validate(
        dict(term=words, meaning="The sensor's station.", refers=[dict(table=row.id, column=fk)])
    )
    spec = QuerySpec(
        answerable=True,
        assumed_terms=[guessed],
        dimensions=[
            Dimension(table=row.id, column=key, label="Sensor ID"),
            Dimension(table=row.id, column=fk, label="Station"),
        ],
        outputs=[AskedOutput(asked=words, column="Station")],
    )
    view, _ = read(resources, shot=snap)
    assert len(field_sources(view)) == 3
    competing_column = row.columns[1].model_copy(update={"name": "return_station_ref"})
    other_pairs = [("return_station_ref", key)]
    other_edge = edge.model_copy(
        update={
            "id": "return-station",
            "pairs": other_pairs,
            "verification": proof.model_copy(
                update={
                    "signature": signature(other_pairs, []),
                    "child_types": {"return_station_ref": kind},
                }
            ),
        }
    )
    other_snapshot = snap.model_copy(
        update={
            "tables": [
                row.model_copy(update={"columns": [*row.columns, competing_column]}),
                target,
            ],
            "joins": [edge, other_edge],
        }
    )
    alternate, _ = read(resources, shot=other_snapshot)
    assert not alternate.table(row.id)._display_references
    with entity_reply_words(
        ["Show sensor ID, associated station and temperature."],
        question="Give the sensor readings.",
    ):
        assert unasked(view, spec, None) == []
        restricted, _ = read(
            resources, scope=DataScope(tables=frozenset({row.id, target.id})), shot=snap
        )
        assert unasked(restricted, spec, None) == [guessed]
        assert unasked(
            view,
            spec.model_copy(
                update={"filters": [Condition(table=row.id, column=fk, op="=", value="hidden")]}
            ),
            None,
        ) == [guessed]
        assert unasked(view, spec.model_copy(update={"dimensions": spec.dimensions[1:]}), None) == [
            guessed
        ]
        unverified, _ = read(
            resources,
            shot=snap.model_copy(
                update={"joins": [edge.model_copy(update={"verification": None})]}
            ),
        )
        assert unasked(unverified, spec, None) == [guessed]
    # A destination's active-row condition limits its matches. It still describes
    # a second possible role for an unspecified "associated station".
    active = ("active", "yes")
    guarded_parent = target.model_copy(
        update={"columns": [*target.columns, ColumnKnowledge(name="active", type="string")]}
    )
    guarded = other_edge.model_copy(
        update={
            "parent_conditions": [active],
            "verification": other_edge.verification.model_copy(
                update={"signature": signature(other_pairs, [active])}
            ),
        }
    )
    census = other_snapshot.model_copy(
        update={
            "tables": [other_snapshot.tables[0], guarded_parent],
            "joins": [edge, guarded],
        }
    )
    ambiguous, _ = read(resources, shot=census)
    with entity_reply_words([], question="Show sensor ID and associated station."):
        assert unasked(ambiguous, spec, None) == [guessed]
    with entity_reply_words([], question="Could the associated station filter change the result?"):
        assert unasked(view, spec, None) == [guessed]
    with entity_reply_words(
        ["Show sensor ID and associated station.", "Actually, omit the associated station."],
        question="Give the readings.",
    ):
        assert unasked(view, spec, None) == [guessed]
    with entity_reply_words(None, question="Show the associated station."):
        assert unasked(view, spec, None) == [guessed]
    add(resources, text.replace("registry(id)", "other_registry(id)"), id="conflict")
    conflicting, _ = read(resources, shot=snap)
    assert not conflicting.table(row.id)._display_references


def test_native_name_needs_its_own_requested_output_in_both_sql_paths(resources):
    from core.analysis.athena import QueryResult
    from core.query.answer import Answer
    from core.query.asked_outputs import AskedOutput
    from core.query.key_names import named_keys
    from core.query.plan import compile_plan
    from core.query.spec import Dimension, Measure, QuerySpec

    add(resources, _STATION_KEY + "\n" + _STATION_TITLE)
    view, _ = read(resources, shot=name_snapshot())
    station = AskedOutput(asked="associated station", column="Station")
    count = AskedOutput(asked="station count", column="Count")
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=TABLE, column="id", label="Station")],
        measures=[Measure(table=TABLE, aggregation="count", label="Count")],
    )
    table = view.table(TABLE)
    sql = 'SELECT r."id" AS "Station", COUNT(*) AS "Count" FROM '
    sql += f'"{table.database}"."{table.name}" AS r GROUP BY r."id"'
    answer = Answer(
        question="Which stations?",
        status="answered",
        engine="direct",
        knowledge_version=view.version,
        sql=sql,
        columns=["Station", "Count"],
        rows=[["a1", "2"], ["b2", "7"]],
    )
    reads = []

    def names(table_id, sql):
        reads.append((table_id, sql))
        return QueryResult(
            columns=["id", "title"], rows=[["a1", "Central"], ["b2", "Central"]], scanned_bytes=0
        )

    id_only = station.model_copy(update={"identifier": True, "asked": "station ID"})
    for outputs in (
        [count],
        [id_only, count],
        [station, id_only, count],
        [station.model_copy(update={"form": "list"}), count],
        [station.model_copy(update={"asked": " "}), count],
        [station, count],
    ):
        spec.outputs = outputs
        answer._outputs = tuple(outputs)
        wants_name = outputs == [station, count]
        assert ('"title"' in compile_plan(view, spec, question=answer.question).sql) == wants_name
        reads.clear()
        found = named_keys(view, answer, names)
        assert len(reads) == int(wants_name)
        assert found.rows == (
            [["a1", "Central", "2"], ["b2", "Central", "7"]] if wants_name else answer.rows
        )


def test_live_display_names_keep_both_citations_and_lose_them_when_access_changes(resources):
    from core.query.asked_outputs import AskedOutput
    from core.query.plan import compile_plan
    from core.query.spec import Dimension, Measure, QuerySpec

    snap = name_snapshot()
    add(resources, _STATION_KEY + "\n" + _STATION_TITLE)
    view, _ = read(resources, shot=snap)
    assert snap.tables[0].names == {}
    assert view.tables[0].names == {"id": "title"}
    proofs = field_sources(view)
    assert len(proofs) == 2 and all(k.startswith("document:guide#analysis-1/") for k in proofs)
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=TABLE, column="id", label="Station")],
        measures=[Measure(table=TABLE, aggregation="count", label="Count")],
        outputs=[AskedOutput(asked="station", column="Station")],
    )
    assert '"title"' in compile_plan(view, spec, question="Count by station").sql
    spec.outputs = [
        AskedOutput(asked="station ID", column="Station", identifier=True),
        AskedOutput(asked="count", column="Count"),
    ]
    assert '"title"' not in compile_plan(view, spec, question="Give station ID and count only").sql
    spec.outputs = []
    assert '"title"' not in compile_plan(view, spec, question="IDs").sql
    for scope in [SCOPE, DataScope(denied_columns=frozenset({f"{TABLE}.title"}))]:
        limited = visible(view, scope)
        assert limited.tables[0].names == {} and limited.tables[0].repeated_names == {}
        assert field_sources(limited) == {}
    assert not read(resources, user="viewer", scope=SCOPE, shot=snap)[0].tables[0].names
    stored = answered('SELECT COUNT(*) FROM "db"."registry"', document_definitions=proofs)
    names = QuestionReads(lambda name: name, lambda: field_sources(read(resources, shot=snap)[0]))
    assert within_scope(stored, EVERYTHING, names).answer is not None
    add(resources, _STATION_KEY + "\nregistry.title: A station status code.", version=2)
    assert not read(resources, shot=snap)[0].tables[0].names
    assert within_scope(stored, EVERYTHING, names).withheld == "source.access"


@pytest.mark.parametrize(
    "words",
    [
        "Name for the station category.",
        "A status label.",
        "Contains an example name for the station.",
        "Not a name for the station.",
        "Primary key of the status.",
        "Name for the responsible company.",
        "Name for the station if it is active.",
        "Name for the station, except archived rows.",
    ],
)
def test_an_attribute_or_qualified_statement_is_not_an_entity_title(resources, words):
    add(resources, _STATION_KEY + "\nregistry.title: " + words)
    assert not read(resources, shot=name_snapshot())[0].tables[0].names


@pytest.mark.parametrize(
    "modification",
    [
        "unverified",
        "key-changed",
        "temporal",
        "composite",
        "no-name-of",
        "declined",
        "pinned-source",
        "editor",
        "hidden",
        "code",
        "blocked",
        "incomplete",
        "other-doc",
        "duplicate-physical",
        "different-role",
    ],
)
def test_name_requires_confirmed_key_role_and_current_unique_source(resources, modification):
    from core.knowledge.model import ColumnKnowledge

    snap = name_snapshot()
    t = snap.tables[0]
    add(resources, _STATION_KEY + "\n" + _STATION_TITLE)
    edits = []
    if modification == "unverified":
        t.key_verified = False
    elif modification == "key-changed":
        t.unverified = {"key": "count unavailable"}
    elif modification == "temporal":
        t.temporal_partition_keys = ["asof"]
    elif modification == "composite":
        t.key_columns.append("revision")
    elif modification == "no-name-of":
        t.repeated_names = {}
    elif modification == "declined":
        t.counted_not_unique = [["id"]]
    elif modification == "pinned-source":
        snap.source_context[t.source_id] = "explicit"
    elif modification == "editor":
        edits = [
            {
                "kind": "column.update",
                "table": t.id,
                "column": "title",
                "description": "Other purpose",
            }
        ]
    elif modification == "hidden":
        t.columns = t.columns[:1]
    elif modification == "code":
        t.columns[1].role = "code"
    elif modification == "different-role":
        t.columns[1].label = "Provider name"
    elif modification == "blocked":
        resources[2].transact(
            PROJECT, {"SOURCE_BLOCK#guide": None}, {"SOURCE_BLOCK#guide": {"reason": "blocked"}}
        )
    elif modification == "incomplete":
        add(resources, _STATION_KEY + "\nregistry.title: Station class.", id="conflict", skip=True)
    elif modification == "other-doc":
        add(resources, "registry.title: An assigned category.\n", id="conflict")
    elif modification == "duplicate-physical":
        t.columns.append(
            ColumnKnowledge(name="TITLE", type="string", label="Station name", role="attribute")
        )
    assert not read(resources, shot=snap, edits=edits)[0].tables[0].names


def test_missing_new_edition_receipt_backfills_without_replacing_existing_json_entries(resources):
    _, files, records, _, _ = resources
    doc, text = add(
        resources,
        _STATION_KEY
        + "\n"
        + _STATION_TITLE
        + '\nregistry.assigned_at: {"fields_meaning": {"level": "Cup"}}',
    )
    key = "DOCUMENT_FIELD_READING#guide"
    row = records.get(PROJECT, key)
    entry = dict(row.data["editions"]["1"])
    entry.pop("display_names")
    records.transact(PROJECT, {key: row.revision}, {key: {"editions": {"1": entry}}})
    assert not read(resources, shot=name_snapshot())[0].tables[0].names
    publish(records, files, doc, 1, prepare(doc.name, doc.media_type, text.encode()).segments)
    assert read(resources, shot=name_snapshot())[0].tables[0].names == {"id": "title"}
    assert read(resources)[1]["description"] == "Cup"
    forget(records, doc)
    assert not records.page(PROJECT, "DOCUMENT_FIELD_GLOSSARY#", 1)[0]
    assert not records.page(PROJECT, "DOCUMENT_FIELD_DICTIONARY#", 1)[0]


@pytest.mark.parametrize(
    ("grain", "key_words", "title_words", "localized_title"),
    [
        (
            "one lantern",
            "Primary key for the lantern.",
            "Display name printed on this lantern.",
            "Lantern display name",
        ),
        ("기기 한 대", "이 기기의 기본 키입니다.", "해당 기기의 표시 이름입니다.", "기기명"),
        ("写真1枚", "この写真の主キー。", "この写真のタイトルです。", "タイトル"),
    ],
)
def test_owner_statements_ground_labels_across_locales_and_revoke_on_replacement(
    resources, grain, key_words, title_words, localized_title
):
    snap = name_snapshot()
    snap.tables[0].grain = grain
    snap.tables[0].columns[1].label = localized_title
    words = f"registry.id: {key_words}\nregistry.title: {title_words}"
    add(resources, words)
    result = read(resources, shot=snap)[0]
    assert result.tables[0].names == {"id": "title"} and len(field_sources(result)) == 2
    add(resources, words.replace(title_words, "A measurement."), version=2)
    assert not read(resources, shot=snap)[0].tables[0].names


@pytest.mark.parametrize(
    ("grain", "source", "title"),
    [
        ("one lantern", "Name printed on the shipping address.", "Lantern name"),
        ("one lantern", "Display name printed on this lantern group.", "Lantern name"),
        ("one lantern", "Distance from the name printed on this lantern.", "Lantern name"),
        (
            "one lantern",
            "Display name printed on this lantern. This is not its own name.",
            "Lantern name",
        ),
        ("기기 한 대", "해당 기기의 보관자 이름이다.", "기기명"),
        ("기기 한 대", "해당 기기 그룹의 표시 이름이다.", "기기명"),
        ("기기 한 대", "해당 기기의 표시 이름이 아니다.", "기기명"),
        ("기기 한 대", "해당 기기의 측정값이다.", "기기명"),
        ("写真1枚", "この写真の分類の表示名。", "タイトル"),
        ("写真1枚", "この写真の保管担当者の名前。", "タイトル"),
        ("写真1枚", "この写真の表示名ではない。", "タイトル"),
        ("写真1枚", "この写真の露出測定値。", "タイトル"),
        (
            "one lantern",
            "Display name printed on this lantern. A label for the keeper.",
            "Lantern name",
        ),
        ("기기 한 대", "해당 기기의 표시 이름이다. 소유자의 별칭이다.", "기기명"),
        ("写真1枚", "この写真の表示名。担当者のための識別子。", "タイトル"),
    ],
)
def test_an_unrelated_name_does_not_bind_to_the_row_even_when_its_translated_label_agrees(
    resources, grain, source, title
):
    snap = name_snapshot()
    snap.tables[0].grain = grain
    snap.tables[0].columns[1].label = title
    add(resources, f"registry.id: Primary key of each row.\nregistry.title: {source}")
    assert not read(resources, shot=snap)[0].tables[0].names


def test_a_project_without_a_declaration_for_its_proposed_name_checks_only_the_hint(
    resources, monkeypatch
):
    from application.documents.field_dictionaries import _NAME_HINT

    add(
        resources,
        "registry.title: A distance.\nother.thing: Display name printed on this wheel.",
    )
    paged = []
    records = resources[2]
    original = records.page

    def record(project, prefix, *args):
        paged.append(prefix)
        return original(project, prefix, *args)

    monkeypatch.setattr(records, "page", record)
    monkeypatch.setattr(
        resources[0], "list", lambda *args, **kwargs: pytest.fail("read all documents")
    )
    assert not read(resources, shot=name_snapshot())[0].tables[0].names
    assert paged == [_NAME_HINT]


@pytest.mark.parametrize(
    ("grain", "key", "title", "field_label", "dimension", "words", "unrelated"),
    [
        (
            "one lantern",
            "Primary key for a lantern.",
            "Display name printed on this lantern.",
            "Lantern display name",
            "Associated lantern",
            "I'd like to see each lot's code, associated lantern and burn time, "
            "sorted by burn time.",
            "Show only the maker's address and burn time.",
        ),
        (
            "기기 한 대",
            "이 기기의 기본 키입니다.",
            "해당 기기의 표시 이름입니다.",
            "기기명",
            "관련 기기",
            "수량과 관련 기기를 보여 주세요.",
            "관련 기기는 제외하고 수량만 보여 주세요.",
        ),
        (
            "写真1枚",
            "この写真の主キー。",
            "この写真のタイトルです。",
            "タイトル",
            "関連写真",
            "枚数と関連写真を表示してください。",
            "関連写真以外の枚数だけを表示してください。",
        ),
    ],
)
def test_a_missing_output_can_be_named_by_its_own_explicit_reply(
    resources, grain, key, title, field_label, dimension, words, unrelated
):
    from core.query.asked_outputs import AskedOutput
    from core.query.plan import compile_plan
    from core.query.requested_entity import entity_reply_words
    from core.query.spec import Dimension, Measure, QuerySpec

    snap = name_snapshot()
    snap.tables[0].grain = grain
    snap.tables[0].columns[1].label = field_label
    add(resources, f"registry.id: {key}\nregistry.title: {title}")
    view, _ = read(resources, shot=snap)
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=TABLE, column="id", label=dimension)],
        measures=[Measure(table=TABLE, aggregation="count", label="Amount")],
        outputs=[AskedOutput(asked="amount", column="Amount")],
    )
    neutral = "Show details."
    for say, expected in [
        (words, True),
        (unrelated, False),
        ("Show the category name and the amount.", False),
        ("Show the receiving company or the person's name.", False),
        ("Show a count grouped by " + dimension, False),
        ("Show the amount only when " + dimension + " matches.", False),
        ("Show the count and " + dimension + " ID.", False),
        ("Show a comparison of A, " + dimension + " and B.", False),
        ("Here is an example. Show " + dimension + ".", False),
        ("Use the following words as an example:\nShow " + dimension + ".", False),
    ]:
        with entity_reply_words([say]):
            assert ('"title"' in compile_plan(view, spec, question=neutral).sql) == expected
    with entity_reply_words([words, "Show only the amount."]):
        assert '"title"' not in compile_plan(view, spec, question=neutral).sql
    assert '"title"' not in compile_plan(view, spec, question=neutral).sql
    # A generated agent or split question itself may look like a user's imperative.
    with entity_reply_words(None):
        assert '"title"' not in compile_plan(view, spec, question=words).sql
    with entity_reply_words([words]):
        spec.outputs.append(AskedOutput(asked="explicit key", column=dimension, identifier=True))
        assert '"title"' not in compile_plan(view, spec, question=neutral).sql
        spec.outputs.pop()
        spec.dimensions[0].label = "Company address"
        assert '"title"' not in compile_plan(view, spec, question="Show company address.").sql
        spec.dimensions[0].label = dimension
        spec.measures[0].label = dimension
        assert '"title"' not in compile_plan(view, spec, question=neutral).sql


@pytest.mark.parametrize(
    ("question", "replies", "permitted"),
    [
        ("Show the station.", [], True),
        ("Please show the station ID and count.", [], False),
        ("Show the station.", ["For the station, return only its ID."], False),
        ("Show the station.", ["Don't show station names."], False),
        ("Show the station.", ["Omit the station name.", "Also show the count."], False),
        ("Show the station.", ["Show station IDs only.", "Also show the station name."], True),
        ("Show only station ID and name.", [], True),
        ("Show the station.", ["Return the station ID instead of the station name."], False),
        ("Show the station.", ["I don't need the station's name, just its ID."], False),
        ("Show the station.", ["Don't include the name of the associated station."], False),
        ("Show the station.", ["Show the station ID and not the station name."], False),
        ("Show the station.", ["The station ID is sufficient. Leave the name out."], False),
        ("Show station ID and station name only.", [], True),
        ("Show the station.", ["Show the supplier ID only."], True),
        ("Show the station.", ["Only the supplier code.", "Also include the count."], True),
        ("Show station ID only.", ["Exclude supplier names."], False),
        ("I'd need to see the registration ID, station ID, accuracy and ratio.", [], False),
        ("Show the station.", ["Do not show station names. For example, give its ID."], False),
        ("Show the station.", ['For example, say "do not show station names".'], True),
        ("Show the station name.", None, False),
    ],
)
def test_a_users_output_constraint_precedes_the_writer_across_sql_paths(
    resources, question, replies, permitted
):
    from core.analysis.athena import QueryResult
    from core.query.answer import Answer
    from core.query.asked_outputs import AskedOutput
    from core.query.key_names import named_keys
    from core.query.plan import compile_plan
    from core.query.requested_entity import entity_reply_words
    from core.query.spec import Dimension, Measure, QuerySpec

    add(resources, _STATION_KEY + "\n" + _STATION_TITLE)
    view, _ = read(resources, shot=name_snapshot())
    output = AskedOutput(asked="associated station", column="Station")
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=TABLE, column="id", label="Station")],
        measures=[Measure(table=TABLE, aggregation="count", label="Count")],
        outputs=[output],
    )
    t = view.table(TABLE)
    sql = 'SELECT r."id" AS "Station", COUNT(*) AS "Count" FROM '
    sql += f'"{t.database}"."{t.name}" AS r GROUP BY r."id"'

    def lookup(table_id, statement):
        assert permitted
        return QueryResult(
            columns=["id", "name"], rows=[["a1", "Central"], ["a2", "Central"]], scanned_bytes=0
        )

    # These are writer-supplied display fields and query text. The caller anchors the actual
    # person's wording, so a rewritten query cannot change the person's restrictions.
    with entity_reply_words(replies, question=question):
        assert ('"title"' in compile_plan(view, spec, question="Inner query.").sql) == permitted
        for engine in ("direct", "ontop"):
            ans = Answer(
                question="Inner query.",
                status="answered",
                engine=engine,
                knowledge_version=view.version,
                sql=sql,
                columns=["Station", "Count"],
                rows=[["a1", "2"], ["a2", "7"]],
            )
            ans._outputs = (output,)
            shown = named_keys(view, ans, lookup)
            assert shown.rows == (
                [["a1", "Central", "2"], ["a2", "Central", "7"]] if permitted else ans.rows
            )


def test_additive_follow_up_carries_its_base_output_limit(resources):
    from core.query.asked_outputs import AskedOutput
    from core.query.plan import compile_plan
    from core.query.previous_answer import PreviousAnswer, following
    from core.query.requested_entity import entity_reply_words
    from core.query.spec import Dimension, Measure, QuerySpec

    add(resources, _STATION_KEY + "\n" + _STATION_TITLE)
    view, _ = read(resources, shot=name_snapshot())
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=TABLE, column="id", label="Station")],
        measures=[Measure(table=TABLE, aggregation="count", label="Count")],
        outputs=[AskedOutput(asked="associated station", column="Station")],
    )
    earlier = PreviousAnswer(
        question="Show the stations.",
        engine="queryspec",
        sql="SELECT 1",
        display_words=("Show the stations.", "Return only the station ID."),
    )
    with following(earlier), entity_reply_words([]):
        assert '"title"' not in compile_plan(view, spec, question="Also show the count.").sql
        assert '"title"' in compile_plan(view, spec, question="Also show the station name.").sql
        assert (
            '"title"' in compile_plan(view, spec, question="Which stations use this service?").sql
        )


@pytest.mark.parametrize(
    ("grain", "label", "declared", "question"),
    [
        (
            "역 한 곳",
            "역 이름",
            "registry.title: 해당 역의 표시 이름입니다.",
            "역 ID만 보여 주세요.",
        ),
        (
            "駅1箇所",
            "駅名",
            "registry.title: この駅の表示名です。",
            "駅のIDだけを表示してください。",
        ),
    ],
)
def test_localized_explicit_key_scope_preserves_the_two_original_ids(
    resources, grain, label, declared, question
):
    from core.query.asked_outputs import AskedOutput
    from core.query.plan import compile_plan
    from core.query.spec import Dimension, Measure, QuerySpec

    snap = name_snapshot()
    snap.tables[0].grain = grain
    snap.tables[0].columns[1].label = label
    add(resources, _STATION_KEY + "\n" + declared)
    view, _ = read(resources, shot=snap)
    assert view.tables[0].names == {"id": "title"}
    spec = QuerySpec(
        answerable=True,
        dimensions=[Dimension(table=TABLE, column="id", label="X")],
        measures=[Measure(table=TABLE, aggregation="count", label="N")],
        outputs=[AskedOutput(asked="X", column="X")],
    )
    assert '"title"' not in compile_plan(view, spec, question=question).sql
