"""What a ratio an answer computes divides by, read off its SQL (query/ratios.py), and said
in the answer's read on every path: "X인 Y의 비율" over every Y and over a part of them
are two answers, and the read tells them apart whatever the question's words."""

import pytest
from sqlglot import exp
from test_query_semantics import column, compiled, join, snapshot, table

from core.knowledge.model import MetricKnowledge
from core.query.exact_numbers import decimal_round
from core.query.ratios import ratios
from core.query.read import answer_read
from core.query.spec import Dimension, Measure, QuerySpec

VISITS = table(
    "club.visits",
    [
        column("visit_id", "string", "identifier"),
        column("visit_dt", "date", "time"),
        column("member_id", "string", "identifier"),
        column("site_cd", "string", "code"),
        column("fee", "double", "measure"),
    ],
    grain_columns=["visit_id"],
    key_columns=["visit_id"],
    key_verified=True,
)
MEMBERS = table(
    "club.members",
    [column("member_id", "string", "identifier"), column("site_cd", "string", "code")],
    role="dimension",
    label="회원",
    grain_columns=["member_id"],
    key_columns=["member_id"],
    key_verified=True,
)
VISITORS = MetricKnowledge(
    id="club.visits.visitors",
    name="visitors",
    label="방문자 수",
    table="club.visits",
    aggregation="count_distinct",
    target_column="member_id",
    time_column="visit_dt",
)
PER_VISITOR = MetricKnowledge(
    id="club.visits.fee_per_visitor",
    name="fee_per_visitor",
    label="방문자당 요금",
    table="club.visits",
    aggregation="sum",
    target_column="fee",
    time_column="visit_dt",
    divide_by=VISITORS.id,
)
SNAPSHOT = snapshot(
    [VISITS, MEMBERS], [join("club.visits", "club.members", ("member_id", "member_id"))]
)

# "두 번 이상 방문한 회원의 비율", read over the members who visited.
AMONG_VISITORS = """
SELECT site_cd,
  CAST(COUNT(DISTINCT CASE WHEN n >= 2 THEN member_id END) AS DOUBLE)
    / NULLIF(COUNT(DISTINCT member_id), 0) AS share
FROM (SELECT site_cd, member_id, COUNT(*) AS n FROM club.visits GROUP BY site_cd, member_id) v
GROUP BY site_cd"""
# The same question over every member: the members listed, those with no visit too.
OVER_MEMBERS = """
WITH m AS (SELECT site_cd, COUNT(DISTINCT member_id) AS members FROM club.members
  GROUP BY site_cd),
r AS (SELECT site_cd, COUNT(*) AS repeat FROM (SELECT site_cd, member_id FROM club.visits
  GROUP BY site_cd, member_id HAVING COUNT(*) >= 2) x GROUP BY site_cd)
SELECT m.site_cd, CAST(COALESCE(r.repeat, 0) AS DOUBLE) / m.members AS share
FROM m LEFT JOIN r ON r.site_cd = m.site_cd"""


def test_a_share_over_those_who_did_divides_by_the_visits_rows():
    [found] = ratios(AMONG_VISITORS)
    assert found.column == "share"
    assert found.denominator.model_dump(exclude_defaults=True) == {
        "aggregation": "count_distinct",
        "column": "club.visits.member_id",
        "tables": ["club.visits"],
        "rows_from": "club.visits",
    }
    assert found.numerator.condition == "n >= 2"


def test_a_share_over_every_member_divides_by_the_members_listed():
    [found] = ratios(OVER_MEMBERS)
    assert found.denominator.model_dump(exclude_defaults=True) == {
        "aggregation": "count_distinct",
        "column": "club.members.member_id",
        "tables": ["club.members"],
        "rows_from": "club.members",
    }
    # Followed through the CTE and its subquery: the rows counted twice or more.
    assert found.numerator.tables == ["club.visits"]
    assert found.numerator.condition == "COUNT(*) >= 2"


