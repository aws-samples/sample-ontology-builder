import json
import sys
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from application.questions.pins import Pins, TablePin, pinned
from application.questions.scoped_sql import ScopedSql
from core.analysis.athena import QueryResult
from core.knowledge.identifiers import on_source
from core.query import direct
from core.query.answer import answer
from core.query.data_availability import DataUnavailable
from core.query.evaluate import read_only_tables
from core.query.firewall import Refused, guard_sql, source_columns
from core.query.row_policy import protect_row_policies, require_row_policies

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_query import FakeModel
from test_query_semantics import column, join, loaded, snapshot, table

DAY = date(2026, 9, 1)


def sales_knowledge():
    users = table(
        "d.users", [column("uid", "string", "identifier")], role="dimension", key_columns=["uid"]
    )
    sales = table(
        "d.sales",
        [
            column("uid", "string", "identifier"),
            column("amount", "double", "measure"),
            column("cancel", "string", "code", excludes_rows_when="Y", exclusion_scope="row"),
        ],
    )
    return snapshot([users, sales], [join(sales.id, users.id, ("uid", "uid"))])


def runner_for(connections, calls):
    def query(source, *_args, **_kwargs):
        def run(sql):
            calls.append((source.id, str(sql)))
            cursor = connections[source.id].execute(sql)
            return QueryResult(
                [c[0] for c in cursor.description],
                [[None if v is None else str(v) for v in row] for row in cursor.fetchall()],
                0,
            )

        return run

    return SimpleNamespace(
        sources=SimpleNamespace(get=lambda _p, id: SimpleNamespace(id=id)),
        scoped_query=None,
        query_factory=query,
    )


@pytest.mark.parametrize(
    "sql",
    [
        "WITH totals AS (SELECT u.uid, s.amount FROM d.users u LEFT JOIN d.sales s ON s.uid=u.uid) "
        "SELECT SUM(amount) AS total FROM totals",
        "WITH first AS (SELECT u.uid, s.amount AS price FROM d.users u "
        "JOIN d.sales s ON s.uid=u.uid), second AS "
        "(SELECT CAST(price AS DOUBLE) AS revenue FROM first) "
        "SELECT SUM(revenue) AS total FROM second",
        "SELECT SUM(x.revenue) AS total FROM (SELECT s.amount AS revenue "
        "FROM d.users u JOIN d.sales s ON s.uid=u.uid) x",
    ],
)
def test_aggregate_lineage_through_views_preserves_the_sales_row_rule(sql, monkeypatch):
    known = sales_knowledge()
    with loaded(
        known,
        {
            "d.users": [("a",), ("b",)],
            "d.sales": [("a", 10, "N"), ("b", 1000, "Y")],
        },
    ) as db:
        assert db.execute(sql).fetchone()[0] == 1010
        calls = []
        run = ScopedSql.sql_runner(runner_for({"s": db}, calls), "p", known)
        with pytest.raises(Refused):
            run("d.sales", sql)
        monkeypatch.setattr(
            direct, "write_sql", lambda *a, **k: (direct.WrittenSql(answerable=True, sql=sql), {})
        )
        found = direct.answer_directly(
            "매출", known, client=None, model_id="fake", run_sql=run, today=DAY
        )
        assert found.status == "answered" and float(found.rows[0][0]) == 10
        assert len(calls) == 1
        require_row_policies(known, found.sql)


@pytest.mark.parametrize(
    "predicate",
    [
        "EXISTS(SELECT 1 FROM d.users u WHERE u.uid=d.sales.uid)",
        "EXISTS(SELECT 1 FROM d.users u WHERE EXISTS(SELECT 1 FROM d.users v "
        "WHERE v.uid=u.uid AND v.uid=d.sales.uid))",
    ],
)
def test_correlated_references_remain_bound_after_policy_wrapping(predicate):
    known = sales_knowledge()
    sql = f"SELECT SUM(amount) AS total FROM d.sales WHERE {predicate}"
    guard_sql(sql, source_columns(known))
    protected = protect_row_policies(known, sql)
    guard_sql(protected, source_columns(known))
    with loaded(
        known,
        {
            "d.users": [("a",), ("b",)],
            "d.sales": [("a", 10, "N"), ("b", 1000, "Y")],
        },
    ) as db:
        assert db.execute(protected).fetchone()[0] == 10


def daily_knowledge():
    crm = table(
        "d.daily",
        [column("day", "string", "time")],
        role="snapshot",
        temporal_partition_keys=["day"],
        latest_partition={"day": "20261014"},
    ).model_copy(update={"id": "crm_daily", "source_id": "crm"})
    erp = crm.model_copy(deep=True, update={"id": "erp_daily", "source_id": "erp"})
    return snapshot([crm, erp], [])


