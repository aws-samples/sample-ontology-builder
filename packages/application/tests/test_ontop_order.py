"""The real Ontop path orders projected results before the runner's 1,001-row cap."""

import json
import sys
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest
import sqlglot

sys.path.insert(0, str(Path(__file__).parents[2] / "core/tests"))
from trino_duckdb import to_duckdb

from application.questions.paths import sparql_path
from application.questions.question_runner import QuestionRunner
from application.questions.scoped_sql import _with_rules, later_sql
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.ontop_rows import expand, relation_name, relation_schema
from core.knowledge.rdf import column_property, table_class
from core.query.column_schema import unknown_schema
from core.query.execution_trace import Trace, tracing
from core.query.firewall import EVERYTHING, DataScope, Refused, guard_sql, source_columns, visible
from core.query.ontop_head import PROJECTION_UNREAD
from core.query.result_window import (
    ORDER_UNPROVED,
    ORDER_UNPROVED_MESSAGE,
    TIME_AXIS_REPAIR,
    TIME_AXIS_UNPROVED,
    trim_window,
)
from core.query.row_cap import at_most

TABLE = TableKnowledge(
    id="dw.events",
    source_id="source",
    database="dw",
    name="events",
    role="event",
    key_columns=["id"],
    key_verified=True,
    columns=[
        ColumnKnowledge(name="id", type="bigint", role="identifier"),
        ColumnKnowledge(name="bucket", type="bigint", role="attribute"),
        ColumnKnowledge(name="amount", type="bigint", role="measure"),
        ColumnKnowledge(name="is_test", type="string", excludes_rows_when="Y"),
    ],
)
WHOLE = KnowledgeSnapshot(
    project_id="ordering",
    version=1,
    created_at="2026-11-06T00:00:00Z",
    analysis_runs=[],
    tables=[TABLE],
    joins=[],
    code_domains=[],
    concepts=[],
    metrics=[],
)
HEAD = (
    "ans1(bucket, total)\n"
    "CONSTRUCT [bucket, total] [bucket/RDF(k,xsd:integer), total/RDF(s,xsd:integer)]\n"
    "NATIVE [k, s]"
)
SPARQL = (
    "SELECT ?bucket (SUM(?amount) AS ?total) WHERE { "
    f"?r a <{table_class(WHOLE, TABLE.id)}>; "
    f"<{column_property(WHOLE, TABLE.id, 'bucket')}> ?bucket; "
    f"<{column_property(WHOLE, TABLE.id, 'amount')}> ?amount "
    "} GROUP BY ?bucket"
)
NATIVE = (
    'SELECT r."bucket" AS k, SUM(r."amount") AS s '
    f'FROM "{relation_schema(WHOLE)}"."{relation_name(TABLE)}" r GROUP BY r."bucket"'
)