def test_a_percentage_a_rounding_and_a_scalar_subquery_are_divisions_too():
    [pct] = ratios("SELECT ROUND(100.0 * SUM(fee) / COUNT(*), 1) AS p FROM club.visits")
    assert (pct.denominator.aggregation, pct.denominator.tables) == ("count", ["club.visits"])
    [sub] = ratios(
        "SELECT (SELECT COUNT(*) FROM club.visits) * 1.0 / (SELECT COUNT(*) FROM club.members) AS r"
    )
    assert sub.denominator.tables == ["club.members"]


def test_a_ratio_rounded_as_the_decimal_it_stands_for_is_read_through_its_rounding():
    """The rounding exact_numbers.decimal_round writes (a model's ROUND of a DOUBLE, a plan
    figure asked in so many decimals) wraps a column the division is computed into: it is
    followed as a ROUND is."""
    rounded = decimal_round(exp.column("v", table="r"), 2).sql("trino")
    sql = (
        f"SELECT {rounded} AS per FROM (SELECT CAST(SUM(fee) AS DOUBLE) / COUNT(*) AS v "
        "FROM club.visits) AS r"
    )
    [found] = ratios(sql)
    assert (found.column, found.numerator.aggregation) == ("per", "sum")
    assert (found.denominator.aggregation, found.denominator.tables) == ("count", ["club.visits"])


def test_no_division_and_sql_it_cannot_read_say_nothing():
    assert ratios("SELECT site_cd, COUNT(*) FROM club.visits GROUP BY site_cd") == []
    assert ratios("SELEC nothing") == []


def test_what_cannot_be_followed_is_said_as_the_sql_writes_it():
    [found] = ratios("SELECT SUM(fee) / MAX(fee) - 1 AS lift FROM club.visits") or [None]
    assert found is None  # a difference of a ratio is not one: nothing claimed
    [kept] = ratios("SELECT SUM(fee) / NULLIF(SUM(fee) - MIN(fee), 0) AS r FROM club.visits")
    assert kept.denominator.sql.startswith("SUM(fee) - MIN(fee)")


def test_the_answers_read_says_each_ratios_denominator_with_its_labels():
    read = answer_read(SNAPSHOT, OVER_MEMBERS, None)
    assert read is not None
    [ratio] = read.ratios
    assert ratio.denominator.column == "club.members.member_id"
    assert [(t.id, t.label) for t in ratio.denominator.tables] == [("club.members", "회원")]


def test_the_plans_ratio_metric_is_read_from_the_sql_it_compiled():
    """The QuerySpec path's SQL, as compiled: the same reading as any other path's."""
    known = SNAPSHOT.model_copy(update={"metrics": [VISITORS, PER_VISITOR]})
    plan = compiled(
        known, QuerySpec(answerable=True, measures=[Measure(metric=PER_VISITOR.id, label="요금")])
    )
    [ratio] = ratios(plan.sql)
    assert ratio.numerator.model_dump(include={"aggregation", "column"}) == {
        "aggregation": "sum",
        "column": "club.visits.fee",
    }
    assert ratio.denominator.model_dump(include={"aggregation", "column", "tables"}) == {
        "aggregation": "count_distinct",
        "column": "club.visits.member_id",
        "tables": ["club.visits"],
    }


@pytest.mark.parametrize(
    ("sql", "aggregation"),
    [
        ("VAR_POP(fee)", "var_pop"),
        ("VAR_SAMP(fee)", "var_samp"),
        ("VARIANCE(fee)", "var_samp"),
        ("STDDEV_POP(fee)", "stddev_pop"),
        ("STDDEV_SAMP(CAST(fee AS DOUBLE))", "stddev_samp"),
        ("STDDEV(fee)", "stddev_samp"),
    ],
)
def test_how_far_apart_values_lie_is_said_as_what_it_is_beside_their_average(sql, aggregation):
    """Not as the column alone, which read "fee over average fee"."""
    [ratio] = ratios(f"SELECT {sql} / NULLIF(AVG(fee), 0) AS share FROM club.visits")
    side = ratio.numerator
    assert (side.aggregation, side.column, side.sql) == (aggregation, "club.visits.fee", "")
    assert ratio.denominator.aggregation == "avg"


