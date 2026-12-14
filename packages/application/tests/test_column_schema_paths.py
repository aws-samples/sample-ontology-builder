"""Column roles survive actual question execution, persistence and public API reads."""

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import duckdb
import pytest
import sqlglot

from application.artifacts import InMemoryArtifactStore
from application.knowledge.evaluation_runner import CaseRunner
from application.knowledge.knowledge_store import InMemoryKnowledgeRepository, KnowledgeVersion
from application.projects.repository import InMemoryProjectRepository, Project
from application.projects.source_store import CsvConfig, InMemorySourceRepository, Source
from application.questions.pins import Pins
from application.questions.question_runner import QuestionRunner
from application.questions.question_store import (
    InMemoryQuestionRepository,
    Question,
    stored_json,
)
from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, JoinKnowledge, KnowledgeSnapshot, TableKnowledge
from core.knowledge.ontop_rows import relation_name, relation_schema
from core.knowledge.rdf import column_property, table_class
from core.query.spec import Dimension, Measure, QuerySpec
from knoria_api.questions import get_question

TABLE = TableKnowledge(
    id="dw.sales",
    source_id="source",
    database="dw",
    name="sales",
    role="event",
    key_columns=["id"],
    key_verified=True,
    newest_date="2026-01-31",
    earliest_date="2026-01-01",
    columns=[
        ColumnKnowledge(name="id", type="bigint", role="identifier"),
        ColumnKnowledge(name="region_id", type="string", role="identifier"),
        ColumnKnowledge(name="region_name", type="string", role="attribute"),
        ColumnKnowledge(name="amount", type="bigint", role="measure"),
        ColumnKnowledge(name="day", type="date", role="time"),
    ],
)
REGIONS = TableKnowledge(
    id="dw.regions",
    source_id=TABLE.source_id,
    database="dw",
    name="regions",
    role="dimension",
    key_columns=["region_id"],
    key_verified=True,
    names={"region_id": "region_name"},
    columns=[
        ColumnKnowledge(name="region_id", type="string", role="identifier"),
        ColumnKnowledge(name="region_name", type="string", role="attribute"),
    ],
)
KNOWN = KnowledgeSnapshot(
    project_id="project",
    version=1,
    created_at="2026-01-31T00:00:00Z",
    analysis_runs=[],
    tables=[TABLE, REGIONS],
    joins=[
        JoinKnowledge(
            id="region",
            child_table=TABLE.id,
            parent_table=REGIONS.id,
            pairs=[("region_id", "region_id")],
            cardinality="N:1",
            inner_safe=True,
        )
    ],
    concepts=[],
    metrics=[],
    code_domains=[],
)
SPEC = QuerySpec(
    answerable=True,
    dimensions=[Dimension(table=REGIONS.id, column="region_id", label="Region")],
    measures=[Measure(table=TABLE.id, column="amount", aggregation="sum", label="Sales")],
)
DIRECT_SQL = (
    "SELECT region_id, region_name, SUM(amount) AS sales FROM dw.sales "
    "GROUP BY region_id, region_name ORDER BY sales DESC, region_id ASC"
)
HEAD = "ans1(n)\nCONSTRUCT [n] [n/RDF(n,xsd:integer)]\nNATIVE [n]"


class Model:
    """Only the provider response is substituted; all parsing and execution are real."""

    def __init__(self, route):
        self.route, self.calls = route, []
        self.request_days = []

    def converse(self, **request):
        tool = request["toolConfig"]["toolChoice"]["tool"]["name"]
        self.calls.append(tool)
        self.request_days.append(json.loads(request["messages"][0]["content"][0]["text"])["today"])
        if tool == "record_query":
            value = (
                SPEC.model_dump(mode="json")
                if self.route == "queryspec"
                else QuerySpec(
                    answerable=True,
                    measures=[Measure(metric="missing.fixture_metric", label="Count")],
                ).model_dump(mode="json")
            )
        elif tool == "record_sql" and self.route == "direct":
            value = {"answerable": True, "sql": DIRECT_SQL}
        elif tool == "record_sparql" and self.route in {"ontop", "recount"}:
            filtered = (
                f"; <{column_property(KNOWN, TABLE.id, 'day')}> ?day . "
                'FILTER(?day >= "2026-02-01"^^xsd:date && ?day < "2026-03-01"^^xsd:date)'
                if self.route == "recount"
                else ""
            )
            value = {
                "answerable": True,
                "sparql": "PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> "
                f"SELECT (COUNT(?r) AS ?n) WHERE {{ ?r a <{table_class(KNOWN, TABLE.id)}>"
                f" {filtered} }}",
            }
        else:
            raise AssertionError(f"Unexpected model call: {tool}")
        return {
            "output": {"message": {"content": [{"toolUse": {"input": value}}]}},
            "usage": {"inputTokens": 1, "outputTokens": 1},
        }


