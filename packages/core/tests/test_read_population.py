from datetime import UTC, datetime

import pytest

from core.knowledge.model import ColumnKnowledge, JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query.read import Read, answer_read, read_population

ROOT, CHILD = "dw.devices", "dw.uploads"
CHILD_SQL = (
    "SELECT d.id, u.status FROM dw.uploads u LEFT JOIN dw.devices d ON u.device_id=d.id "
    "WHERE d.serial LIKE 'SYNTHETIC-%'"
)
ROOT_SQL = (
    "SELECT d.id, u.status FROM dw.devices d LEFT JOIN dw.uploads u ON u.device_id=d.id "
    "WHERE d.serial LIKE 'SYNTHETIC-%'"
)


def known(version=1):
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=version,
        created_at=datetime(2026, 11, 1, tzinfo=UTC),
        analysis_runs=[],
        joins=[
            JoinKnowledge(
                id="upload-device",
                child_table=CHILD,
                parent_table=ROOT,
                pairs=[("device_id", "id")],
                cardinality="N:1",
                inner_safe=True,
            )
        ],
        code_domains=[],
        concepts=[],
        metrics=[],
        tables=[
            TableKnowledge(
                id=ROOT,
                source_id="s",
                database="dw",
                name="devices",
                label="Device ledger",
                columns=[ColumnKnowledge(name=n, type="string") for n in ("id", "serial")],
            ),
            TableKnowledge(
                id=CHILD,
                source_id="s",
                database="dw",
                name="uploads",
                label="Upload history",
                columns=[ColumnKnowledge(name=n, type="string") for n in ("device_id", "status")],
            ),
        ],
    )
    snapshot._source_context = {
        "tables": {ROOT: {"role": "records"}, CHILD: {"role": "array", "root_table": ROOT}}
    }
    return snapshot


def test_new_read_records_the_actual_related_record_population():
    read = answer_read(known(), CHILD_SQL, [])
    assert read is not None
    assert read.population.model_dump() == {
        "kind": "related_records_only",
        "rows_from": {"id": CHILD, "label": "Upload history"},
        "containing_records": {"id": ROOT, "label": "Device ledger"},
    }
    assert Read.model_validate_json(read.model_dump_json()).population == read.population


@pytest.mark.parametrize(
    "sql",
    [
        ROOT_SQL,
        "SELECT * FROM dw.uploads",
        "SELECT * FROM dw.uploads u RIGHT JOIN dw.devices d ON u.device_id=d.id",
        "SELECT * FROM dw.uploads u FULL JOIN dw.devices d ON u.device_id=d.id",
        "WITH u AS (SELECT * FROM dw.uploads) SELECT * FROM u",
        CHILD_SQL + " UNION ALL " + ROOT_SQL,
        "SELECT * FROM dw.uploads WHERE status='unfinished",
    ],
)
def test_no_fact_is_inferred_for_parent_preserving_complex_or_parent_unread_sql(sql):
    assert read_population(known(), sql) is None


def test_hidden_or_undeclared_parent_is_never_named():
    snapshot = known()
    snapshot.tables = [table for table in snapshot.tables if table.id != ROOT]
    assert read_population(snapshot, CHILD_SQL) is None
    snapshot = known()
    snapshot._source_context = None
    assert read_population(snapshot, CHILD_SQL) is None


def test_legacy_reads_without_population_remain_valid_and_unchanged():
    body = {"knowledge_version": 1, "tables": [{"id": ROOT, "label": "Device ledger"}]}
    read = Read.model_validate(body)
    assert read.population is None and "population" not in read.model_dump()


def lookup_known():
    from core.knowledge.model import Concept, ConceptBinding

    snapshot = known()
    snapshot.tables[1].columns.append(
        ColumnKnowledge(name="value", type="string", role="attribute")
    )
    snapshot.concepts = [
        Concept(
            name="opaque_identifier",
            label="Identifier",
            identifiers=[f"{CHILD}.value"],
            bindings=[
                ConceptBinding(
                    table=CHILD, columns=["value"], aligned=True, identity_scope="issuer-a"
                )
            ],
        )
    ]
    return snapshot