def test_a_division_the_outer_select_passes_on_is_read_where_it_is_computed():
    """The plan's SQL selects its columns from the query that computes them."""
    [found] = ratios(f"SELECT site_cd, share FROM ({OVER_MEMBERS}) AS kept WHERE share > 0")
    assert found.column == "share"
    assert found.denominator.tables == ["club.members"]


def test_ontops_guarded_division_is_read_through_its_case():
    sql = (
        "SELECT CASE WHEN NOT (COUNT(DISTINCT r1.member_id) = 0) THEN CASE WHEN SUM(r1.fee)"
        " IS NOT NULL THEN COALESCE(SUM(r1.fee), 0) / CAST(COUNT(DISTINCT r1.member_id) AS"
        " DOUBLE) ELSE NULL END ELSE NULL END AS v0 FROM (SELECT t0.fee AS fee, t0.member_id"
        " AS member_id FROM club.visits AS t0) AS r1"
    )
    [found] = ratios(sql)
    assert found.denominator.model_dump(include={"aggregation", "column", "tables"}) == {
        "aggregation": "count_distinct",
        "column": "club.visits.member_id",
        "tables": ["club.visits"],
    }


def test_a_population_joined_onto_the_events_still_counts_the_events_rows():
    """FROM visits LEFT JOIN members counts the members who visited, whatever it joins:
    the rows are driven from visits, and the read says so."""
    sql = (
        "SELECT COUNT(DISTINCT CASE WHEN q.n >= 2 THEN q.member_id END) * 1.0 /"
        " COUNT(DISTINCT q.member_id) AS share FROM (SELECT m.member_id, COUNT(v.visit_id) AS n"
        " FROM club.visits AS v LEFT JOIN club.members AS m ON v.member_id = m.member_id"
        " GROUP BY 1) AS q"
    )
    [found] = ratios(sql)
    assert found.denominator.tables == ["club.members", "club.visits"]
    assert found.denominator.rows_from == "club.visits"
    driven = sql.replace(
        "FROM club.visits AS v LEFT JOIN club.members AS m",
        "FROM club.members AS m LEFT JOIN club.visits AS v",
    )
    assert ratios(driven)[0].denominator.rows_from == "club.members"


def test_a_ratio_s_place_among_the_outputs_is_where_the_reader_s_label_is():
    """The SQL names the figure by its alias (m0); the answer's column at its place is how
    the reader knows it, its measure's label (a card titled "m0" leaked the alias)."""
    from core.query.plan import compile_plan

    known = SNAPSHOT.model_copy(update={"metrics": [VISITORS, PER_VISITOR]})
    asked = QuerySpec(
        answerable=True,
        measures=[Measure(metric=PER_VISITOR.id, label="방문자당 요금")],
        dimensions=[Dimension(table="club.visits", column="site_cd", label="지점")],
    )
    planned = compile_plan(known, asked)
    [ratio] = ratios(planned.sql)
    assert ratio.column == "m0" and planned.labels[ratio.position] == "방문자당 요금"
    read = answer_read(known, planned.sql, None)
    assert read is not None and read.ratios[0].position == ratio.position


def test_a_condition_of_a_plan_s_sql_is_said_with_the_number_asked():
    """A plan compares a number worked out in doubles at its digits (exact_numbers.told)."""
    # (A limit on one column alone is said where the answer's read says it: _said.)
    fees = "TRY_CAST(FORMAT('%.14e', SUM(fee)) AS DOUBLE)"
    kept = f"HAVING {fees} < COUNT(*) AND SUM(fee) > 0.7 + 5E-16"
    [found] = ratios(OVER_MEMBERS.replace("HAVING COUNT(*) >= 2", kept))
    assert found.numerator.condition == "SUM(fee) < COUNT(*)"
    each = "(SELECT member_id, SUM(fee) AS fees FROM club.visits GROUP BY member_id) v"
    counted = "COUNT(CASE WHEN fees > 0.3 + 5E-16 THEN 1 END)"
    listed = "COUNT(DISTINCT IF(fees <= 0.3 + 5E-16, member_id))"
    [found] = ratios(f"SELECT CAST({counted} AS DOUBLE) / {listed} AS share FROM {each}")
    assert (found.numerator.condition, found.denominator.condition) == ("fees > 0.3", "fees <= 0.3")
