from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from importlib import import_module

import duckdb
import pytest
from pydantic import ValidationError

from core.analysis.athena import QueryResult
from core.knowledge.identifiers import canonical_tables
from core.knowledge.model import (
    MODEL,
    ColumnKnowledge,
    JoinKnowledge,
    KnowledgeSnapshot,
    TableKnowledge,
)
from core.query import direct
from core.query.engines import Authored
from core.query.intent import tool_spec
from core.query.path import Path, PathAnswer
from core.query.plan import Unsupported, compile_plan
from core.query.record_source import (
    UNVERIFIED,
    PopulationUnverified,
    population_paths,
    population_payload,
    public_message,
    required_records,
    verify_population,
    verify_requested_population,
)
from core.query.spec import Dimension, QuerySpec, RecordSource, spec_hash

TODAY = date(2026, 11, 1)
GOOD = """SELECT p.id, u.status FROM dw.ledger p
LEFT JOIN dw.uploads u ON u.parent_id = p.id
WHERE p.serial_hash LIKE 'B2%' ORDER BY p.id"""
BAD = """SELECT p.id, u.status FROM dw.uploads u
LEFT JOIN dw.ledger p ON u.parent_id = p.id
WHERE p.serial_hash LIKE 'B2%' ORDER BY p.id"""


def knowledge():
    return KnowledgeSnapshot(
        project_id="project",
        version=1,
        created_at=datetime(2026, 11, 1, tzinfo=UTC),
        analysis_runs=[],
        joins=[
            JoinKnowledge(
                id="upload-ledger",
                child_table="dw.uploads",
                parent_table="dw.ledger",
                pairs=[("parent_id", "id")],
                cardinality="N:1",
                parent_unique=True,
                inner_safe=False,
            )
        ],
        code_domains=[],
        concepts=[],
        metrics=[],
        tables=[
            TableKnowledge(
                id="dw.ledger",
                source_id="s",
                database="dw",
                name="ledger",
                role="dimension",
                key_columns=["id"],
                key_verified=True,
                columns=[
                    ColumnKnowledge(name="id", type="string", role="identifier"),
                    ColumnKnowledge(name="serial_hash", type="string", role="attribute"),
                ],
            ),
            TableKnowledge(
                id="dw.uploads",
                source_id="s",
                database="dw",
                name="uploads",
                role="event",
                columns=[
                    ColumnKnowledge(name="parent_id", type="string", role="identifier"),
                    ColumnKnowledge(name="status", type="string", role="code"),
                ],
            ),
        ],
    )


def listing(population="dw.ledger", *, child=True, reversed_dimensions=False):
    dimensions = [Dimension(table="dw.ledger", column="id", label="Ledger ID")]
    if child:
        dimensions.append(Dimension(table="dw.uploads", column="status", label="Upload status"))
    if reversed_dimensions:
        dimensions.reverse()
    return QuerySpec(
        answerable=True, records_from=RecordSource(table=population), dimensions=dimensions
    )


@pytest.fixture
def store():
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        db.execute("CREATE TABLE dw.ledger(id VARCHAR, serial_hash VARCHAR)")
        db.execute("CREATE TABLE dw.uploads(parent_id VARCHAR, status VARCHAR)")
        db.execute("INSERT INTO dw.ledger VALUES ('has-upload','B2one'),('without-upload','B2two')")
        db.execute("INSERT INTO dw.uploads VALUES ('has-upload','APPROVED')")
        yield db


def test_new_author_requires_a_record_source_but_old_saved_specs_and_hashes_remain_compatible():
    legacy = {
        "answerable": True,
        "dimensions": [{"table": "dw.ledger", "column": "id", "label": "ID"}],
    }
    old = QuerySpec.model_validate(legacy)
    assert old.records_from is None
    assert spec_hash(old) == spec_hash(QuerySpec.model_validate({**legacy, "records_from": None}))
    with pytest.raises(ValidationError, match="records_from"):
        QuerySpec.model_validate(legacy, context=MODEL)
    fresh = QuerySpec.model_validate(
        {**legacy, "records_from": {"table": "dw.ledger"}}, context=MODEL
    )
    assert fresh.records_from.table == "dw.ledger"
    assert "records_from" in tool_spec()["toolSpec"]["inputSchema"]["json"]["required"]
    mapped = canonical_tables(fresh, {"dw.ledger": "table_" + "a" * 32})
    assert mapped.records_from.table == "table_" + "a" * 32


