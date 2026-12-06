"""A question about a row a column of the same table names (who reports to Nancy: an
employee's reports_to, a join of the employee table to itself) is never asked back by
the spec path, which reads no such role: a later path, writing SQL, answers. Synthetic
tables only."""

import sys
from datetime import date
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
from test_query import FakeModel
from test_query_semantics import _ran, column, join, snapshot, table

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.direct import answer_directly
from core.query.path import Path as AnswerPath

TODAY = date(2026, 10, 25)
SQL = (
    "SELECT e.first_name FROM tpch.employee e JOIN tpch.employee m "
    "ON e.reports_to = m.employee_id WHERE m.first_name = 'Nancy' ORDER BY 1"
)


def staff(*, self_join: bool = True):
    db = duckdb.connect()
    db.execute("CREATE SCHEMA tpch")
    db.execute(
        "CREATE TABLE tpch.employee AS SELECT * FROM (VALUES (1, 'Andrew', NULL), "
        "(2, 'Nancy', 1), (3, 'Jane', 2), (4, 'Margaret', 2)) t(employee_id, first_name, "
        "reports_to)"
    )
    employee = table(
        "tpch.employee",
        [
            column("employee_id", "bigint", "identifier"),
            column("first_name", "string", "attribute", values=["Andrew", "Nancy", "Jane"]),
            column("reports_to", "bigint", "identifier"),
        ],
        role="dimension",
        label="직원",
        key_columns=["employee_id"],
        key_verified=True,
    )
    joins = [join("tpch.employee", "tpch.employee", ("reports_to", "employee_id"))]
    known = snapshot([employee], joins if self_join else [])

    def run_sql(table_id, sql, *rest):
        rows = [[None if v is None else str(v) for v in row] for row in _ran(db, sql)]
        return QueryResult(["first_name"], rows, 0)

    return known, run_sql


ASKED = {
    "answerable": False,
    "reason": "Nancy가 누구인지 확인이 필요합니다.",
    "clarify": {
        "kind": "term",
        "term": "Nancy",
        "question": "Nancy가 직원 중 누구를 가리키나요?",
        "options": [
            {
                "label": "이름이 Nancy인 직원",
                "description": "이름이 Nancy인 직원에게 보고하는 직원",
                "meaning": "Nancy는 이름이 Nancy인 직원이다.",
                "refers": [
                    {"table": "tpch.employee", "column": "first_name", "values": ["Nancy"]},
                    {"table": "tpch.employee", "column": "reports_to", "values": []},
                ],
            }
        ],
    },
}


def asked(known, run_sql):
    def direct(q, snap, periods):
        return answer_directly(
            q,
            snap,
            client=FakeModel({"answerable": True, "sql": SQL}),
            model_id="fake",
            run_sql=run_sql,
            today=TODAY,
            periods=periods,
        )

    return answer(
        "Nancy에게 보고하는 직원은 누구야?",
        known,
        client=FakeModel(ASKED),
        model_id="fake",
        run_sql=run_sql,
        today=TODAY,
        later=[AnswerPath("direct", direct)],
    )


def test_a_question_back_through_a_self_join_falls_to_a_path_writing_sql():
    got = asked(*staff())
    assert got.status == "answered" and got.engine == "direct"
    assert got.rows == [["Jane"], ["Margaret"]]
    [fell] = got.fallthrough
    assert (fell.shape, fell.code) == ("join.self_role", "gate.join.self_role")


def test_without_the_self_join_the_question_back_is_asked_as_before():
    got = asked(*staff(self_join=False))
    assert got.status == "needs_clarification"


def test_a_pick_between_two_people_of_one_name_is_still_asked():
    # Two employees named Nancy: which one is the person's to say, through the role or not.
    two = {
        **ASKED,
        "clarify": {
            **ASKED["clarify"],
            "question": "Nancy가 두 명입니다. 어느 Nancy인가요?",
            "options": [
                {
                    "label": f"Nancy ({dept})",
                    "description": f"{dept} 부서의 Nancy에게 보고하는 직원",
                    "meaning": f"{dept} 부서의 Nancy",
                    "refers": [
                        {"table": "tpch.employee", "column": "employee_id", "values": [key]},
                        {"table": "tpch.employee", "column": "reports_to", "values": []},
                    ],
                }
                for dept, key in (("North", "2"), ("South", "5"))
            ],
        },
    }
    known, run_sql = staff()
    got = answer(
        "Nancy가 두 명인데, 한 명을 골라 그 직원에게 보고하는 직원만 보여줘",
        known,
        client=FakeModel(two),
        model_id="fake",
        run_sql=run_sql,
        today=TODAY,
    )
    assert got.status == "needs_clarification"
    assert len(got.clarification.options) == 2
