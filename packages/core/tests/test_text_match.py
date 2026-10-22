"""A text's containment is read whatever its letters' case on every path (2026-10-22,
Synthea: '%Diabetes%' missed "... due to type 2 diabetes mellitus", 6 patients for 8)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.query.direct import answer_directly
from core.query.text_match import insensitive_like

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel


@pytest.mark.parametrize(
    ("sql", "lowered"),
    [
        (
            "SELECT count(*) FROM t WHERE d LIKE '%Diabetes%'",
            "LOWER(d) LIKE LOWER('%Diabetes%')",
        ),
        ("SELECT 1 FROM t WHERE NOT d LIKE '%a%'", "NOT LOWER(d) LIKE LOWER('%a%')"),
        ("SELECT 1 FROM t WHERE strpos(d, 'Diabetes') > 0", "STRPOS(LOWER(d), LOWER('Diabetes'))"),
    ],
)
def test_sql_a_model_wrote_reads_a_containment_whatever_the_case(sql, lowered):
    assert lowered in insensitive_like(sql)


def test_an_exact_value_and_sql_of_no_containment_are_left_as_written():
    exact = "SELECT 1 FROM t WHERE code = 'E11' AND d IN ('A', 'b')"
    assert insensitive_like(exact) == exact
    lowered = "SELECT 1 FROM t WHERE LOWER(d) LIKE LOWER('%a%')"
    assert insensitive_like(lowered) == lowered


def test_the_sql_path_runs_its_containment_whatever_the_case():
    written = "SELECT COUNT(*) AS n FROM dw.sales WHERE country_cd LIKE '%Kr%'"
    model = FakeModel({"answerable": True, "sql": written, "reason": "r"})
    ran: list[str] = []

    def run(table, sql, *checked):
        ran.append(sql)
        return QueryResult(["n"], [["3"]], 0)

    answer_directly(
        "한국 매출 건수", SNAPSHOT, client=model, model_id="m", run_sql=run,
        today=date(2026, 9, 30),
    )  # fmt: skip
    assert ran and "LOWER(" in ran[0] and "LIKE LOWER('%Kr%')" in ran[0]


def test_an_answer_says_the_values_a_containment_matched_and_those_inside_other_words():
    """'당뇨병' read as '%diabetes%': the answer lists the descriptions it counted, and
    says "Prediabetes" was among them, the word inside another (2026-10-22: 8 patients
    with diabetes, 35 with prediabetes)."""
    from test_query_semantics import _ran, column, loaded, snapshot, table

    from core.query.answer import answer
    from core.query.spec import Condition, Measure, QuerySpec

    known = snapshot(
        [
            table(
                "dw.conditions",
                [
                    column("patient", "string", "identifier"),
                    column("description", "string", "attribute"),
                ],
            )
        ]
    )
    rows = {
        "dw.conditions": [
            ("p1", "Diabetes mellitus type 2 (disorder)"),
            ("p2", "Neuropathy due to type 2 diabetes mellitus (disorder)"),
            ("p3", "Prediabetes (finding)"),
            ("p4", "Hypertension (disorder)"),
        ]
    }
    db = loaded(known, rows)
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.conditions", column="patient", aggregation="count_distinct",
                    label="환자 수")
        ],
        filters=[Condition(table="dw.conditions", column="description", op="like",
                           value="%Diabetes%")],
    )  # fmt: skip
    found = answer(
        "당뇨병 환자 수", known, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=lambda _t, sql, *c: QueryResult(
            ["m0"], [[str(v) for v in r] for r in _ran(db, sql)], 0
        ),
        today=date(2026, 10, 22),
    )  # fmt: skip
    assert found.status == "answered" and found.rows == [["3"]]
    [matched] = [n for n in found.notes if n.code == "filter.matched_values"]
    assert matched.params["n"] == "3" and "Prediabetes (finding)" in matched.text
    [inside] = [n for n in found.notes if n.code == "filter.matched_within_word"]
    assert inside.params["values"] == "Prediabetes (finding)"
