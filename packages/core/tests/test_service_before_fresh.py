"""An invalid service plan is repaired before measuring any data clocks."""

from datetime import date

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge
from core.query.answer import answer
from core.query.engines import Authored
from core.query.spec import Clarification, Measure, Option, QuerySpec
from packages.core.tests.test_requested_service import known, spec


def execute(plans, *, aliases=None):
    snapshot = known()
    snapshot.table_aliases = aliases or {}
    alpha = snapshot.table("d.alpha")
    alpha.columns.append(ColumnKnowledge(name="load_day", type="string", role="time"))
    alpha.temporal_partition_keys = ["load_day"]
    alpha.latest_partition = {"load_day": "2026-09-01"}
    events = []
    statements = []
    requests = []

    class Scripted:
        name = "scripted"

        def author(self, request):
            requests.append(request)
            events.append("intent")
            return Authored(plans[min(len(requests) - 1, len(plans) - 1)], {})

    def fresh(over):
        events.append("fresh")
        return over.model_copy(
            update={
                "tables": [
                    table.model_copy(update={"latest_partition": {"load_day": "2026-10-01"}})
                    if table.id == "d.alpha"
                    else table
                    for table in over.tables
                ]
            }
        )

    def query(_table, sql, *_args, **_kwargs):
        events.append("sql")
        statements.append(sql)
        return QueryResult(["rate"], [["0.5"]], 0)

    result = answer(
        "Alpha 정책 성공률은?",
        snapshot,
        engine=Scripted(),
        client=None,
        model_id="scripted",
        run_sql=query,
        fresh=fresh,
        today=date(2026, 10, 31),
    )
    return result, events, statements, requests


@pytest.mark.parametrize(
    "wrong",
    [
        spec("bravo"),
        QuerySpec(
            answerable=False,
            clarify=Clarification(
                term="정책 성공률",
                question="Which rate?",
                options=[Option(label="Bravo", refers=[{"table": "d.bravo"}])],
            ),
        ),
    ],
    ids=["metric", "clarification"],
)
def test_wrong_service_is_repaired_before_the_first_clock_read(wrong):
    result, events, statements, requests = execute([wrong, spec("alpha")])
    assert result.status == "answered", result.message
    assert events == ["intent", "intent", "fresh", "sql"]
    assert requests[1].failed is not None
    assert "explicitly selected" in requests[1].failed[1]
    assert all('"bravo"' not in sql for sql in statements)
    assert "2026-10-01" in statements[0] and "2026-09-01" not in statements[0]


def test_repeated_wrong_service_never_refreshes_or_queries():
    result, events, statements, _ = execute([spec("bravo")])
    assert result.status == "not_answerable"
    assert result.refusal.code == "service.scope_mismatch"
    assert events == ["intent", "intent"] and statements == []


def test_valid_first_service_keeps_refresh_before_execution():
    result, events, statements, _ = execute([spec("alpha")])
    assert result.status == "answered", result.message
    assert events == ["intent", "fresh", "sql"]
    assert "2026-10-01" in statements[0] and "2026-09-01" not in statements[0]


def test_legacy_alias_is_resolved_before_rejecting_the_wrong_service():
    wrong = QuerySpec(
        answerable=True,
        measures=[Measure(table="legacy.bravo", aggregation="count", label="count")],
    )
    result, events, _, requests = execute(
        [wrong, spec("alpha")], aliases={"legacy.bravo": "d.bravo"}
    )
    assert result.status == "answered", result.message
    assert events == ["intent", "intent", "fresh", "sql"]
    assert requests[1].failed[0].measures[0].table == "d.bravo"
