"""A text's containment is read whatever its letters' case, a term contained as a word
of the text, on every path; where some values hold the term only inside a longer word,
the question is asked back with a count for each reading (2026-10-22, Synthea: '%Diabetes%'
missed "... type 2 diabetes mellitus", then '%diabetes%' counted "Prediabetes": 6, then
35, for 8)."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.direct import answer_directly
from core.query.spec import Condition, Measure, QuerySpec
from core.query.text_match import insensitive_like
from core.query.words import is_word_of

sys.path.insert(0, str(Path(__file__).parent))
from test_query import SNAPSHOT, FakeModel
from test_query_semantics import _ran, column, loaded, snapshot, table

WORD = r"'(^|[^\p{L}\p{N}])diabetes([^\p{L}\p{N}]|$)'"


@pytest.mark.parametrize(
    ("sql", "read"),
    [
        ("SELECT count(*) FROM t WHERE d LIKE '%Diabetes%'", f"REGEXP_LIKE(LOWER(d), {WORD})"),
        # Review c550633f2 C4: one side in UPPER, the other lowered, matched none.
        ("SELECT 1 FROM t WHERE UPPER(d) LIKE '%DIABETES%'", f"REGEXP_LIKE(LOWER(d), {WORD})"),
        ("SELECT 1 FROM t WHERE NOT d LIKE '%당뇨%'", "NOT LOWER(d) LIKE LOWER('%당뇨%')"),
        ("SELECT 1 FROM t WHERE d LIKE 'E11%'", "LOWER(d) LIKE LOWER('E11%')"),
        ("SELECT 1 FROM t WHERE strpos(upper(d), 'X') > 0", "STRPOS(LOWER(d), LOWER('X'))"),
    ],
)
def test_sql_a_model_wrote_reads_a_containment_whatever_the_case(sql, read):
    assert read in insensitive_like(sql)


def test_an_exact_value_and_a_lowered_containment_are_left_as_written():
    exact = "SELECT 1 FROM t WHERE code = 'E11' AND d IN ('A', 'b')"
    assert insensitive_like(exact) == exact
    lowered = "SELECT 1 FROM t WHERE LOWER(d) LIKE LOWER('E%')"
    assert insensitive_like(lowered) == lowered


@pytest.mark.parametrize(
    ("term", "text", "word"),
    [
        ("diabetes", "Diabetes mellitus type 2 (disorder)", True),
        ("diabetes", "Neuropathy due to type 2 diabetes mellitus", True),
        ("diabetes", "Prediabetes (finding)", False),
        ("diabetes", "Diabetic retinopathy", False),
        ("당뇨", "제2형 당뇨병", True),  # a script without spaces: contained
    ],
)
def test_a_term_is_a_word_at_a_boundary_of_any_script(term, text, word):
    assert is_word_of(term, text) is word


def test_the_sql_path_runs_its_containment_as_a_word_whatever_the_case():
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
    assert ran and "REGEXP_LIKE(LOWER(country_cd)" in ran[0]


CONDITIONS = snapshot(
    [
        table(
            "dw.conditions",
            [
                column("patient", "string", "identifier"),
                column("customer", "string", "code"),
                column("description", "string", "attribute"),
            ],
        )
    ]
)
ROWS = {
    "dw.conditions": [
        ("p1", "A", "Diabetes mellitus type 2 (disorder)"),
        ("p2", "A", "Neuropathy due to type 2 diabetes mellitus (disorder)"),
        ("p3", "A", "Prediabetes (finding)"),
        ("p4", "A", "Prediabetes (finding)"),
        ("p5", "A", "Diabetic retinopathy (disorder)"),
        ("p6", "A", "Hyperglycemia (disorder)"),
        ("p7", "B", "Prediabetes (finding)"),
        ("p8", "A", "제2형 당뇨병"),
    ]
}


def _asked(question: str, pattern: str, customer: str | None = None, chosen=()):
    db = loaded(CONDITIONS, ROWS)
    filters = [Condition(table="dw.conditions", column="description", op="like", value=pattern)]
    if customer:
        filters.append(Condition(table="dw.conditions", column="customer", op="=", value=customer))
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(table="dw.conditions", column="patient", aggregation="count_distinct",
                    label="환자 수")
        ],
        filters=filters,
    )  # fmt: skip
    ran: list[str] = []

    def run(_t, sql, *c):
        ran.append(sql)
        return QueryResult(
            ["m0"], [[None if v is None else str(v) for v in r] for r in _ran(db, sql)], 0
        )

    found = answer(
        question, CONDITIONS, client=FakeModel(spec.model_dump(mode="json")), model_id="m",
        run_sql=run, today=date(2026, 10, 22), chosen=chosen,
    )  # fmt: skip
    return found, ran


def test_values_holding_the_term_only_inside_a_longer_word_are_asked_with_each_count():
    found, _ = _asked("당뇨병 환자 수", "%diabetes%")
    assert found.status == "needs_clarification" and found.rows == []
    words, held = found.clarification.options
    assert "(2)" in words.label and words.refers[0].values == [
        "Diabetes mellitus type 2 (disorder)",
        "Neuropathy due to type 2 diabetes mellitus (disorder)",
    ]
    # Over every customer's rows: p3, p4 and p7 hold prediabetes.
    assert "(5:" in held.label and "Prediabetes (finding)" in held.label
    assert "Prediabetes (finding)" in held.refers[0].values
    assert "Diabetic retinopathy (disorder)" not in held.refers[0].values  # no "diabetes"


def test_the_values_are_read_over_the_answer_s_own_rows():
    """Review c550633f2 C6: the probe kept the like alone; customer B's prediabetes was
    said of customer A's answer. Customer B alone holds none as a word: no option of
    words, the reading of the rows asked is the one held."""
    found, ran = _asked("고객 A 당뇨병 환자 수", "%diabetes%", customer="A")
    words, held = found.clarification.options
    assert "(2)" in words.label and "(4:" in held.label
    assert all("customer" in sql for sql in ran)


def test_a_term_no_value_holds_inside_a_longer_word_is_answered_and_its_values_said():
    found, _ = _asked("고혈당 환자 수", "%hyperglycemia%")
    assert found.status == "answered" and found.rows == [["1"]]
    [said] = [n for n in found.notes if n.code == "filter.matched_values"]
    assert said.params["n"] == "1" and "Hyperglycemia (disorder)" in said.text


def test_a_term_of_a_script_without_spaces_is_contained():
    found, _ = _asked("당뇨병 환자 수", "%당뇨%")
    assert found.status == "answered" and found.rows == [["1"]]


def test_a_reading_picked_is_counted_as_its_exact_values():
    from core.query.matched_values import chosen_marker
    from core.query.spec import TermRef

    picked = TermRef(
        table="dw.conditions", column="description",
        values=["Diabetes mellitus type 2 (disorder)",
                "Neuropathy due to type 2 diabetes mellitus (disorder)"],
    )  # fmt: skip
    found, _ = _asked("당뇨병 환자 수", "%diabetes%", chosen=(chosen_marker(picked),))
    assert found.status == "answered" and found.rows == [["2"]]
    assert "filter.matched_picked" in {n.code for n in found.notes}