def test_explicit_ledger_population_keeps_a_record_without_any_upload(store):
    compiled = compile_plan(knowledge(), listing(child=False), today_is=TODAY)
    assert compiled.base_table == "dw.ledger"
    assert {row[0] for row in store.sql(compiled.sql).fetchall()} == {
        "has-upload",
        "without-upload",
    }


@pytest.mark.parametrize("reversed_dimensions", [False, True])
def test_parent_to_child_projection_is_explicitly_unsupported_instead_of_changing_population(
    reversed_dimensions,
):
    with pytest.raises(Unsupported) as refused:
        compile_plan(knowledge(), listing(reversed_dimensions=reversed_dimensions), today_is=TODAY)
    assert refused.value.code == "plan.unplanned"
    assert refused.value.params == {"field": "records_from"}


def test_legitimate_child_history_uses_the_declared_child_even_when_parent_id_is_first(store):
    compiled = compile_plan(knowledge(), listing("dw.uploads"), today_is=TODAY)
    assert compiled.base_table == "dw.uploads"
    assert store.sql(compiled.sql).fetchall() == [("has-upload", "APPROVED")]
    old = listing("dw.uploads", reversed_dimensions=True).model_copy(update={"records_from": None})
    old_compiled = compile_plan(knowledge(), old, today_is=TODAY)
    assert old_compiled.base_table == "dw.uploads"


def test_direct_guard_preserves_unmatched_parent_rows_and_rejects_the_child_driven_counterexample(
    store,
):
    known = knowledge()
    verify_population(known, GOOD, "dw.ledger")
    assert store.sql(GOOD).fetchall() == [("has-upload", "APPROVED"), ("without-upload", None)]
    with pytest.raises(PopulationUnverified):
        verify_population(known, BAD, "dw.ledger")
    with pytest.raises(PopulationUnverified):
        verify_population(
            known, GOOD.replace("p.serial_hash LIKE 'B2%'", "u.status = 'APPROVED'"), "dw.ledger"
        )
    store.execute("DELETE FROM dw.uploads")
    assert store.sql(GOOD).fetchall() == [("has-upload", None), ("without-upload", None)]


@pytest.mark.parametrize(
    "sql",
    [
        "WITH x AS (SELECT * FROM dw.ledger) SELECT * FROM x",
        "SELECT * FROM dw.ledger UNION SELECT * FROM dw.ledger",
        "SELECT COUNT(*) FROM dw.ledger",
        "SELECT p.id FROM dw.ledger p INNER JOIN dw.uploads u ON p.id=u.parent_id",
    ],
)
def test_complex_or_narrowing_shapes_are_unverified_not_assumed_correct(sql):
    with pytest.raises(PopulationUnverified):
        verify_population(knowledge(), sql, "dw.ledger")
    # Existing callers without a new contract retain their old execution rules.
    verify_requested_population(knowledge(), sql)


def test_fallback_skips_ontop_rejects_wrong_direct_sql_before_execution_and_keeps_contract(
    monkeypatch, store
):
    answer = import_module("core.query.answer")
    authored = []
    writes = []
    runs = []
    known = knowledge()

    class Engine:
        name = "offline"

        def author(self, request):
            authored.append(request)
            return Authored(listing(), {}, replayed=True)

    def write(question, snapshot, *args, **kwargs):
        writes.append(population_payload(snapshot))
        return direct.WrittenSql(answerable=True, sql=BAD if len(writes) == 1 else GOOD), {}

    def run(base, sql):
        runs.append((base, sql))
        result = store.sql(sql)
        return QueryResult(
            columns=result.columns, rows=[list(row) for row in result.fetchall()], scanned_bytes=0
        )

    monkeypatch.setattr(direct, "write_sql", write)

    def fallback(question, snapshot, periods):
        return direct.answer_directly(
            question,
            snapshot,
            client=None,
            model_id="offline",
            run_sql=run,
            today=TODAY,
            periods=periods,
        )

    result = answer._cascade(
        "List ledger records and their upload status",
        known,
        client=None,
        model_id="offline",
        engine=Engine(),
        run_sql=lambda *_: pytest.fail("Unsupported QuerySpec must not execute"),
        today=TODAY,
        later=[
            Path("ontop", lambda *_: pytest.fail("Ontop cannot carry this contract")),
            Path("direct", fallback),
        ],
        check=False,
    )
    assert result.status == "answered" and result.engine == "direct"
    assert result.rows == [["has-upload", "APPROVED"], ["without-upload", None]]
    assert len(authored) == 1 and len(writes) == 2 and len(runs) == 1
    assert all(payload["records_from"]["table"] == "dw.ledger" for payload in writes)
    assert population_payload(known) == {}