@pytest.mark.parametrize("empty_source", ["crm", "erp"])
@pytest.mark.parametrize("reverse", [False, True])
def test_availability_is_bound_to_the_executing_source(empty_source, reverse):
    known = daily_knowledge()
    if reverse:
        known.tables.reverse()
    pins = Pins(
        today=DAY,
        tables={
            t.id: TablePin(
                latest_partition=None if t.source_id == empty_source else {"day": "20260831"},
                availability="empty" if t.source_id == empty_source else "known",
                availability_as_of=DAY,
            )
            for t in known.tables
        },
    )
    current = pinned(known, pins)
    calls = []
    with ExitStack() as stack:
        connections = {
            source: stack.enter_context(
                loaded(
                    on_source(known, source),
                    {
                        f"{source}_daily": [
                            ("20261014" if source == empty_source else "20260831",)
                        ],
                    },
                )
            )
            for source in ["crm", "erp"]
        }
        held = runner_for(connections, calls)
        run = ScopedSql.sql_runner(held, "p", current)
        for source in ["crm", "erp"]:
            if source == empty_source:
                with pytest.raises(DataUnavailable):
                    run(f"{source}_daily", "SELECT COUNT(*) FROM d.daily")
            else:
                assert run(f"{source}_daily", "SELECT COUNT(*) FROM d.daily").rows == [["1"]]
        calls.clear()
        found = answer(
            "CRM 단말 수",
            current,
            client=FakeModel(
                {
                    "answerable": True,
                    "measures": [
                        {
                            "table": "crm_daily",
                            "aggregation": "count",
                            "label": "count",
                        }
                    ],
                }
            ),
            model_id="fake",
            run_sql=run,
            today=DAY,
        )
        assert found.status == ("not_answerable" if empty_source == "crm" else "answered")
        assert [s for s, _ in calls] == ([] if empty_source == "crm" else ["crm"])


def test_a_cte_name_does_not_hide_its_qualified_physical_table(monkeypatch):
    known = daily_knowledge().model_copy(update={"tables": [daily_knowledge().table("crm_daily")]})
    other = table("d.other", [column("id", "int", "identifier")]).model_copy(
        update={"source_id": "crm"}
    )
    known.tables.append(other)
    current = pinned(
        known,
        Pins(
            today=DAY,
            tables={
                "crm_daily": TablePin(
                    latest_partition=None, availability="empty", availability_as_of=DAY
                ),
            },
        ),
    )
    sql = "WITH daily AS (SELECT day FROM d.daily) SELECT COUNT(*) FROM daily CROSS JOIN d.other"
    assert read_only_tables(sql) == {"d.daily", "d.other"}
    calls = []
    with loaded(known, {"crm_daily": [("20261014",)], "d.other": [(1,)]}) as db:
        run = ScopedSql.sql_runner(runner_for({"crm": db}, calls), "p", current)
        with pytest.raises(DataUnavailable):
            run("d.other", sql)
        monkeypatch.setattr(
            direct, "write_sql", lambda *a, **k: (direct.WrittenSql(answerable=True, sql=sql), {})
        )
        found = direct.answer_directly(
            "단말 수", current, client=None, model_id="fake", run_sql=run, today=DAY
        )
        assert found.status == "not_answerable" and not calls


@pytest.mark.parametrize("kind", ["evaluation", "probe"])
def test_stored_report_replay_retains_the_clock_that_prevented_a_query(kind, tmp_path):
    from application.questions.evaluation import EvalCase, StoredResult, evaluate, gold_key
    from application.questions.probe import probe
    from application.questions.replay import cases_of, replay
    from core.query.engines import ReplayEngine
    from core.query.shapes import SHAPES
    from core.query.spec import QuerySpec

    known = on_source(daily_knowledge(), "crm")
    other = table("d.other", [column("id", "int", "identifier")]).model_copy(
        update={"source_id": "crm"}
    )
    known.tables.append(other)
    fixed = Pins(
        today=DAY,
        tables={
            "crm_daily": TablePin(
                latest_partition=None, availability="empty", availability_as_of=DAY
            ),
            "d.other": TablePin(availability="known", availability_as_of=DAY),
        },
    )
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {
                    "table": "crm_daily",
                    "aggregation": "count",
                    "label": "count",
                }
            ],
        }
    )
    calls = []
    with loaded(known, {"crm_daily": [("20261014",)], "d.other": [(1,)]}) as db:
        held = runner_for({"crm": db}, calls)

        @dataclass
        class Harness:
            model_id: str = "fake"
            review: bool = False
            split_questions: bool = False

            def snapshot(self, *_):
                return known

            def pin(self, *_):
                return fixed.model_copy(deep=True)

            def sql_runner(self, project, knowledge):
                return ScopedSql.sql_runner(held, project, knowledge)

            def read_with(self, project, scope, knowledge, text):
                return knowledge

            def ask(self, project, text, knowledge, *, pins=None, engine=None, **kwargs):
                knowledge = pinned(knowledge, pins) if pins is not None else knowledge
                return answer(
                    text,
                    knowledge,
                    client=FakeModel(spec.model_dump()),
                    model_id="fake",
                    engine=engine or ReplayEngine(spec),
                    run_sql=self.sql_runner(project, knowledge),
                    today=DAY,
                )

        runner = Harness()
        if kind == "evaluation":
            sql = "SELECT COUNT(*) AS count FROM d.other"
            case = EvalCase(
                id="no-data",
                question="과거 단말 수",
                gold_sql=sql,
                as_of=DAY,
                gold_result=StoredResult(columns=["count"], rows=[["1"]]),
                gold_result_for=gold_key(sql, DAY),
            )
            report = evaluate(runner, known.project_id, [case], workers=1, today=DAY)
            assert report.cases[0].status == "not_answerable"
        else:
            report = probe(
                runner, known.project_id, workers=1, questions={SHAPES[0][0]: "과거 단말 수"}
            )
            assert next(s for s in report.shapes if s.question).kind == "not_answerable"
        path = tmp_path / f"{kind}.json"
        path.write_text(report.model_dump_json())
        cases = cases_of(json.loads(path.read_text()))
        assert len(cases) == 1
        assert cases[0].pins.tables["crm_daily"].availability == "empty"
        assert cases[0].pins.tables["crm_daily"].latest_partition is None
        found = replay(runner, known.project_id, cases, workers=1)
        assert found.cases[0].status == "not_answerable"
        assert found.cases[0].same_spec is True
        assert all("daily" not in sql for _, sql in calls)