@pytest.fixture
def runtime():
    now = datetime.now(UTC)
    artifacts = InMemoryArtifactStore()
    artifacts.put_json("snapshot", KNOWN.model_dump_json())
    version = KnowledgeVersion(
        project_id=KNOWN.project_id,
        version=1,
        created_at=now,
        origin="fixture",
        applied="automatic",
        snapshot_key="snapshot",
        ontology_key="ontology",
        mapping_key="mapping",
        tables=2,
        joins=1,
        metrics=0,
        valid_metrics=0,
    )
    knowledge = InMemoryKnowledgeRepository()
    knowledge.claim(version)
    knowledge.activate(version, None)
    artifacts.put_json(
        f"projects/{KNOWN.project_id}/knowledge/newest.json",
        json.dumps(
            {
                "tables": {
                    table.id: {
                        "version": 1,
                        "measured_at": now.isoformat(),
                        "date": table.newest_date,
                        "earliest_date": table.earliest_date,
                    }
                    for table in KNOWN.tables
                }
            }
        ),
    )
    sources = InMemorySourceRepository()
    sources.put(
        Source(
            id=TABLE.source_id,
            project_id=KNOWN.project_id,
            kind="csv_upload",
            name="sales",
            config=CsvConfig(glue_database="dw", tables=[]),
            created_at=now,
            updated_at=now,
        )
    )
    projects = InMemoryProjectRepository()
    projects.create(Project(KNOWN.project_id, "project", "", now, now), "member")
    questions = InMemoryQuestionRepository()
    with duckdb.connect(config={"threads": 1}) as database:
        database.execute("CREATE SCHEMA dw")
        database.execute(
            "CREATE TABLE dw.sales (id BIGINT, region_id VARCHAR, region_name VARCHAR, "
            "amount BIGINT, day DATE)"
        )
        database.execute(
            "INSERT INTO dw.sales VALUES "
            "(1, 'A', 'North', 10, DATE '2026-01-10'),"
            "(2, 'A', 'North', 20, DATE '2026-01-20'),"
            "(3, 'B', 'South', 5, DATE '2026-01-31')"
        )
        database.execute("CREATE TABLE dw.regions (region_id VARCHAR, region_name VARCHAR)")
        database.execute("INSERT INTO dw.regions VALUES ('A', 'North'), ('B', 'South')")
        queries = []

        def query_factory(source, *_args, **_options):
            assert source.id == TABLE.source_id

            def run(sql):
                queries.append(sql)
                translated = sqlglot.transpile(sql, read="trino", write="duckdb")[0]
                result = database.execute(translated)
                return QueryResult(
                    [column[0] for column in result.description],
                    [
                        [None if value is None else str(value) for value in row]
                        for row in result.fetchall()
                    ],
                    scanned_bytes=1,
                    types=tuple(str(column[1]).lower() for column in result.description),
                )

            return run

        def run_route(route, *, reference_day=date(2026, 3, 1), asked_at=None, pins=None):
            model = Model(route)
            native = (
                f'SELECT COUNT(*) AS n FROM "{relation_schema(KNOWN)}".'
                f'"{relation_name(TABLE)}" AS r'
            )
            if route == "recount":
                native += " WHERE r.day >= DATE '2026-02-01' AND r.day < DATE '2026-03-01'"
            runner = QuestionRunner(
                questions,
                knowledge,
                artifacts,
                sources,
                model_id="synthetic",
                model_client=lambda: model,
                query_factory=query_factory,
                direct=route == "direct",
                translate=(lambda *_: {"sql": native, "head": HEAD})
                if route in {"ontop", "recount"}
                else None,
                review=False,
                operational=False,
            )
            if pins is not None:
                runner = CaseRunner.of(runner, KNOWN, pins, changed=False)
            question = Question(
                id=route,
                project_id=KNOWN.project_id,
                conversation_id="conversation",
                question="지역별 매출" if route in {"queryspec", "direct"} else "판매 건수",
                asked_by="member",
                asked_at=asked_at or now,
                reference_day=reference_day,
                status="running",
            )
            runner.questions.put(question)
            result = runner.run({"project_id": KNOWN.project_id, "question_id": route})
            saved = runner.questions.get(KNOWN.project_id, route)
            assert result["status"] == "answered", (saved.answer, queries, model.calls)
            assert saved.lease is None and saved.pending_calculation is None
            restored = Question.model_validate_json(stored_json(saved))
            # Feed the deserialized record back to the public route, not an in-memory Answer.
            read_store = InMemoryQuestionRepository()
            read_store.put(restored)
            public = get_question(
                KNOWN.project_id,
                route,
                SimpleNamespace(sub="member"),
                projects,
                read_store,
                runner,
            )
            return saved, restored, json.loads(public.model_dump_json()), queries, model

        yield run_route