def test_cascade_rechecks_a_fallback_that_bypasses_the_direct_executor():
    answer = import_module("core.query.answer")

    class Engine:
        name = "offline"

        def author(self, request):
            return Authored(listing(), {}, replayed=True)

    result = answer._cascade(
        "List ledger records and their upload status",
        knowledge(),
        client=None,
        model_id="offline",
        engine=Engine(),
        run_sql=lambda *_: pytest.fail("Must not run"),
        today=TODAY,
        check=False,
        later=[
            Path(
                "direct",
                lambda *_: PathAnswer(
                    status="answered",
                    sql=BAD,
                    columns=["id", "status"],
                    rows=[["has-upload", "APPROVED"]],
                ),
            )
        ],
    )
    assert result.status != "answered"
    assert result.fallthrough[-1].code == UNVERIFIED
    # No path kept the population: a refusal said in plain words, not a failure to
    # retry (an order list with no catalogued join).
    assert result.status == "not_answerable" and result.refusal is not None
    assert result.refusal.code == UNVERIFIED and result.message == public_message()


def test_contract_context_is_isolated_per_request_and_reset_after_failure():
    known = knowledge()

    def read(question, snapshot, periods):
        return PathAnswer(
            status="failed", message=population_payload(snapshot)["records_from"]["table"]
        )

    first = population_paths([Path("direct", read)], known.project_id, "dw.ledger")[0]
    second = population_paths([Path("direct", read)], known.project_id, "dw.uploads")[0]
    with ThreadPoolExecutor(max_workers=2) as pool:
        values = [
            future.result().message
            for future in [
                pool.submit(first.run, "q", known, ()),
                pool.submit(second.run, "q", known, ()),
            ]
        ]
    assert values == ["dw.ledger", "dw.uploads"]
    assert population_payload(known) == {}
    with required_records("other-project", "dw.ledger"), pytest.raises(PopulationUnverified):
        population_payload(known)
    assert population_payload(known) == {}


def test_plain_distinct_grouping_and_caps_do_not_claim_complete_record_coverage():
    known = knowledge()
    verify_population(known, "SELECT DISTINCT id FROM dw.ledger LIMIT 1", "dw.ledger")
    verify_population(known, "SELECT id FROM dw.ledger GROUP BY id LIMIT 1", "dw.ledger")
    with pytest.raises(PopulationUnverified):
        verify_population(known, "SELECT id FROM dw.ledger; SELECT id FROM dw.ledger", "dw.ledger")


def test_host_checks_the_actual_plan_scan_instead_of_trusting_the_declared_metadata(monkeypatch):
    compiler = import_module("core.query.plan")
    other = compile_plan(knowledge(), listing("dw.uploads"), today_is=TODAY)
    monkeypatch.setattr(compiler, "plan_single", lambda _bound: other.plan)
    with pytest.raises(Unsupported) as refused:
        compiler.compile_plan(knowledge(), listing(child=False), today_is=TODAY)
    assert refused.value.params == {"field": "records_from"}


def test_a_new_author_omitting_population_cannot_escape_through_an_unverified_fallback():
    answer = import_module("core.query.answer")
    calls = []

    class Engine:
        name = "new-author"

        def author(self, request):
            calls.append(request)
            return Authored(listing().model_copy(update={"records_from": None}), {})

    result = answer._cascade(
        "List ledger records and their upload status",
        knowledge(),
        client=None,
        model_id="offline",
        engine=Engine(),
        run_sql=lambda *_: pytest.fail("Missing contract must not execute"),
        today=TODAY,
        later=[Path("direct", lambda *_: pytest.fail("No unanchored fallback"))],
    )
    assert len(calls) == 2
    assert result.status != "answered"
    assert result.fallthrough[-1].kind == "records.source_required"


