"""Synthetic AVG/60000 follows the real runner, storage, API and model boundaries.

The original v6 translator head was not retained. This fixture reproduces its
expression shape with invented data, not the complete original captured execution.
"""

import copy
import json
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest
from mcp_contract.views import answer_view

from application.artifacts import InMemoryArtifactStore
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, KnowledgeVersion
from application.projects.repository import InMemoryProjectRepository, Project
from application.projects.source_store import CsvConfig, InMemorySourceRepository, Source
from application.questions import paths
from application.questions.agent_context import model_result
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import InMemoryQuestionRepository, Question, stored_json
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.ontop_rows import relation_name, relation_schema
from core.knowledge.rdf import column_property, table_class
from core.query.ontop_order import ProjectionAnalysis
from core.query.spec import Measure, QuerySpec
from knoria_api.questions import get_question

# As Trino runs it (format's printf among the rest): the tests' executor.
sys.path.insert(0, str(Path(__file__).parents[2] / "core/tests"))
from trino_duckdb import to_duckdb

TABLE = TableKnowledge(
    id="dw.samples",
    source_id="source",
    database="dw",
    name="samples",
    role="event",
    key_columns=["id"],
    key_verified=True,
    columns=[
        ColumnKnowledge(name="id", type="bigint", role="identifier"),
        ColumnKnowledge(name="value", type="bigint", role="measure"),
    ],
)
KNOWN = KnowledgeSnapshot(
    project_id="scaling",
    version=1,
    created_at="2026-11-07T00:00:00Z",
    analysis_runs=[],
    tables=[TABLE],
    joins=[],
    metrics=[],
    concepts=[],
    code_domains=[],
)
SPARQL = (
    "SELECT (AVG(?value) / 60000 AS ?scaled) WHERE { "
    f"?row a <{table_class(KNOWN, TABLE.id)}>; "
    f"<{column_property(KNOWN, TABLE.id, 'value')}> ?value }}"
)
HEAD = "ans1(scaled)\nCONSTRUCT [scaled] [scaled/RDF(n,xsd:decimal)]\nNATIVE [n]"
NATIVE = (
    'SELECT COALESCE(AVG(r."value"), 0) / CAST(60000 AS DECIMAL(20, 4)) AS n '
    f'FROM "{relation_schema(KNOWN)}"."{relation_name(TABLE)}" AS r'
)