class Model:
    def __init__(self, sparql, time_axis=None):
        self.sparql, self.time_axis, self.calls = sparql, time_axis, 0

    def converse(self, **_):
        self.calls += 1
        return {
            "output": {
                "message": {
                    "content": [
                        {
                            "toolUse": {
                                "input": {
                                    "answerable": True,
                                    "sparql": self.sparql,
                                    "time_axis": self.time_axis,
                                }
                            }
                        }
                    ]
                }
            },
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


@pytest.fixture
def database():
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        db.execute(
            "CREATE TABLE dw.events(id BIGINT, bucket BIGINT, amount BIGINT, is_test VARCHAR)"
        )
        db.executemany(
            "INSERT INTO dw.events VALUES (?, ?, ?, ?)", [(i, i, i, "N") for i in range(1505)]
        )
        # The highest raw value belongs to a row excluded even when its rule is hidden.
        db.execute("INSERT INTO dw.events VALUES (2000, 0, 999999, 'Y')")
        yield db


def run_path(
    db,
    *,
    snapshot=WHOLE,
    scope=EVERYTHING,
    native=NATIVE,
    sparql=SPARQL,
    head=HEAD,
    time_axis=None,
    model=None,
    expected_calls=1,
):
    received, executed, guarded = [], [], []
    model = model or Model(sparql, time_axis)

    def run_sql(seen):
        assert seen is snapshot

        def run(table, sql, checked=None):
            assert table == TABLE.id
            capped = at_most(sql, 1001)
            received.append((sql, checked))
            columns = source_columns(seen, TABLE.source_id)
            guard_sql(checked or capped, columns, scope)
            guarded.append("requested")
            if checked:
                guard_sql(capped, *_with_rules(seen, TABLE.source_id, columns, scope))
                guarded.append("with_rules")
            executed.append(capped)
            result = db.execute(to_duckdb(capped))
            return QueryResult(
                columns=[item[0] for item in result.description],
                rows=[
                    [None if value is None else str(value) for value in row]
                    for row in result.fetchall()
                ],
                scanned_bytes=73,
            )

        return run

    answer = sparql_path(
        project_id=WHOLE.project_id,
        client=model,
        model_id="synthetic",
        today=date(2026, 11, 6),
        translate=lambda *_: {"sql": native, **({"head": head} if head else {})},
        run_sql=run_sql,
    )("그룹별 합계", snapshot)
    assert model.calls == expected_calls
    return answer, received, executed, guarded


@pytest.mark.parametrize("hidden_rule", [False, True])
def test_projected_order_selects_the_largest_groups_before_the_actual_runner_cap(
    database, hidden_rule
):
    scope = (
        DataScope(denied_columns=frozenset({"dw.events.is_test"})) if hidden_rule else EVERYTHING
    )
    snapshot = visible(WHOLE, scope)
    answer, [(shown, checked)], [sql], guarded = run_path(database, snapshot=snapshot, scope=scope)
    assert answer.status == "answered", answer.message
    assert answer.columns == ["bucket", "total"]
    assert [column.role for column in answer.column_schema.columns] == ["dimension", "measure"]
    assert answer.rows == [[str(i), str(i)] for i in range(1504, 503, -1)]
    assert answer.scanned_bytes == 73
    tree = sqlglot.parse_one(sql, dialect="trino")
    assert tree.args["limit"].expression.this == "1001"
    assert [key.this.name for key in tree.args["order"].expressions] == ["total", "bucket"]
    assert [key.args["desc"] for key in tree.args["order"].expressions] == [True, False]
    assert "is_test" in sql
    if hidden_rule:
        assert guarded == ["requested", "with_rules"]
        assert checked is not None and "is_test" not in checked
        checked_tree = sqlglot.parse_one(checked, dialect="trino")
        assert tree.args["order"] == checked_tree.args["order"]
        assert tree.expressions == checked_tree.expressions
        assert answer.sql == checked
        # The actual SQL is not a query this person could submit without the rule boundary.
        with pytest.raises(Refused):
            guard_sql(sql, source_columns(snapshot), scope)
    else:
        assert guarded == ["requested"] and checked is None and answer.sql == shown


@pytest.mark.parametrize("explicit", [False, True])
def test_native_top_and_offset_are_applied_after_the_correct_order(database, explicit):
    order = " ORDER BY s ASC NULLS LAST" if explicit else ""
    sparql = SPARQL + (" ORDER BY ASC(?total)" if explicit else "") + " LIMIT 3 OFFSET 1"
    answer, _, [sql], _ = run_path(
        database, native=NATIVE + order + " LIMIT 3 OFFSET 1", sparql=sparql
    )
    assert answer.status == "answered", answer.message
    expected = [1, 2, 3] if explicit else [1503, 1502, 1501]
    assert answer.rows == [[str(i), str(i)] for i in expected]
    query = sqlglot.parse_one(sql, dialect="trino")
    native = query.args["from_"].this.this
    if explicit:
        assert native.args["limit"].expression.this == "3"
        assert native.args["offset"].expression.this == "1"
        assert query.args["order"].expressions[0].args["desc"] is False
    else:
        assert native.args.get("limit") is None and native.args.get("offset") is None
        assert query.args["limit"].expression.this == "3"
        assert query.args["offset"].expression.this == "1"


def test_a_complete_small_legacy_translation_without_head_keeps_unknown_roles(database):
    database.execute("DELETE FROM dw.events WHERE id >= 5")
    answer, [(shown, checked)], [sql], _ = run_path(database, head=None)
    assert answer.status == "answered", answer.message
    assert shown == answer.sql == expand(NATIVE, WHOLE).sql
    assert checked is None and answer.columns == ["k", "s"]
    assert answer.column_schema == unknown_schema(2)
    assert sqlglot.parse_one(sql, dialect="trino").args.get("order") is None


def test_ordered_aliases_do_not_bypass_the_callers_column_firewall(database):
    denied = DataScope(denied_columns=frozenset({"dw.events.amount"}))
    answer, received, executed, guarded = run_path(database, scope=denied)
    assert answer.status == "failed"
    assert len(received) == 1 and executed == guarded == []
    assert "amount" in answer.message


def test_unread_projection_counts_the_refused_attempt_before_any_sql_execution(database, capsys):
    answer, received, executed, _ = run_path(database, head="unread head")
    assert answer.status == "not_answerable"
    assert answer.failure_code == PROJECTION_UNREAD
    assert received == executed == []
    metrics = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if '"OntopProjectionUnread"' in line
    ]
    assert len(metrics) == 1
    assert metrics[0]["OntopProjectionUnread"] == 1
    assert set(metrics[0]) == {"_aws", "OntopProjectionUnread"}