def test_an_opaque_schema_does_not_infer_population_from_the_first_status_projection():
    parent_id = "table_" + "1" * 32
    history_id = "table_" + "2" * 32
    known = knowledge().model_copy(
        update={
            "tables": [
                knowledge()
                .tables[0]
                .model_copy(
                    update={"id": parent_id, "name": "r_92", "label": "Common device ledger"}
                ),
                knowledge()
                .tables[1]
                .model_copy(update={"id": history_id, "name": "x_47", "label": "Upload history"}),
            ],
            "joins": [
                knowledge()
                .joins[0]
                .model_copy(update={"child_table": history_id, "parent_table": parent_id})
            ],
        }
    )
    spec = QuerySpec(
        answerable=True,
        records_from=RecordSource(table=parent_id),
        dimensions=[
            Dimension(table=history_id, column="status", label="Upload status"),
            Dimension(table=parent_id, column="id", label="Device record"),
        ],
    )
    with pytest.raises(Unsupported):
        compile_plan(known, spec, today_is=TODAY)
    child_history = spec.model_copy(update={"records_from": RecordSource(table=history_id)})
    compiled = compile_plan(known, child_history, today_is=TODAY)
    assert compiled.base_table == history_id


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT p.id FROM dw.ledger p LEFT SEMI JOIN dw.uploads u ON p.id=u.parent_id",
        "SELECT p.id FROM dw.ledger p LEFT ANTI JOIN dw.uploads u ON p.id=u.parent_id",
        "SELECT p.id FROM dw.ledger p TABLESAMPLE BERNOULLI (10)",
        "SELECT p.id FROM dw.ledger p LEFT JOIN dw.uploads u ON p.id=u.parent_id "
        "WHERE (SELECT u.status)='APPROVED'",
    ],
)
def test_population_guard_rejects_sampling_semi_joins_and_scalar_filter_laundering(sql):
    with pytest.raises(PopulationUnverified):
        verify_population(knowledge(), sql, "dw.ledger")


def test_an_explicit_exists_filter_does_not_replace_the_declared_record_source():
    verify_population(
        knowledge(),
        "SELECT p.id FROM dw.ledger p WHERE EXISTS (SELECT 1 FROM dw.uploads u "
        "WHERE u.parent_id=p.id AND u.status='APPROVED')",
        "dw.ledger",
    )


@pytest.mark.parametrize("answerable", [True, 1, "true", "yes", "on"])
def test_coerced_missing_population_cannot_become_a_generic_intent_failure(answerable):
    from core.query.intent import IntentError, to_spec

    class Client:
        def converse(self, **request):
            return {
                "output": {
                    "message": {
                        "content": [
                            {
                                "toolUse": {
                                    "input": {
                                        "answerable": answerable,
                                        "dimensions": [
                                            {"table": "dw.ledger", "column": "id", "label": "ID"}
                                        ],
                                    }
                                }
                            }
                        ]
                    }
                }
            }

    with pytest.raises(IntentError) as failed:
        to_spec("List ledger records", knowledge(), Client(), "offline", TODAY)
    assert failed.value.code == "records.source_required"


def test_final_population_refusal_uses_plain_copy_while_retry_keeps_technical_instructions(
    monkeypatch,
):
    repairs = []

    def write(*args, **kwargs):
        repairs.append(kwargs.get("failed"))
        return direct.WrittenSql(answerable=True, sql=BAD), {}

    monkeypatch.setattr(direct, "write_sql", write)
    with required_records("project", "dw.ledger"):
        result = direct.answer_directly(
            "List ledger records",
            knowledge(),
            client=None,
            model_id="offline",
            run_sql=lambda *_: pytest.fail("Unsafe SQL must not execute"),
            today=TODAY,
        )
    assert result.failure_code == UNVERIFIED and result.status == "not_answerable"
    assert result.message == "요청한 기록 범위를 유지하는 조회를 확정하지 못했습니다."
    assert repairs[1] is not None and "FROM" in repairs[1][1]
    assert all(
        word not in result.message for word in ["FROM", "LEFT JOIN", "EXISTS", "records_from"]
    )


@pytest.mark.parametrize(
    "change",
    [
        {"dimensions": [{"table": None, "column": "id", "label": "ID"}]},
        {"filters": [{"table": "dw.ledger", "column": "id", "op": "???", "value": "x"}]},
        {"records_from": {"table": ""}},
        {"records_from": {"table": None}},
        {"records_from": {"unknown": "dw.ledger"}},
        {"records_from": "dw.ledger"},
    ],
)
def test_malformed_record_list_never_loses_its_contract_failure_class(change):
    from core.query.intent import IntentError, to_spec

    raw = {
        "answerable": True,
        "records_from": {"table": "dw.ledger"},
        "dimensions": [{"table": "dw.ledger", "column": "id", "label": "ID"}],
        **change,
    }

    class Client:
        def converse(self, **request):
            return {"output": {"message": {"content": [{"toolUse": {"input": raw}}]}}}

    with pytest.raises(IntentError) as failed:
        to_spec("List ledger records", knowledge(), Client(), "offline", TODAY)
    assert failed.value.code == "records.source_required"


