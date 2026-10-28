"""A question back of rows outside the default, settled by the question's other parts
(application/questions/outside_parts.py; 2026-10-29: a license found within the default
in one region's table was asked back of the other region's, "0건 / 1건").

Synthetic region copies of one licenses table, by hand (customer-a the default):
    EU: LIC-NAME-0002 customer-a (remaining 236), LIC-NAME-0007 customer-b
    US: LIC-NAME-0002 customer-b (remaining 900), LIC-NAME-0007 customer-b
"""

import sys
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest
from mcp_contract.views import answer_view

from application.questions.agent_loop import earlier_results, person_asked
from application.questions.agent_models import ToolCall
from application.questions.outside_parts import settled, settled_by
from core.analysis.athena import QueryResult
from core.knowledge.model import TermKnowledge, TermRef
from core.query.answer import answer
from core.query.direct import answer_directly
from core.query.path import Path as AnswerPath

sys.path.insert(0, str(Path(__file__).parents[2] / "core" / "tests"))
from test_default_filter import Writing
from test_query_semantics import column, snapshot, table

DAY = date(2026, 10, 29)
REGIONS = ("eu", "us")
SQL = (
    "SELECT name, remaining FROM dw.licenses_{region} "
    "WHERE name = '{name}' AND customer_id = 'customer-a'"
)


def known():
    columns = [
        column("name", "string", "identifier", label="라이선스 이름"),
        column("customer_id", "string", "identifier", label="고객사"),
        column("remaining", "bigint", "measure", label="잔여 수량"),
    ]
    return snapshot(
        [table(f"dw.licenses_{r}", columns, role="dimension") for r in REGIONS],
        terms=[
            TermKnowledge(
                term="우리 회사",
                meaning="현재 고객",
                refers=[
                    TermRef(table=f"dw.licenses_{r}", column="customer_id", values=["customer-a"])
                    for r in REGIONS
                ],
                default_filter=True,
                source="test",
                added_by="tester",
                added_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        ],
    )


@pytest.fixture
def database():
    with duckdb.connect() as db:
        db.execute("CREATE SCHEMA dw")
        rows = {
            "eu": [("LIC-NAME-0002", "customer-a", 236), ("LIC-NAME-0007", "customer-b", 5)],
            "us": [("LIC-NAME-0002", "customer-b", 900), ("LIC-NAME-0007", "customer-b", 7)],
        }
        for region, kept in rows.items():
            db.execute(
                f"CREATE TABLE dw.licenses_{region}(name VARCHAR, customer_id VARCHAR, "
                "remaining BIGINT)"
            )
            db.executemany(f"INSERT INTO dw.licenses_{region} VALUES (?, ?, ?)", kept)
        yield db


def part(database, region, name):
    """One region's part of the question, answered on its own as a split's part is, and
    as the agent reads it (the question's view)."""

    def run_sql(_table, sql, *_checked, **_limits):
        found = database.execute(str(sql))
        return QueryResult(
            [c[0] for c in found.description],
            [[None if v is None else str(v) for v in row] for row in found.fetchall()],
            0,
        )

    model = Writing(SQL.format(region=region, name=name))

    def direct(q, seen, periods):
        return answer_directly(q, seen, client=model, model_id="m", run_sql=run_sql, today=DAY)

    given = answer(
        f"{region.upper()} 라이선스 {name}의 잔여 수량",
        known(),
        client=model,
        model_id="m",
        run_sql=run_sql,
        today=DAY,
        later=[AnswerPath("direct", direct)],
        part=True,
    )
    question = {"id": f"q-{region}", "status": given.status, "answer": given.model_dump()}
    return given, answer_view("p", question)


def test_each_part_alone_asks_where_it_found_nothing(database):
    found, _ = part(database, "eu", "LIC-NAME-0002")
    asked, _ = part(database, "us", "LIC-NAME-0002")
    assert found.status == "answered" and found.rows == [["LIC-NAME-0002", "236"]]
    assert asked.status == "needs_clarification"  # alone, the US part knows no sibling


def test_an_entity_one_region_found_within_the_default_is_answered_not_asked(database):
    _, eu = part(database, "eu", "LIC-NAME-0002")
    _, us = part(database, "us", "LIC-NAME-0002")
    parts = settled([eu, us])
    assert [p["status"] for p in parts] == ["answered", "answered"]
    assert parts[0] == eu and parts[0]["rows"] == [["LIC-NAME-0002", "236"]]
    assert "clarification" not in parts[1] and parts[1]["rows"] == []
    assert "LIC-NAME-0002" in parts[1]["message"] and "다른 부분" in parts[1]["message"]
    # No "0건" beside a part that holds the row: nothing is asked of the split at all.
    assert person_asked({"status": "split", "part_results": parts}) is None


def test_asked_when_no_part_found_it_within_the_default(database):
    _, eu = part(database, "eu", "LIC-NAME-0007")
    _, us = part(database, "us", "LIC-NAME-0007")
    parts = settled([eu, us])
    assert [p["status"] for p in parts] == ["needs_clarification"] * 2
    asked = person_asked({"status": "split", "part_results": parts})
    assert asked is not None and asked["term"] == "LIC-NAME-0007"


def test_an_earlier_data_question_of_the_turn_settles_a_later_ask(database):
    """Not split: the agent asked each region apart, in one turn."""
    _, eu = part(database, "eu", "LIC-NAME-0002")
    _, us = part(database, "us", "LIC-NAME-0002")
    first = ToolCall(id="c1", name="ask", arguments={}, question_id="q-eu", result=eu)
    second = ToolCall(id="c2", name="ask", arguments={}, question_id="q-us")

    turn = SimpleNamespace(calls=[first, second])
    settled_us = settled_by(us, earlier_results(turn, second))
    assert settled_us["status"] == "answered" and person_asked(settled_us) is None
    # Another tool's result (not a data question) settles nothing.
    other = ToolCall(id="c0", name="list_metrics", arguments={}, result=eu)

    assert settled_by(us, earlier_results(SimpleNamespace(calls=[other, second]), second)) == us