@pytest.mark.parametrize("route", ["direct", "ontop"])
def test_every_writer_uses_the_questions_seoul_day_when_it_has_no_reference_day(runtime, route):
    _, _, _, _, model = runtime(
        route, reference_day=None, asked_at=datetime(2026, 2, 28, 15, 1, tzinfo=UTC)
    )
    assert set(model.request_days) == {"2026-03-01"}


@pytest.mark.parametrize("route", ["direct", "ontop"])
def test_evaluation_pins_override_the_questions_day_for_every_writer(runtime, route):
    _, _, _, _, model = runtime(route, pins=Pins(today=date(2026, 2, 10)))
    assert set(model.request_days) == {"2026-02-10"}


@pytest.mark.parametrize("route", ["queryspec", "direct", "ontop", "recount"])
def test_roles_follow_the_actual_path_through_storage_and_public_api(runtime, route):
    saved, restored, public, queries, model = runtime(route)
    calls = model.calls
    assert set(model.request_days) == {"2026-03-01"}
    final = public["answer"]
    assert saved.status == restored.status == public["status"] == "answered"
    assert saved.answer.column_schema is not None
    assert restored.answer.column_schema == saved.answer.column_schema
    assert final["column_schema"] == saved.answer.column_schema.model_dump(mode="json")
    assert final["sql"] == saved.answer.sql == restored.answer.sql
    assert sqlglot.parse_one(final["sql"], read="trino") == sqlglot.parse_one(
        queries[-1], read="trino"
    )
    assert final["rows"] == saved.answer.rows == restored.answer.rows
    assert final["engine"] == ("ontop" if route == "recount" else route)
    if route == "queryspec":
        assert final["column_schema"] == {
            "version": 1,
            "columns": [
                {"role": "dimension"},
                {"role": "dimension_label", "of": 0},
                {"role": "measure"},
            ],
        }
        assert final["rows"] == [["A", "North", "30"], ["B", "South", "5"]]
        assert calls == ["record_query"] and len(queries) == 1
    elif route == "direct":
        assert final["column_schema"] == {
            "version": 1,
            "columns": [{"role": "unknown"}] * 3,
        }
        assert final["rows"] == [["A", "North", "30"], ["B", "South", "5"]]
        assert calls[-1] == "record_sql" and len(queries) == 1
    else:
        assert final["column_schema"] == {"version": 1, "columns": [{"role": "measure"}]}
        assert final["rows"] == [["3"]]
        assert calls[-1] == "record_sparql"
        if route == "recount":
            assert len(queries) == 2 and queries[0] != queries[1]
            assert any(item["kind"] == "period.data_clock" for item in final["fallthrough"])
            assert any(item["code"] == "period.counted_to_data" for item in final["notes"])
        else:
            assert len(queries) == 1
    # The completed answer retains the guard against unproven later replacements.
    assert restored.answer.model_copy(update={"sql": "SELECT 1"}).column_schema is None
    assert restored.answer.model_copy(update={"columns": ["different"]}).column_schema is None