@pytest.mark.parametrize(
    "predicate,words",
    [
        ("h.value='TEST42a'", "Find TEST42a"),
        ("h.value IN ('TEST42a','TEST42b')", "Find TEST42a and TEST42b"),
        ("LOWER(CAST(h.value AS VARCHAR)) LIKE LOWER('TEST42%')", "Find TEST42…"),
    ],
)
def test_declared_identifier_lookup_is_a_required_filter_not_an_optional_child_gap(
    predicate, words
):
    sql = (
        "SELECT CAST(h.value AS VARCHAR), d.id FROM dw.uploads h "
        f"LEFT JOIN dw.devices d ON h.device_id=d.id WHERE {predicate}"
    )
    assert read_population(lookup_known(), sql, words) is None


@pytest.mark.parametrize(
    "fault",
    [
        "not-an-identifier",
        "no-domain",
        "not-declared",
        "status-code",
        "parent-key",
        "extra-child-field",
        "or",
        "not-stated",
        "containment",
        "left-out",
    ],
)
def test_identifier_exception_never_hides_optional_child_or_unproven_filters(fault):

    snapshot = lookup_known()
    predicate, fields, question = "h.value LIKE 'TEST42%'", "h.value, d.id", "Find TEST42…"
    if fault == "not-an-identifier":
        snapshot.concepts = []
    elif fault == "no-domain":
        snapshot.concepts[0].bindings[0].identity_scope = ""
    elif fault == "not-declared":
        snapshot.concepts[0].identifiers = []
    elif fault == "status-code":
        snapshot.tables[1].columns[-1].role = "code"
    elif fault == "parent-key":
        snapshot.tables[1].columns[0].role = "identifier"
        predicate, fields = "h.device_id='TEST42a'", "h.device_id, d.id"
        question = "Find TEST42a"
    elif fault == "extra-child-field":
        fields = "h.value, h.status, d.id"
    elif fault == "or":
        predicate += " OR d.serial='different'"
    elif fault == "not-stated":
        question = "Find OTHER99"
    elif fault == "left-out":
        predicate = "h.value NOT LIKE 'TEST42%'"
    else:
        predicate = "h.value LIKE '%TEST42%'"
    sql = (
        f"SELECT {fields} FROM dw.uploads h LEFT JOIN dw.devices d "
        f"ON h.device_id=d.id WHERE {predicate}"
    )
    assert read_population(snapshot, sql, question) is not None


def test_query_time_person_words_supply_the_same_identifier_evidence():
    from core.query.service_choice import asked_by_person

    snapshot = lookup_known()
    sql = (
        "SELECT h.value, d.id FROM dw.uploads h LEFT JOIN dw.devices d "
        "ON h.device_id=d.id WHERE h.value='TEST42a'"
    )
    with asked_by_person("Find TEST42a"):
        assert answer_read(snapshot, sql, []).population is None
    assert answer_read(snapshot, sql, []).population is not None


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT d.id,u.status FROM dw.uploads u CROSS JOIN dw.devices d",
        "SELECT d.id,u.status FROM dw.uploads u LEFT JOIN dw.devices d ON u.status=d.id",
        "SELECT d.id,u.status FROM dw.uploads u LEFT JOIN dw.devices d "
        "ON u.device_id=d.id OR u.status=d.serial",
        "SELECT d.id,u.status FROM dw.uploads u LEFT JOIN dw.devices d ON u.device_id=d.id "
        "LEFT JOIN dw.devices other ON u.status=other.id",
    ],
)
def test_merely_reading_a_root_table_does_not_prove_containing_record_coverage(sql):
    assert read_population(known(), sql) is None


def test_an_association_must_match_the_complete_stored_relationship():
    snapshot = known()
    snapshot.joins = []
    assert read_population(snapshot, CHILD_SQL) is None
    snapshot = known()
    snapshot.joins[0].pairs.append(("version", "version"))
    assert read_population(snapshot, CHILD_SQL) is None
    assert (
        read_population(known(), CHILD_SQL.replace("u.device_id=d.id", "d.id=u.device_id"))
        is not None
    )