def test_an_aggregate_with_a_misplaced_record_contract_cannot_enter_record_only_fallback():
    from core.query.spec import Measure

    answer = import_module("core.query.answer")
    invalid = QuerySpec(
        answerable=True,
        records_from=RecordSource(table="dw.ledger"),
        measures=[Measure(table="dw.ledger", aggregation="count", label="Count")],
    )

    class Engine:
        name = "old-invalid"

        def author(self, request):
            return Authored(invalid, {}, replayed=True)

    result = answer._cascade(
        "Count ledger records",
        knowledge(),
        client=None,
        model_id="offline",
        today=TODAY,
        engine=Engine(),
        run_sql=lambda *_: pytest.fail("Must not run invalidcontract"),
        later=[Path("direct", lambda *_: pytest.fail("No row-list fallback for aggregate"))],
    )
    assert result.status != "answered"
    assert result.message == "요청한 기록 범위를 유지하는 조회를 확정하지 못했습니다."


def test_qualified_same_name_join_filter_cannot_impersonate_the_driving_table():
    known = knowledge()
    joined = known.tables[0].model_copy(update={"id": "other.ledger", "database": "other"})
    known = known.model_copy(update={"tables": [*known.tables, joined]})
    sql = (
        "SELECT dw.ledger.id FROM dw.ledger LEFT JOIN other.ledger "
        "ON dw.ledger.id=other.ledger.id WHERE other.ledger.id='has-upload'"
    )
    with pytest.raises(PopulationUnverified):
        verify_population(known, sql, "dw.ledger")
    verify_population(
        known, sql.replace("WHERE other.ledger.id", "WHERE dw.ledger.id"), "dw.ledger"
    )


def test_malformed_literal_uses_the_structured_population_failure():
    with pytest.raises(PopulationUnverified):
        verify_population(
            knowledge(), "SELECT id FROM dw.ledger WHERE id='unterminated", "dw.ledger"
        )


POLICY_VIEW = (
    "(SELECT x.parent_id, x.status FROM dw.uploads AS x WHERE NOT EXISTS "
    "(SELECT 1 FROM dw.ledger AS y WHERE y.id = x.parent_id AND y.serial_hash = 'Z'))"
)


@pytest.mark.parametrize(
    "sql",
    [
        # protect_row_policies writes a related table's row rule as a derived table of it:
        # left joined, it cannot remove a ledger record (a record list beside a row rule is
        # answered, not refused).
        f"SELECT p.id, u.status FROM dw.ledger p LEFT JOIN {POLICY_VIEW} AS u "
        "ON p.id = u.parent_id",
        "SELECT p.id FROM (SELECT x.id, x.serial_hash FROM dw.ledger AS x "
        "WHERE x.serial_hash LIKE 'B2%') AS p",
        "SELECT p.id FROM (SELECT * FROM dw.ledger AS x) AS p WHERE p.serial_hash = 'B2one'",
    ],
)
def test_a_table_filtered_in_a_derived_table_of_its_own_keeps_the_population(store, sql):
    verify_population(knowledge(), sql, "dw.ledger")
    if "LEFT JOIN" in sql:
        assert sorted(store.sql(sql).fetchall()) == [
            ("has-upload", "APPROVED"),
            ("without-upload", None),
        ]


@pytest.mark.parametrize(
    "view",
    [
        "(SELECT x.parent_id FROM dw.uploads AS x JOIN dw.ledger AS y ON y.id = x.parent_id)",
        "(SELECT x.parent_id FROM dw.uploads AS x GROUP BY x.parent_id)",
        "(SELECT MAX(x.parent_id) AS parent_id FROM dw.uploads AS x)",
        "(SELECT x.parent_id FROM dw.uploads AS x LIMIT 1)",
        "(SELECT x.parent_id FROM dw.uploads AS x WHERE (SELECT 1) = 1)",
        "(SELECT x.parent_id FROM (SELECT * FROM dw.uploads) AS x)",
    ],
)
def test_a_derived_table_beyond_one_filtered_table_is_still_unverified(view):
    with pytest.raises(PopulationUnverified):
        verify_population(
            knowledge(),
            f"SELECT p.id FROM dw.ledger p LEFT JOIN {view} AS u ON p.id = u.parent_id",
            "dw.ledger",
        )


