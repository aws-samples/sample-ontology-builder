"""What an answer read (answer.read): its tables, joins, rules and partitions, read off
the SQL shown to the person and the notes it said, as they may see them."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.firewall import visible
from core.query.read import ReadRule, answer_read
from core.query.sparql import rules_said

sys.path.insert(0, str(Path(__file__).parent))
from test_query import JULY_ASKED, FakeModel
from test_scope_rules import KEPT, REVENUE, WHOLE


def _answered(snapshot, spec, question="매출"):
    def run_sql(table, sql, *checked):
        return QueryResult(columns=["m0"], rows=[["10"]], scanned_bytes=0)

    given = answer(
        question,
        snapshot,
        client=FakeModel(spec.model_dump(mode="json")),
        model_id="m",
        run_sql=run_sql,
        today=date(2026, 7, 30),
    )
    assert given.status == "answered"
    assert given.read is not None
    return given.read


def test_everyone_reads_the_rule_s_parent_table_and_what_it_leaves_out():
    read = _answered(WHOLE, REVENUE)
    assert read.knowledge_version == WHOLE.version
    assert {t.id for t in read.tables} == {"dw.sales", "dw.daily_users"}
    assert read.rules is not None
    [inherited] = [r for r in read.rules if r.how == "inherited"]
    assert inherited.table == "dw.daily_users" and inherited.table_label == "유저"
    assert "Y" in inherited.value
    assert all(r.how != "hidden" for r in read.rules)
    [join] = read.joins
    assert (join.child, join.parent, join.join) == (
        "dw.sales.guid",
        "dw.daily_users.guid",
        "j-users",
    )


@pytest.mark.parametrize("kept", list(KEPT))
def test_a_member_kept_from_a_rule_reads_it_applied_and_neither_it_nor_its_table_named(kept):
    read = _answered(visible(WHOLE, KEPT[kept]), REVENUE)
    assert read.rules == [ReadRule(how="hidden")] or ReadRule(how="hidden") in (read.rules or [])
    assert all(not r.value and not r.table for r in read.rules or [] if r.how == "hidden")
    assert "dw.daily_users" not in {t.id for t in read.tables}
    assert not [j for j in read.joins if "daily_users" in j.child + j.parent]
    assert "hidden_flag_yn" not in read.model_dump_json()


def test_the_partitions_read_are_what_the_sql_keeps_and_how_the_note_says_they_were_chosen():
    read = _answered(WHOLE, REVENUE.model_copy(update={"period": JULY_ASKED}), "2026년 7월 매출")
    by_table = {p.table: (p.key, p.start, p.end, p.how) for p in read.periods}
    # The period is on the payment time, whose lag to the partitions was never measured:
    # every partition is read, and the note says why.
    assert by_table["dw.sales"] == ("base_dt", None, None, "period.lag_unmeasured")
    # The rule reads the users of the newest day.
    assert by_table["dw.daily_users"] == ("base_dt", "2026-07-29", "2026-07-29", "")


def test_ontop_s_rules_are_what_its_rows_views_say():
    sales = WHOLE.table("dw.sales")
    said = rules_said(WHOLE, [sales])
    read = answer_read(WHOLE, "SELECT count(*) FROM dw.sales", said)
    assert read is not None and read.rules
    assert {r.how for r in read.rules} <= {"excluded", "inherited"}
    assert all(r.table for r in read.rules)
    member = visible(WHOLE, KEPT["the user table"])
    hidden = answer_read(member, "SELECT count(*) FROM dw.sales", rules_said(member, [sales]))
    assert hidden is not None and hidden.rules == [ReadRule(how="hidden")]


def test_sql_a_model_wrote_records_its_tables_and_says_nothing_of_rules():
    sql = (
        "SELECT sum(s.amt) FROM dw.sales s JOIN dw.daily_users u ON s.guid = u.guid "
        "WHERE s.base_dt BETWEEN '2026-07-01' AND '2026-07-02'"
    )
    read = answer_read(WHOLE, sql, None)
    assert read is not None and read.rules is None
    assert [(p.table, p.start, p.end) for p in read.periods if p.table == "dw.sales"] == [
        ("dw.sales", "2026-07-01", "2026-07-02")
    ]
    # The user table is read whole: nothing keeps its partitions.
    assert [(p.start, p.end) for p in read.periods if p.table == "dw.daily_users"] == [(None, None)]


def test_an_answer_stored_before_reads_had_none():
    from core.query.answer import Answer

    old = Answer.model_validate({"question": "q", "status": "answered", "knowledge_version": 3})
    assert old.read is None


def test_a_question_s_conditions_are_read_and_the_rules_and_partitions_are_not_among_them():
    from core.query.spec import Condition

    spec = REVENUE.model_copy(
        update={
            "period": JULY_ASKED,
            "filters": [
                Condition(table="dw.sales", column="country_cd", op="in", value=["KR", "JP"])
            ],
        }
    )
    # The question says the codes: a named code the question does not say is refused.
    read = _answered(WHOLE, spec, "2026년 7월 KR, JP 매출")
    said = [(f.table, f.column, f.op, f.values) for f in read.filters]
    assert said == [("dw.sales", "country_cd", "in", ["KR", "JP"])]
    # The rules' columns, the partitions' keys: said as rules and periods, not here.
    assert not [f for f in read.filters if f.column in {"expt_yn", "hidden_flag_yn", "base_dt"}]


@pytest.mark.parametrize("kept", list(KEPT))
def test_a_member_s_conditions_name_no_column_their_rule_hides(kept):
    read = _answered(visible(WHOLE, KEPT[kept]), REVENUE)
    assert "hidden_flag_yn" not in read.model_dump_json()
    assert all(f.table != "dw.daily_users" for f in read.filters)


def test_sql_a_model_wrote_says_its_conditions_as_its_sql_keeps_them():
    sql = (
        "SELECT sum(amt) FROM dw.sales WHERE country_cd = 'KR' AND guid IS NOT NULL "
        "AND NOT country_cd IN ('JP') AND (country_cd = 'US' OR amt > 0) "
        "AND country_cd NOT LIKE 'J%' AND country_cd LIKE 'K%' AND NOT country_cd LIKE 'U%'"
    )
    read = answer_read(WHOLE, sql, None)
    assert read is not None
    said = [(f.column, f.op, f.values) for f in read.filters]
    # A part of an OR keeps no rows alone: not said.
    assert said == [
        ("country_cd", "=", ["KR"]),
        ("guid", "is not null", []),
        ("country_cd", "not in", ["JP"]),
        ("country_cd", "not like", ["J%"]),
        ("country_cd", "like", ["K%"]),
        ("country_cd", "not like", ["U%"]),
    ]