def test_roles_and_order_use_one_shared_analysis_and_private_receipt(database, monkeypatch):
    from application.questions import paths

    calls = []
    original = paths.analyze_projection

    def analyze(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(paths, "analyze_projection", analyze)
    trace = Trace(identity={})
    with tracing(trace):
        answer, _, _, _ = run_path(database)
    assert answer.status == "answered"
    assert len(calls) == 1
    records = [record for record in trace.spans if record["kind"] == "answer.columns"]
    assert len(records) == 1
    receipt = records[0]
    assert receipt["analysis_status"] == "supported"
    assert receipt["reason"] == ""
    assert receipt["knowledge_version"] == WHOLE.version
    assert receipt["source_sha256"] == sha256(answer.source.encode()).hexdigest()
    # The producer receipt names the capped SQL the assembled runner will publish.
    assert receipt["sql_sha256"] == sha256(later_sql(answer.sql).encode()).hexdigest()
    assert answer.source not in str(receipt) and answer.sql not in str(receipt)


def run_assembled_path(
    database,
    *,
    snapshot=WHOLE,
    scope=EVERYTHING,
    native=NATIVE,
    sparql=SPARQL,
    head=HEAD,
    time_axis=None,
):
    """Keep the real later/SQL/cap wrappers; replace only the model and warehouse ports."""
    executed = []
    model = Model(sparql, time_axis)

    def query_factory(source, *_args, **_options):
        assert source.id == TABLE.source_id

        def execute(sql):
            executed.append(sql)
            result = database.execute(to_duckdb(sql))
            return QueryResult(
                columns=[item[0] for item in result.description],
                rows=[
                    [None if value is None else str(value) for value in row]
                    for row in result.fetchall()
                ],
                scanned_bytes=73,
            )

        return execute

    runner = QuestionRunner(
        questions=None,
        knowledge=None,
        artifacts=None,
        sources=SimpleNamespace(get=lambda *_: SimpleNamespace(id=TABLE.source_id)),
        model_id="synthetic",
        model_client=lambda: model,
        query_factory=query_factory,
        translate=lambda *_: {"sql": native, **({"head": head} if head else {})},
        direct=False,
        review=False,
        ontop_skip_after_error=False,
        operational=False,
    )
    [path] = runner.later(WHOLE.project_id, scope, today=date(2026, 11, 6))
    trace = Trace(identity={})
    with tracing(trace):
        answer = path.run("그룹별 합계", snapshot, ())
    assert path.engine == "ontop" and model.calls == 1
    return answer, executed, trace


def checked_route(answer, trace):
    """Feed only this synthetic runtime result to the unchanged independent grader."""
    sys.path.insert(0, str(Path(__file__).parents[3] / "scripts"))
    from compare_answer_role_graders import coverage, route_status
    from run_answer_role_batch import route_evidence

    public = {
        **answer.model_dump(mode="json"),
        "engine": "ontop",
        "knowledge_version": WHOLE.version,
    }
    candidate = sha256(b"synthetic runtime candidate").hexdigest()
    evidence = route_evidence(public, [{"spans": trace.spans}], candidate)
    return (
        route_status(public, evidence, {"computed_projection"}, candidate),
        coverage(public),
    )


@pytest.mark.parametrize("hidden_rule", [False, True])
@pytest.mark.parametrize("limit", [None, 3, 1000, 2000])
def test_assembled_later_path_keeps_roles_and_receipt_through_the_actual_cap(
    database, hidden_rule, limit
):
    scope = (
        DataScope(denied_columns=frozenset({"dw.events.is_test"})) if hidden_rule else EVERYTHING
    )
    snapshot = visible(WHOLE, scope)
    suffix = "" if limit is None else f" LIMIT {limit}"
    # This existing direct path helper is the pre-wrapper SQL/row behavior.
    original, _, original_sql, _ = run_path(
        database, snapshot=snapshot, scope=scope, native=NATIVE + suffix, sparql=SPARQL + suffix
    )
    answer, executed, trace = run_assembled_path(
        database, snapshot=snapshot, scope=scope, native=NATIVE + suffix, sparql=SPARQL + suffix
    )
    assert answer.status == "answered", answer.message
    assert answer.column_schema == original.column_schema
    assert [column.role for column in answer.column_schema.columns] == ["dimension", "measure"]
    assert answer.sql == later_sql(original.sql)
    assert answer.columns == original.columns == ["bucket", "total"]
    assert answer.rows == original.rows
    assert len(answer.rows) == min(limit or 1001, 1001)
    assert answer.scanned_bytes == original.scanned_bytes == 73
    assert executed == original_sql
    shown = sqlglot.parse_one(answer.sql, dialect="trino")
    actual = sqlglot.parse_one(executed[0], dialect="trino")
    assert shown.args["limit"] == actual.args["limit"]
    assert shown.args["order"] == actual.args["order"]
    assert shown.expressions == actual.expressions
    # The native unordered slice was moved above the pointwise head projection.
    # The default order selects the largest groups before that slice, even when
    # the author happened to write exactly the display cap.
    assert actual.args["from_"].this.this.args.get("limit") is None
    assert answer.rows == [[str(i), str(i)] for i in range(1504, 1504 - len(answer.rows), -1)]
    if limit is not None:
        assert answer.result_window is not None
        assert answer.result_window.kind == "authored"
        assert not answer.result_window.countable_from_sql
    assert ("is_test" not in answer.sql) is hidden_rule
    receipts = [record for record in trace.spans if record["kind"] == "answer.columns"]
    assert len(receipts) == 1
    assert receipts[0]["sql_sha256"] == sha256(answer.sql.encode()).hexdigest()
    assert receipts[0]["source_sha256"] == sha256(answer.source.encode()).hexdigest()
    assert receipts[0]["knowledge_version"] == snapshot.version
    measured, coverage = checked_route(answer, trace)
    assert measured == ("measured", "")
    assert coverage == {"columns": 2, "unknown": 0, "schema_issue": ""}
    # Only this proven column-preserving cap opts in; arbitrary SQL replacement still clears.
    assert answer.model_copy(update={"sql": "SELECT 1"}).column_schema is None


def test_assembled_later_path_preserves_explicit_unknown_roles(database):
    database.execute("DELETE FROM dw.events WHERE id >= 5")
    answer, _, trace = run_assembled_path(database, head=None)
    assert answer.status == "answered", answer.message
    assert answer.column_schema == unknown_schema(2)
    receipt = next(record for record in trace.spans if record["kind"] == "answer.columns")
    assert receipt["sql_sha256"] == sha256(answer.sql.encode()).hexdigest()


def test_assembled_computed_projection_keeps_unknown_schema_and_unsupported_receipt(database):
    database.execute("DELETE FROM dw.events WHERE id >= 5")
    sparql = SPARQL.replace("SUM(?amount)", "SUM(?amount) / COUNT(?amount)")
    native = NATIVE.replace('SUM(r."amount")', 'SUM(r."amount") / COUNT(r."amount")')
    original, _, original_sql, _ = run_path(database, native=native, sparql=sparql)
    answer, executed, trace = run_assembled_path(database, native=native, sparql=sparql)
    assert answer.status == "answered", answer.message
    assert answer.column_schema == original.column_schema == unknown_schema(2)
    assert answer.rows == original.rows
    assert answer.sql == later_sql(original.sql)
    assert executed == original_sql
    receipt = next(record for record in trace.spans if record["kind"] == "answer.columns")
    assert receipt["analysis_status"] == "unsupported"
    assert receipt["reason"] == "computed_projection"
    assert receipt["sql_sha256"] == sha256(answer.sql.encode()).hexdigest()
    assert receipt["source_sha256"] == sha256(answer.source.encode()).hexdigest()
    assert receipt["knowledge_version"] == WHOLE.version
    measured, coverage = checked_route(answer, trace)
    assert measured == ("route_not_measured", "computed_projection")
    assert coverage == {"columns": 2, "unknown": 2, "schema_issue": ""}


def test_misaligned_head_preserves_sql_behavior_but_has_invalid_unknown_metadata(database):
    # The translator's real projection is preserved. Metadata cannot pretend the
    # source's ordered variables align with a reversed answer head.
    head = HEAD.replace("ans1(bucket, total)", "ans1(total, bucket)")
    trace = Trace(identity={})
    with tracing(trace):
        answer, _, _, _ = run_path(database, head=head)
    assert answer.status == "answered"
    assert answer.columns == ["total", "bucket"]
    assert answer.column_schema == unknown_schema(2)
    receipt = next(record for record in trace.spans if record["kind"] == "answer.columns")
    assert receipt["analysis_status"] == "invalid"
    assert receipt["reason"] == "projection_mismatch"


def test_plain_listing_is_unknown_without_becoming_a_measurement_exclusion(database):
    sparql = SPARQL.replace("(SUM(?amount) AS ?total)", "(?amount AS ?total)").replace(
        " GROUP BY ?bucket", ""
    )
    native = NATIVE.replace('SUM(r."amount")', 'r."amount"').replace(' GROUP BY r."bucket"', "")
    trace = Trace(identity={})
    with tracing(trace):
        answer, _, [sql], _ = run_path(database, native=native, sparql=sparql)
    assert answer.status == "answered"
    assert answer.column_schema == unknown_schema(2)
    assert answer.rows == [[str(i), str(i)] for i in range(1001)]
    tree = sqlglot.parse_one(sql, dialect="trino")
    assert [key.this.name for key in tree.args["order"].expressions] == ["bucket", "total"]
    assert [key.args["desc"] for key in tree.args["order"].expressions] == [False, False]
    receipt = next(record for record in trace.spans if record["kind"] == "answer.columns")
    assert receipt["analysis_status"] == "supported" and receipt["reason"] == ""


@pytest.mark.parametrize("missing_head", [False, True])
@pytest.mark.parametrize("authored_limit", [None, 1000])
def test_unproved_order_never_publishes_an_arbitrary_capped_subset(
    database, missing_head, authored_limit
):
    sparql = SPARQL.replace("SUM(?amount)", "SUM(?amount) / COUNT(?amount)")
    native = NATIVE.replace('SUM(r."amount")', 'SUM(r."amount") / COUNT(r."amount")')
    suffix = f" LIMIT {authored_limit}" if authored_limit else ""
    answer, executed, _ = run_assembled_path(
        database,
        native=native + suffix,
        sparql=sparql + suffix,
        head=None if missing_head else HEAD,
    )
    assert answer.status == "not_answerable"
    assert answer.failure_code == ORDER_UNPROVED
    assert answer.message == ORDER_UNPROVED_MESSAGE
    assert answer.rows == []
    assert answer.scanned_bytes == 73
    assert len(executed) == 1


@pytest.mark.parametrize("size", [999, 1000, 1001, 1100])
@pytest.mark.parametrize("hidden_rule", [False, True])
@pytest.mark.parametrize("time_axis", [None, "bucket"])
def test_calendar_window_survives_actual_projection_firewall_cap_and_path_assembly(
    size, hidden_rule, time_axis
):
    calendar_table = TABLE.model_copy(
        update={
            "columns": [
                column.model_copy(update={"type": "date", "role": "time"})
                if column.name == "bucket"
                else column
                for column in TABLE.columns
            ]
        }
    )
    whole = WHOLE.model_copy(update={"tables": [calendar_table]})
    scope = (
        DataScope(denied_columns=frozenset({"dw.events.is_test"})) if hidden_rule else EVERYTHING
    )
    snapshot = visible(whole, scope)
    head = HEAD.replace("bucket/RDF(k,xsd:integer)", "bucket/RDF(DATEToVARCHAR(k),xsd:date)")
    start = date(2020, 1, 1)
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        db.execute("CREATE TABLE dw.events(id BIGINT, bucket DATE, amount BIGINT, is_test VARCHAR)")
        db.executemany(
            "INSERT INTO dw.events VALUES (?, ?, ?, ?)",
            [(i, start + timedelta(days=i), size - i, "N") for i in range(size)],
        )
        db.execute("INSERT INTO dw.events VALUES (2000, DATE '2099-01-01', 999999, 'Y')")
        answer, executed, trace = run_assembled_path(
            db, snapshot=snapshot, scope=scope, head=head, time_axis=time_axis
        )
    assert answer.status == "answered", answer.message
    assert answer.result_window is not None
    assert answer.result_window.matches(answer.sql)
    assert answer.result_window.newest_kept is (time_axis is not None)
    assert answer.result_window.countable_from_sql is (time_axis is None)
    rows, cut = trim_window(answer.sql, answer.rows, answer.result_window)
    kept_indices = range(max(0, size - 1000), size) if time_axis else range(min(size, 1000))
    expected = [[str(start + timedelta(days=i)), str(size - i)] for i in kept_indices]
    assert rows == expected
    assert cut is (size > 1000)
    assert len(answer.rows) == min(size, 1001)
    assert answer.scanned_bytes == 73
    assert [column.role for column in answer.column_schema.columns] == ["dimension", "measure"]
    assert ("is_test" not in answer.sql) is hidden_rule
    assert len(executed) == 1 and "is_test" in executed[0]
    assert "result_window" not in answer.model_dump(mode="json")
    receipt = next(record for record in trace.spans if record["kind"] == "answer.columns")
    assert receipt["sql_sha256"] == sha256(answer.sql.encode()).hexdigest()


@pytest.mark.parametrize("limit", [3, 1000, 2000])
def test_authored_selection_is_not_mistaken_for_a_display_cap_or_full_count(database, limit):
    answer, [executed], _ = run_assembled_path(
        database,
        native=NATIVE + f" ORDER BY s ASC LIMIT {limit} OFFSET 2",
        sparql=SPARQL + f" ORDER BY ASC(?total) LIMIT {limit} OFFSET 2",
    )
    assert answer.status == "answered", answer.message
    assert answer.result_window is not None
    assert answer.result_window.kind == "authored"
    assert answer.result_window.matches(answer.sql)
    assert not answer.result_window.countable_from_sql
    rows, cut = trim_window(answer.sql, answer.rows, answer.result_window)
    assert rows == [[str(i), str(i)] for i in range(2, min(limit, 1000) + 2)]
    assert cut is (limit > 1000)
    assert answer.scanned_bytes == 73
    assert "OFFSET 2" in executed


@pytest.mark.parametrize(
    "replacement,axis,answered",
    [
        (SPARQL, None, True),
        (SPARQL.replace(" WHERE ", "\nWHERE\n"), None, True),
        (SPARQL, "missing", False),
        (SPARQL, "bucket", False),  # A numeric group is not a declared temporal axis.
        (SPARQL.replace("SUM(?amount)", "COUNT(?amount)"), None, False),
        (SPARQL + " ORDER BY DESC(?total)", None, False),
    ],
)
def test_axis_repair_changes_only_metadata_and_never_executes_an_invalid_axis(
    database, replacement, axis, answered
):
    class RetryModel(Model):
        def __init__(self):
            super().__init__(SPARQL, "missing")
            self.requests = []

        def converse(self, **request):
            self.requests.append(request)
            if self.calls:
                self.sparql, self.time_axis = replacement, axis
            return super().converse(**request)

    model = RetryModel()
    answer, received, executed, _ = run_path(database, model=model, expected_calls=2)
    assert model.calls == 2
    assert answer.tokens["input"] == 2 and answer.tokens["output"] == 2
    assert TIME_AXIS_REPAIR in json.dumps(model.requests[1], ensure_ascii=False)
    if answered:
        assert answer.status == "answered", answer.message
        assert len(received) == len(executed) == 1
        assert answer.scanned_bytes == 73
    else:
        assert answer.status == "not_answerable"
        assert answer.failure_code == TIME_AXIS_UNPROVED
        assert answer.message == ORDER_UNPROVED_MESSAGE
        assert received == executed == []
        assert answer.rows == [] and answer.scanned_bytes == 0


@pytest.mark.parametrize("sparql_slice", [False, True])
def test_declared_axis_never_moves_an_authored_native_slice_to_ordinary_ranking(sparql_slice):
    table = TABLE.model_copy(
        update={
            "columns": [
                column.model_copy(update={"type": "date", "role": "time"})
                if column.name == "bucket"
                else column
                for column in TABLE.columns
            ]
        }
    )
    snapshot = WHOLE.model_copy(update={"tables": [table]})
    head = HEAD.replace("bucket/RDF(k,xsd:integer)", "bucket/RDF(DATEToVARCHAR(k),xsd:date)")
    suffix = " LIMIT 3 OFFSET 1"
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        db.execute("CREATE TABLE dw.events(id BIGINT, bucket DATE, amount BIGINT, is_test VARCHAR)")
        db.executemany(
            "INSERT INTO dw.events VALUES (?, ?, ?, ?)",
            [(i, date(2026, 1, i + 1), 10 - i, "N") for i in range(5)],
        )
        answer, [executed], _ = run_assembled_path(
            db,
            snapshot=snapshot,
            head=head,
            native=NATIVE + suffix,
            sparql=SPARQL + (suffix if sparql_slice else ""),
            time_axis="bucket",
        )
    assert answer.status == "answered", answer.message
    assert answer.result_window.kind == "authored"
    query = sqlglot.parse_one(executed, dialect="trino")
    assert query.args.get("order") is None
    native = query.args["from_"].this.this
    assert native.args["limit"].expression.this == "3"
    assert native.args["offset"].expression.this == "1"
    assert len(answer.rows) == 3
