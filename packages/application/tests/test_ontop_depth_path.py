"""A native query recovered from repeated tests still goes through all ordinary guards."""

import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import duckdb

from application.questions.paths import sparql_path
from application.questions.scoped_sql import ScopedSql
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.ontop_rows import relation_name, relation_schema
from core.knowledge.rdf import column_property, table_class
from core.query.firewall import EVERYTHING, DataScope
from core.query.row_scope import RowScope

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from trino_duckdb import to_duckdb

TABLE = TableKnowledge(
    id="rpt.scores",
    source_id="s",
    database="rpt",
    name="scores",
    role="event",
    key_columns=["id"],
    key_verified=True,
    columns=[
        ColumnKnowledge(name="id", type="bigint", role="identifier"),
        ColumnKnowledge(name="score", type="bigint", role="measure"),
        ColumnKnowledge(name="team", type="string", role="dimension"),
        ColumnKnowledge(name="removed", type="string", role="code", excludes_rows_when="Y"),
    ],
)
SNAPSHOT = KnowledgeSnapshot(
    project_id="p",
    version=2,
    created_at="2026-03-04T03:07:00Z",
    analysis_runs=[],
    tables=[TABLE],
    joins=[],
    metrics=[],
    concepts=[],
    code_domains=[],
)
TEAM = column_property(SNAPSHOT, TABLE.id, "team")
SCORE = column_property(SNAPSHOT, TABLE.id, "score")
SPARQL = (
    f"SELECT ?team (AVG(?v) AS ?mean) WHERE {{ ?row a <{table_class(SNAPSHOT, TABLE.id)}>; "
    f"<{TEAM}> ?team. OPTIONAL {{?row <{SCORE}> ?v}} }} GROUP BY ?team ORDER BY ?team"
)
HEAD = (
    "ans1(team,mean)\nCONSTRUCT [team, mean] [team/RDF(t,xsd:string), "
    "mean/RDF(DOUBLEToVARCHAR(m),xsd:double)]\nNATIVE [t, m]"
)


def native(cond, depth):
    inner = 'COALESCE(AVG(r."score"),0)'
    for _ in range(depth):
        inner = f"CASE WHEN {cond} THEN {inner} ELSE NULL END"
    return (
        f'SELECT r."team" AS t, {inner} AS m FROM "{relation_schema(SNAPSHOT)}".'
        f'"{relation_name(TABLE)}" AS r GROUP BY r."team" ORDER BY r."team"'
    )


class Model:
    def converse(self, **_):
        written = {"answerable": True, "sparql": SPARQL}
        return {
            "output": {"message": {"content": [{"toolUse": {"input": written}}]}},
            "usage": {"inputTokens": 13, "outputTokens": 8},
        }


def ask(cond, attempts, scope=EVERYTHING, depth=160):
    def source(project_id, source_id):
        attempts.append("guard")
        assert (project_id, source_id) == ("p", TABLE.source_id)
        return SimpleNamespace(id=source_id)

    def execute(sql):
        attempts.append("read")
        with duckdb.connect(config={"threads": 1}) as db:
            db.execute("CREATE SCHEMA rpt")
            db.execute(
                "CREATE TABLE rpt.scores(id BIGINT,score BIGINT,team VARCHAR,removed VARCHAR)"
            )
            db.execute(
                "INSERT INTO rpt.scores VALUES (1,5,'A','N'),(2,4,'A','N'),"
                "(3,20,'A','Y'),(4,NULL,'B','N'),(5,8,'C','Y')"
            )
            result = db.execute(to_duckdb(sql))
            return QueryResult(
                [c[0] for c in result.description],
                [[None if cell is None else str(cell) for cell in r] for r in result.fetchall()],
                57,
            )

    def translate(*_):
        attempts.append("translate")
        return {"sql": native(cond, depth), "head": HEAD}

    runner = ScopedSql()
    runner.sources = SimpleNamespace(get=source)
    runner.scoped_query = None
    runner.query_factory = lambda *args, **kwargs: execute
    return sparql_path(
        project_id="p",
        client=Model(),
        model_id="fake",
        today=date(2026, 3, 4),
        translate=translate,
        run_sql=runner.later_runner("p", scope),
    )("팀별 평균 점수", SNAPSHOT)


def test_a_deep_translation_reads_the_same_permitted_rows_in_order_as_a_shallow_one():
    condition = 'SUM(r."id") IS NOT NULL'
    plain = ask(condition, [], depth=1)
    ran = []
    recovered = ask(condition, ran)
    assert ran == ["translate", "guard", "read"]
    assert recovered.status == plain.status == "answered"
    assert recovered.columns == plain.columns == ["team", "mean"]
    assert recovered.rows == plain.rows == [["A", "4.5"], ["B", None]]
    assert recovered.sql == plain.sql
    assert recovered.tokens == plain.tokens


def test_a_column_used_only_by_the_repeated_guard_still_needs_permission():
    ran = []
    denied = DataScope(denied_columns=frozenset({"rpt.scores.id"}))
    answer = ask('SUM(r."id") IS NOT NULL', ran, scope=denied)
    assert ran == ["translate", "guard"]
    assert answer.status == "failed" and not answer.rows


def test_unsafe_to_shorten_fails_before_reading_and_keeps_only_the_diagnostic_and_cost():
    ran = []
    answer = ask("RANDOM()>0.2", ran)
    assert ran == ["translate"]
    assert answer.status == "failed"
    assert answer.failure_code == "ontop.sql_depth"
    assert "RANDOM" not in answer.message and not answer.sql
    assert answer.tokens["input"] == 13 and answer.tokens["output"] == 8


def test_a_later_overflow_restarts_the_checks_only_once_before_execution(monkeypatch):
    from application.questions import paths

    attempts = []
    sizes = []
    project = paths.projected_with_schema

    def check(head, sql, *args):
        sizes.append(sql.count("CASE WHEN"))
        if sizes[-1] > 1:
            raise RecursionError
        return project(head, sql, *args)

    monkeypatch.setattr(paths, "projected_with_schema", check)
    answer = ask('SUM(r."id") IS NOT NULL', attempts, depth=3)
    assert sizes == [3, 1]
    assert attempts == ["translate", "guard", "read"]
    assert answer.status == "answered"
    assert answer.rows == [["A", "4.5"], ["B", None]]


def test_never_submit_a_second_read_for_a_failure_after_execution(monkeypatch):
    from application.questions import paths

    def error(*args):
        raise RecursionError("detail that must not be returned")

    attempts = []
    monkeypatch.setattr(paths, "shown_with_schema", error)
    answer = ask('SUM(r."id") IS NOT NULL', attempts, depth=3)
    assert attempts == ["translate", "guard", "read"]
    assert answer.status == "failed" and not answer.sql and not answer.rows
    assert answer.failure_code == "ontop.sql_depth"
    assert "detail" not in answer.message
    assert answer.scanned_bytes == 57


def test_personal_row_limit_and_published_row_rule_both_survive():
    scope = DataScope(
        rows=(RowScope(table=TABLE.id, column="id", values=frozenset({"1", "3", "4", "5"})),)
    )
    condition = 'SUM(r."id") IS NOT NULL'
    plain = ask(condition, [], scope, depth=1)
    ran = []
    answer = ask(condition, ran, scope)
    assert ran == ["translate", "guard", "read"]
    assert answer.status == plain.status == "answered"
    assert answer.rows == plain.rows == [["A", "5.0"], ["B", None]]
