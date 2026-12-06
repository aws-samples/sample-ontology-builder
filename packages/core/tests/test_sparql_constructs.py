"""A figure that relates each row to others (a running total, the previous period's
value or a change rate over it, a row's place among the rows, the top n in each group)
cannot be written in SPARQL without relating them: a subquery joined on a comparison of
two variables (?d2 <= ?d). SPARQL that computes the question's other figures but not that
relation answers another question with the right labels: refused with a code, and the
question passed on."""

import pytest

from core.query.sparql import missing_constructs
from core.query.spec import Derived, Dimension, Measure, QuerySpec, TopPerGroup

T = "t.sales"
PLAIN = """SELECT ?m (SUM(?a) AS ?s) (SUM(?a) AS ?r) WHERE {
  ?row <urn:x:day> ?m . ?row <urn:x:amt> ?a . FILTER(?a > 5) } GROUP BY ?m"""
RELATED = """SELECT ?m (SUM(?s2) AS ?running) WHERE {
  { SELECT ?m (SUM(?a) AS ?s) WHERE { ?row <urn:x:day> ?m . ?row <urn:x:amt> ?a } GROUP BY ?m }
  { SELECT ?m2 (SUM(?a2) AS ?s2) WHERE { ?r2 <urn:x:day> ?m2 . ?r2 <urn:x:amt> ?a2 }
    GROUP BY ?m2 }
  FILTER(?m2 <= ?m) } GROUP BY ?m"""


def spec(*, derive=None, shift=None, top=None):
    measures = [Measure(table=T, column="amt", aggregation="sum", label="매출")]
    if derive:
        measures.append(Measure(label="파생", derive=Derived(op=derive, of=0)))
    if shift:
        measures.append(
            Measure(table=T, column="amt", aggregation="sum", label="전기", period_shift=shift)
        )
    return QuerySpec(
        answerable=True,
        measures=measures,
        dimensions=[Dimension(table=T, column="day", label="일", time_grain="month")],
        top_per_group=top,
    )


@pytest.mark.parametrize(
    ("asked", "missing"),
    [
        (spec(derive="running_total"), ["running_total"]),
        (spec(derive="change_rate"), ["change_rate"]),
        (spec(derive="moving_average"), ["moving_average"]),
        (spec(derive="rank"), ["rank"]),
        (spec(derive="percent_rank"), ["percent_rank"]),
        (spec(derive="ntile"), ["ntile"]),
        (spec(shift="previous"), ["period_shift"]),
        (spec(top=TopPerGroup(dimension=0, n=3)), ["top_per_group"]),
    ],
)
def test_a_figure_relating_rows_is_refused_when_the_sparql_relates_none(asked, missing):
    assert missing_constructs(asked, PLAIN) == missing
    assert missing_constructs(asked, RELATED) == []


def test_a_question_that_asks_no_such_figure_or_was_not_read_is_not_checked():
    assert missing_constructs(spec(), PLAIN) == []
    assert missing_constructs(spec(derive="share"), PLAIN) == []
    assert missing_constructs(None, PLAIN) == []


WIDE = """SELECT (COUNT(DISTINCT ?p) AS ?yes) (COUNT(DISTINCT ?q) AS ?no) WHERE {
  ?p <urn:x:id> ?i . OPTIONAL { ?q <urn:x:id> ?i } }"""


def test_a_breakdown_answered_in_one_row_is_refused_and_one_grouped_is_not():
    split = spec()  # by month
    assert missing_constructs(split, WIDE) == ["breakdown"]
    assert missing_constructs(split, PLAIN) == []
    total = QuerySpec(
        answerable=True, measures=[Measure(table=T, column="amt", aggregation="sum", label="매출")]
    )
    assert missing_constructs(total, WIDE) == []