def run_to_public(values, status="answered", **said):
    now = datetime.now(UTC)
    artifacts = InMemoryArtifactStore()
    artifacts.put_json("snapshot", KNOWN.model_dump_json())
    artifacts.put_json(
        f"projects/{KNOWN.project_id}/knowledge/newest.json",
        json.dumps({"tables": {TABLE.id: {"version": 1, "measured_at": now.isoformat()}}}),
    )
    knowledge = InMemoryKnowledgeRepository()
    version = KnowledgeVersion(
        project_id=KNOWN.project_id,
        version=1,
        created_at=now,
        origin="fixture",
        applied="automatic",
        snapshot_key="snapshot",
        ontology_key="ontology",
        mapping_key="mapping",
        tables=1,
        joins=0,
        metrics=0,
        valid_metrics=0,
    )
    knowledge.claim(version)
    knowledge.activate(version, None)
    projects = InMemoryProjectRepository()
    projects.create(Project(KNOWN.project_id, "scaling", "", now, now), "member")
    sources = InMemorySourceRepository()
    sources.put(
        Source(
            id=TABLE.source_id,
            project_id=KNOWN.project_id,
            kind="csv_upload",
            name="samples",
            config=CsvConfig(glue_database="dw", tables=[]),
            created_at=now,
            updated_at=now,
        )
    )
    questions = InMemoryQuestionRepository()
    question = Question(
        id="question",
        project_id=KNOWN.project_id,
        conversation_id="conversation",
        question="측정값 평균을 변환해 주세요",
        asked_by="member",
        asked_at=now,
        reference_day=date(2026, 11, 7),
        status="running",
    )
    questions.put(question)
    requests, queries = [], []

    class Model:
        def converse(self, **request):
            requests.append(copy.deepcopy(request))
            tool = request["toolConfig"]["toolChoice"]["tool"]["name"]
            if tool == "record_query":
                value = QuerySpec(
                    answerable=True,
                    measures=[Measure(metric="missing.fixture_metric", label="Average")],
                ).model_dump(mode="json")
            elif tool == "record_sparql":
                value = {"answerable": True, "sparql": SPARQL, **said}
            else:
                raise AssertionError(f"Unexpected model call: {tool}")
            return {
                "output": {"message": {"content": [{"toolUse": {"input": value}}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1},
            }

    with duckdb.connect(config={"threads": 1}) as database:
        database.execute("CREATE SCHEMA dw")
        database.execute("CREATE TABLE dw.samples (id BIGINT, value BIGINT)")
        if values:
            database.executemany("INSERT INTO dw.samples VALUES (?, ?)", list(enumerate(values)))

        def query_factory(_source, *_args, **_kwargs):
            def query(sql):
                queries.append(sql)
                cursor = database.execute(to_duckdb(sql))
                return QueryResult(
                    [column[0] for column in cursor.description],
                    [
                        [None if value is None else str(value) for value in row]
                        for row in cursor.fetchall()
                    ],
                    scanned_bytes=1,
                    types=tuple(str(column[1]).lower() for column in cursor.description),
                )

            return query

        runner = QuestionRunner(
            questions,
            knowledge,
            artifacts,
            sources,
            "synthetic",
            model_client=Model,
            query_factory=query_factory,
            translate=lambda *_: {"sql": NATIVE, "head": HEAD},
            direct=False,
            review=False,
            operational=False,
        )
        result = runner.run({"project_id": KNOWN.project_id, "question_id": question.id})
        saved = questions.get(KNOWN.project_id, question.id)
        assert result["status"] == saved.status == status, saved.answer
        assert saved.lease is None and saved.pending_calculation is None
        restored = Question.model_validate_json(stored_json(saved))
        read_store = InMemoryQuestionRepository()
        read_store.put(restored)
        public = get_question(
            KNOWN.project_id,
            question.id,
            SimpleNamespace(sub="member"),
            projects,
            read_store,
            runner,
        )
    return json.loads(public.model_dump_json()), queries, requests


@pytest.mark.parametrize(("values", "expected"), [([60000, 120000, 180000], "2"), ([0, 0], "0")])
def test_scaling_only_adds_public_roles_through_the_complete_path(monkeypatch, values, expected):
    # The pinned old contract for this synthetic shape was unsupported. Its SQL
    # builder, runner, persistence and public read still run normally here.
    def prior_projection(sparql, head, snapshot, *, time_axis):
        assert time_axis is None  # A scalar aggregate does not request a time window.
        return ProjectionAnalysis(status="unsupported", unsupported_reason="computed_projection")

    with monkeypatch.context() as prior:
        prior.setattr(paths, "analyze_projection", prior_projection)
        before, before_sql, before_requests = run_to_public(values)
    after, after_sql, after_requests = run_to_public(values)
    old, new = before["answer"], after["answer"]
    assert old["column_schema"] == {"version": 1, "columns": [{"role": "unknown"}]}
    assert new["column_schema"] == {"version": 1, "columns": [{"role": "measure"}]}
    assert old["engine"] == new["engine"] == "ontop"
    assert old["sql"] == new["sql"] == before_sql[0] == after_sql[0]
    assert old["columns"] == new["columns"] == ["scaled"]
    assert old["rows"] == new["rows"]
    assert Decimal(new["rows"][0][0]) == Decimal(expected)
    assert len(before_sql) == len(after_sql) == 1
    assert before_requests == after_requests
    assert [r["toolConfig"]["toolChoice"]["tool"]["name"] for r in after_requests] == [
        "record_query",
        "record_query",
        "record_sparql",
    ]
    # Hold run-specific timing fixed to isolate the role metadata in model views.
    previous_roles = copy.deepcopy(after)
    previous_roles["answer"]["column_schema"] = old["column_schema"]
    assert answer_view(KNOWN.project_id, after) == answer_view(KNOWN.project_id, previous_roles)
    assert model_result(new, 100_000) == model_result(previous_roles["answer"], 100_000)
    assert "column_schema" not in answer_view(KNOWN.project_id, after)
    assert "column_schema" not in model_result(new, 100_000)


def test_a_scaled_average_of_no_row_is_passed_on_and_not_answered_as_zero():
    """Ontop writes 0 for an average of nothing (query/ontop_averages.py): no figure of the
    rows, so the path has no answer, as the compiler's has none of such an average."""
    seen, [sql], _ = run_to_public([], status="failed")
    assert "COALESCE" not in sql
    assert [(f["engine"], f["kind"]) for f in seen["answer"]["fallthrough"]][-1] == (
        "ontop",
        "empty",
    )
    assert not seen["answer"]["rows"]


def test_what_the_writer_heads_a_column_with_is_kept_beside_the_name_the_sql_returns():
    """To the screen, and never to what reads the column by its name (query/headings.py)."""
    asked = [{"asked": "측정값 평균", "column": "scaled"}]
    seen, [sql], _ = run_to_public([60000, 120000], headings=["평균 (분)"], outputs=asked)
    assert seen["answer"]["columns"] == ["scaled"] and '"scaled"' in sql
    assert seen["answer"]["headings"] == {"scaled": "평균 (분)"}
    # Of another number of columns than it selects, or none: by the question's words for it.
    for more in ({"headings": ["평균", "분"]}, {}):
        seen, _, _ = run_to_public([60000], outputs=asked, **more)
        assert seen["answer"]["headings"] == {"scaled": "측정값 평균"}
    seen, _, _ = run_to_public([60000])
    assert "headings" not in seen["answer"]
