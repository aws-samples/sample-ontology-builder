"""A metric whose own filter keeps only the rows a rule of its table leaves out of every
figure (a count of the excluded users, on a table whose rule excludes them) is 0 by
construction. It is said by its code wherever its SQL is written: a publish marks it
invalid, both compilers refuse it, and the direct catalog leaves it out. Decided on the
filter and the column's rule alone (knowledge.sql.rule_only), never by names."""

import logging
import sys
from datetime import date
from pathlib import Path

import pytest

from knoria_core.analysis.athena import QueryResult
from knoria_core.knowledge.model import Filter, MetricKnowledge
from knoria_core.knowledge.sql import RuleOnly, metric_sql, rule_only
from knoria_core.knowledge.verify import verify_changed, verify_metrics
from knoria_core.query import direct
from knoria_core.query import plan as plan_compiler
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.spec import Condition, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import column, run, snapshot, table

MEMBERS = table(
    "x.members",
    [
        column("uid", "string", "identifier"),
        column("flag", "string", "code", excludes_rows_when="T"),
        column("tier", "string", "code"),
    ],
    role="dimension",
)


def metric(*filters: Filter) -> MetricKnowledge:
    return MetricKnowledge(
        id="x.members.counted",
        name="counted",
        label="센 회원",
        table="x.members",
        aggregation="count_distinct",
        target_column="uid",
        filters=list(filters),
        time_column=None,
    )


ONLY_RULED = metric(Filter(column="flag", op="=", value="T"))
KNOWN = snapshot([MEMBERS], metrics=[ONLY_RULED])


@pytest.mark.parametrize(
    "filters, only",
    [
        ([Filter(column="flag", op="=", value="T")], True),
        ([Filter(column="flag", op="in", value=["T"])], True),
        (
            [Filter(column="tier", op="=", value="A"), Filter(column="flag", op="=", value="T")],
            True,
        ),
        ([Filter(column="flag", op="in", value=["T", "U"])], False),  # U's rows are counted
        ([Filter(column="flag", op="!=", value="T")], False),
        ([Filter(column="flag", op="=", value="U")], False),
        ([Filter(column="tier", op="=", value="T")], False),  # no rule on that column
        ([], False),
    ],
)
def test_a_metric_counts_only_ruled_out_rows_when_a_filter_keeps_the_rule_s_value_alone(
    filters, only
):
    found = rule_only(KNOWN, metric(*filters))
    assert (found is not None) is only
    if found is not None:
        assert (found.code, found.column, found.value) == ("metric.rule_only", "flag", "T")


ROWS = {"x.members": [("u1", "T", "A"), ("u2", "T", "B"), ("u3", None, "A"), ("u4", "N", "B")]}


def test_its_figure_is_0_whatever_the_data_which_is_why_it_is_refused():
    # The same count written ad hoc: two members carry the flag, and none is counted.
    asked = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="x.members",
                aggregation="count_distinct",
                column="uid",
                label="센 회원",
                filters=[Condition(table="x.members", column="flag", op="=", value="T")],
            )
        ],
    )
    assert run(KNOWN, asked, ROWS) == [(0,)]


def test_its_sql_is_a_coded_error():
    with pytest.raises(RuleOnly) as raised:
        metric_sql(KNOWN, ONLY_RULED)
    assert raised.value.code == "metric.rule_only"


def test_a_publish_marks_it_invalid_by_the_code_whichever_check_reaches_it():
    fine = lambda sql: QueryResult(["n"], [["1"]], 0)  # noqa: E731
    [checked] = verify_metrics(KNOWN, fine).metrics
    assert checked.status == "invalid"
    assert checked.problems[0].startswith("[metric.rule_only]")
    # One identical to what the analysis verified, published before this check: too.
    [kept] = verify_changed(KNOWN, KNOWN, fine).metrics
    assert kept.status == "invalid" and kept.problems[0].startswith("[metric.rule_only]")


SPEC = QuerySpec(answerable=True, measures=[Measure(metric=ONLY_RULED.id, label="센 회원")])


def test_both_compilers_refuse_a_published_one_by_the_code():
    with pytest.raises(CompileError, match=r"^\[metric\.rule_only\].*늘 0"):
        compile_spec(KNOWN, SPEC)
    with pytest.raises(plan_compiler.PlanRefusal) as raised:
        plan_compiler.compile_plan(KNOWN, SPEC, today_is=date(2026, 10, 1))
    assert raised.value.code == "metric.rule_only"
    # Both say the same words: why it is 0, and what would count those rows.
    said = raised.value.text
    assert "규칙 아래에서는 늘 0" in said and "규칙의 적용 범위" in said
    with pytest.raises(CompileError) as phase1:
        compile_spec(KNOWN, SPEC)
    assert said in str(phase1.value)


def test_the_direct_catalog_leaves_it_out_and_says_so(caplog):
    caplog.set_level(logging.WARNING, logger="knoria_core.query.direct")
    assert direct.catalog(KNOWN)["metrics"] == []
    assert f"metric.rule_only metric={ONLY_RULED.id}" in caplog.text