def test_a_filtered_view_of_the_child_cannot_stand_in_for_the_ledger():
    with pytest.raises(PopulationUnverified):
        verify_population(
            knowledge(),
            f"SELECT u.parent_id FROM {POLICY_VIEW} AS u",
            "dw.ledger",
        )
    with pytest.raises(PopulationUnverified):
        verify_population(
            knowledge(),
            f"SELECT p.id FROM dw.ledger p JOIN {POLICY_VIEW} AS u ON p.id = u.parent_id",
            "dw.ledger",
        )


# A question back or a refusal reads no records: the record table it names is no contract
# broken, the records the question lists (BIRD-Interact 2026-12-06/07: such question backs
# ended "records.source_required", never asked).

ASKED = {"kind": "term", "term": "recent", "question": "What counts as recent?"}


def test_a_question_back_naming_the_records_it_would_list_is_read_as_written():
    from core.query.intent import to_spec

    raw = {
        "answerable": False,
        "records_from": {"table": "dw.ledger"},
        "dimensions": [{"table": "dw.ledger", "column": "id", "label": "ID"}],
        "clarify": ASKED,
    }

    class Client:
        def converse(self, **request):
            return {"output": {"message": {"content": [{"toolUse": {"input": raw}}]}}}

    spec, _ = to_spec("List recent ledger records", knowledge(), Client(), "offline", TODAY)
    assert not spec.answerable and spec.clarify is not None
    assert spec.records_from == RecordSource(table="dw.ledger")
    # An answer naming one outside a record list is still held to it.
    with pytest.raises(ValidationError, match="record_source_forbidden"):
        QuerySpec.model_validate(
            {
                "answerable": True,
                "records_from": {"table": "dw.ledger"},
                "measures": [{"table": "dw.ledger", "aggregation": "count", "label": "n"}],
            },
            context=MODEL,
        )


def test_a_question_back_naming_its_record_table_is_asked_on_its_first_reading():
    answer = import_module("core.query.answer")
    from core.query.spec import Clarification

    asking = listing().model_copy(
        update={"answerable": False, "clarify": Clarification.model_validate(ASKED)}
    )
    calls = []

    class Engine:
        name = "offline"

        def author(self, request):
            calls.append(request)
            return Authored(asking, {})

    result = answer._cascade(
        "List recent ledger records and their upload status",
        knowledge(),
        client=None,
        model_id="offline",
        engine=Engine(),
        run_sql=lambda *_: pytest.fail("A question back reads no data"),
        today=TODAY,
        later=[Path("direct", lambda *_: pytest.fail("A question back is asked"))],
        check=False,
    )
    assert result.status == "needs_clarification" and len(calls) == 1
    assert result.clarification is not None and result.clarification.term == "recent"


def test_a_refused_record_list_holds_the_paths_after_it_to_the_records_it_named():
    answer = import_module("core.query.answer")
    refused = listing().model_copy(
        update={"answerable": False, "unsupported": "rows packed in one cell", "reason": "r"}
    )
    held = []

    class Engine:
        name = "offline"

        def author(self, request):
            return Authored(refused, {})

    def read(question, snapshot, periods):
        held.append(population_payload(snapshot).get("records_from", {}).get("catalog_id"))
        return PathAnswer(status="failed", message="not here")

    answer._cascade(
        "List ledger records with their uploads packed in one cell",
        knowledge(),
        client=None,
        model_id="offline",
        engine=Engine(),
        run_sql=lambda *_: pytest.fail("A refusal reads no data"),
        today=TODAY,
        later=[
            Path("ontop", lambda *_: pytest.fail("Ontop cannot carry it")),
            Path("direct", read),
        ],
        check=False,
    )
    assert held == ["dw.ledger"]


@pytest.mark.parametrize("answerable", [False, "false", 0])
def test_a_question_back_out_of_shape_is_no_record_contract_failure(answerable):
    from core.query.intent import IntentError, to_spec

    raw = {
        "answerable": answerable,
        "records_from": {"table": "dw.ledger"},
        "dimensions": [{"table": "dw.ledger", "column": "id", "label": "ID"}],
        "clarify": {**ASKED, "kind": "???"},
    }

    class Client:
        def converse(self, **request):
            return {"output": {"message": {"content": [{"toolUse": {"input": raw}}]}}}

    with pytest.raises(IntentError) as failed:
        to_spec("List recent ledger records", knowledge(), Client(), "offline", TODAY)
    # Read again as any reading out of shape is, never ended as a record list's.
    assert failed.value.code != "records.source_required"
    assert "clarify.kind" in failed.value.retry.diagnostic
