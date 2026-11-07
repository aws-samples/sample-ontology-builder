"""The real Ontop path orders projected results before the runner's 1,001-row cap."""

import sys
from datetime import date
from hashlib import sha256
from pathlib import Path

import duckdb
import pytest
import sqlglot

sys.path.insert(0, str(Path(__file__).parents[2] / "core/tests"))
from trino_duckdb import to_duckdb

from application.questions.paths import sparql_path
from application.questions.scoped_sql import _with_rules
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.ontop_rows import expand, relation_name, relation_schema
from core.knowledge.rdf import column_property, table_class
from core.query.column_schema import unknown_schema
from core.query.execution_trace import Trace, tracing
from core.query.firewall import EVERYTHING, DataScope, Refused, guard_sql, source_columns, visible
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
    def __init__(self, sparql):
        self.sparql, self.calls = sparql, 0

    def converse(self, **_):
        self.calls += 1
        return {
            "output": {
                "message": {
                    "content": [{"toolUse": {"input": {"answerable": True, "sparql": self.sparql}}}]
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


def run_path(db, *, snapshot=WHOLE, scope=EVERYTHING, native=NATIVE, sparql=SPARQL, head=HEAD):
    received, executed, guarded = [], [], []
    model = Model(sparql)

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
    assert model.calls == 1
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


def test_a_legacy_translation_without_head_is_left_as_it_was(database):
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


def test_roles_and_order_use_one_shared_analysis_and_private_receipt(database, monkeypatch):
    from application.questions import paths

    calls = []
    original = paths.analyze_projection

    def analyze(*args):
        calls.append(args)
        return original(*args)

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
    assert receipt["sql_sha256"] == sha256(answer.sql.encode()).hexdigest()
    assert answer.source not in str(receipt) and answer.sql not in str(receipt)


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
