"""A follow-up is answered as an edit of the answer shown before it (previous_answer.py):
each path reads that answer as data, the path that wrote it edits it, and the SQL writer's
edit keeps what it does not say it changes, the form it showed a column in too. Synthetic
warehouse only."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from core.analysis.athena import QueryResult
from core.knowledge.model import ColumnKnowledge, KnowledgeSnapshot, TableKnowledge
from core.query import direct, intent
from core.query.answer import answer
from core.query.direct import WrittenSql, answer_directly
from core.query.intent import IntentError, to_spec
from core.query.path import Path, PathAnswer
from core.query.previous_answer import (
    FOLLOWS_ELSEWHERE,
    Change,
    PreviousAnswer,
    authored,
    following,
    payload,
    preferred,
    sent_notes,
    unkept,
    unplaced,
)
from core.query.previous_answer import late_conditions as unplaced_parts
from core.query.spec import ROWS_SHOWN, QuerySpec
from core.sqltree import Names, column, cut_first, select

TODAY = date(2026, 11, 5)
CATALOG = {"id", "region", "score", "amount", "active"}

BEFORE_SQL = (
    'SELECT o.id AS "Order", o.score AS "Score" FROM db.orders AS o '
    "WHERE o.region = 'North' AND o.amount > 100 ORDER BY \"Score\" DESC LIMIT 10"
)
BEFORE = PreviousAnswer(
    question="Top 10 northern orders over 100 by score",
    engine="direct",
    sql=BEFORE_SQL,
    columns=("Order", "Score"),
)


def snapshot():
    return KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 11, 5, tzinfo=UTC),
        analysis_runs=[],
        tables=[
            TableKnowledge(
                id="db.orders",
                source_id="s",
                database="db",
                name="orders",
                role="event",
                columns=[
                    ColumnKnowledge(name="id", type="bigint", role="identifier"),
                    ColumnKnowledge(name="region", type="string", role="dimension"),
                    ColumnKnowledge(name="score", type="double", role="measure"),
                    ColumnKnowledge(name="amount", type="double", role="measure"),
                ],
            )
        ],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )


def test_an_edit_keeping_everything_and_adding_a_column_loses_nothing():
    edited = (
        'SELECT o.id AS "Order", o.score AS "Score", o.amount AS "Amount" '
        "FROM db.orders o WHERE (o.amount > 100.0) AND o.region = 'North' "
        "ORDER BY 2 DESC LIMIT 10"
    )
    assert unkept(BEFORE, edited, [], CATALOG) == []


def test_an_edit_dropping_a_condition_the_top_n_the_sort_and_a_column_says_each():
    edited = "SELECT o.id AS \"Order\" FROM db.orders o WHERE o.region = 'North' ORDER BY 1"
    lost = unkept(BEFORE, edited, [], CATALOG)
    assert lost == [
        "column 'Score'",
        "condition o.amount > 100",
        "LIMIT 10",
        "ORDER BY score DESC",
    ]


def test_what_changed_lists_is_no_loss():
    edited = (
        'SELECT o.id AS "Order", o.score AS "Score" FROM db.orders o '
        "WHERE o.region = 'North' AND o.amount > 500 ORDER BY \"Score\" DESC LIMIT 10"
    )
    changed = [Change(part="conditions", previous="o.amount > 100", now="o.amount > 500")]
    assert unkept(BEFORE, edited, changed, CATALOG) == []
    assert unkept(BEFORE, edited, [], CATALOG) == ["condition o.amount > 100"]


def test_the_top_n_kept_inside_a_cte_is_kept():
    edited = (
        "WITH top AS (SELECT o.id, o.score FROM db.orders o WHERE o.region = 'North' "
        "AND o.amount > 100 ORDER BY o.score DESC LIMIT 10) "
        'SELECT t.id AS "Order", t.score AS "Score" FROM top t ORDER BY "Score" DESC'
    )
    assert unkept(BEFORE, edited, [], CATALOG) == []


def test_ontop_null_bindings_are_no_condition_said():
    before = PreviousAnswer(
        question="q",
        engine="ontop",
        sql=(
            'SELECT r1."id" AS "id" FROM db.orders r1 '
            'WHERE r1."region" = \'North\' AND NOT r1."id" IS NULL'
        ),
        columns=("id",),
    )
    assert unkept(before, "SELECT id FROM db.orders WHERE region = 'North'", [], CATALOG) == []
    direct_before = PreviousAnswer(question="q", engine="direct", sql=before.sql, columns=("id",))
    assert unkept(direct_before, "SELECT id FROM db.orders WHERE region = 'North'", [], CATALOG)


def test_a_condition_on_no_catalog_column_is_not_read():
    before = PreviousAnswer(
        question="q",
        engine="ontop",
        sql='SELECT x."v0" AS "s" FROM (SELECT score AS v0 FROM db.orders) x WHERE x."v0" > 3',
        columns=("s",),
    )
    assert unkept(before, 'SELECT score AS "s" FROM db.orders', [], CATALOG) == []


def test_columns_the_edit_lists_together_are_each_no_loss():
    """One `changed` item often names several columns; a name another one holds is not it."""
    before = PreviousAnswer(
        question="Orders with their score and score rank",
        engine="direct",
        sql=(
            'SELECT o.id AS "Order", o.score AS "Score", '
            'RANK() OVER (ORDER BY o.score DESC) AS "Score rank", o.amount AS "Amount" '
            "FROM db.orders o"
        ),
        columns=("Order", "Score", "Score rank", "Amount"),
    )
    edited = 'SELECT o.id AS "Order", o.region AS "Region" FROM db.orders o'
    together = [Change(part="columns", previous="Score, Score rank and amount", now="Region")]
    assert unkept(before, edited, together, CATALOG) == []
    one = [Change(part="columns", previous="Score rank, Amount", now="Region")]
    assert unkept(before, edited, one, CATALOG) == ["column 'Score'"]


def test_a_figure_shown_under_another_name_is_no_loss():
    before = PreviousAnswer(
        question="Score per amount by region",
        engine="direct",
        sql=(
            'SELECT o.region AS "Region", SUM(o.score) / NULLIF(SUM(o.amount), 0) AS "Ratio" '
            "FROM db.orders o GROUP BY 1"
        ),
        columns=("Region", "Ratio"),
    )
    renamed = (
        "WITH per AS (SELECT o.region, SUM(CAST(o.score AS DOUBLE)) AS s, SUM(o.amount) AS a "
        "FROM db.orders o GROUP BY o.region) "
        'SELECT p.region AS "Region", p.s / p.a AS "Score per amount" FROM per p'
    )
    assert unkept(before, renamed, [], CATALOG) == []
    other = renamed.replace("p.s / p.a", "p.a / p.s")
    assert unkept(before, other, [], CATALOG) == ["column 'Ratio'"]


def test_an_edit_asked_for_another_table_shows_none_of_the_previous_columns():
    """Said to be other columns and keeping none, it is another table, not columns lost in
    an edit; one that keeps some of them, or says nothing, is still an edit."""
    another = 'SELECT o.region AS "Region", COUNT(*) AS "Orders" FROM db.orders o WHERE '
    another += "o.region = 'North' AND o.amount > 100 GROUP BY 1"
    given_up = [
        Change(part="columns", previous="the list of orders", now="orders by region"),
        Change(part="order", previous="score", now=""),
        Change(part="limit", previous="10", now=""),
    ]
    assert unkept(BEFORE, another, given_up, CATALOG) == []
    assert unkept(BEFORE, another, given_up[1:], CATALOG) == ["column 'Order'", "column 'Score'"]
    some = another.replace("GROUP BY 1", "").replace("COUNT(*)", "o.id").replace("Orders", "Order")
    assert unkept(BEFORE, some, given_up, CATALOG) == ["column 'Score'"]


def test_a_condition_on_a_step_s_figure_is_the_condition_on_what_it_computes():
    before = PreviousAnswer(
        question="Orders scoring over half their amount",
        engine="direct",
        sql='SELECT o.id AS "Order" FROM db.orders o WHERE o.score / o.amount > 0.5',
        columns=("Order",),
    )
    through = (
        "WITH rated AS (SELECT o.id, o.score / NULLIF(o.amount, 0) AS rate FROM db.orders o) "
        'SELECT r.id AS "Order", r.rate AS "Rate" FROM rated r WHERE 0.5 < r.rate'
    )
    assert unkept(before, through, [], CATALOG) == []
    looser = through.replace("0.5 < r.rate", "0.4 < r.rate")
    assert unkept(before, looser, [], CATALOG) == ["condition o.score / o.amount > 0.5"]


# The QuerySpec path's own SQL: its outputs are named by their place in the spec.
BY_SPEC = PreviousAnswer(
    question="Total score by region, highest first",
    engine="queryspec",
    sql=(
        'SELECT t0."region" AS "d0", MAX(t1."label") AS "d0_name", SUM(t0."score") AS "m0" '
        'FROM "db"."orders" t0 LEFT JOIN "db"."regions" t1 ON t1."region" = t0."region" '
        "GROUP BY 1 ORDER BY 3 DESC"
    ),
    columns=("Region", "Region name", "Total"),
    spec=QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [
                {"table": "db.orders", "aggregation": "sum", "column": "score", "label": "Total"}
            ],
            "dimensions": [{"table": "db.orders", "column": "region", "label": "Region"}],
        }
    ),
)


def test_a_spec_s_outputs_are_read_as_the_names_they_were_shown_under():
    kept = (
        'SELECT o.region AS "Region", MAX(r.label) AS "Region name", SUM(o.score) AS "Total", '
        'COUNT(*) AS "Orders" FROM db.orders o LEFT JOIN db.regions r ON r.region = o.region '
        'GROUP BY o.region ORDER BY "Total" DESC'
    )
    assert unkept(BY_SPEC, kept, [], CATALOG) == []
    by_name = kept.replace('ORDER BY "Total" DESC', 'ORDER BY "Region"')
    assert unkept(BY_SPEC, by_name, [], CATALOG) == ["ORDER BY m0 DESC"]
    # With no spec kept, by their places where every output was shown.
    unsaid = replace(BY_SPEC, spec=None)
    assert unkept(unsaid, kept, [], CATALOG) == []
    assert unkept(unsaid, by_name, [], CATALOG) == ["ORDER BY m0 DESC"]


def test_a_group_s_name_is_read_in_the_language_it_was_shown_in():
    """The answer before may have been read in another language than this question."""
    dropped = (
        'SELECT o.region AS "Region", SUM(o.score) AS "Total" FROM db.orders o '
        'GROUP BY 1 ORDER BY "Total" DESC'
    )
    for header in ("Region name", "Region 이름", "Regionの名前"):
        shown = replace(BY_SPEC, columns=("Region", header, "Total"))
        assert unkept(shown, dropped, [], CATALOG) == [f"column {header!r}"]


def test_a_name_the_host_showed_beside_a_code_is_none_the_edit_dropped():
    """A code's name read from the knowledge is a column of the answer and none of its
    SQL: the model has nothing to keep it by."""
    beside = replace(BY_SPEC, columns=("Region", "Region name", "Region group", "Total"))
    unnamed = (
        'SELECT o.region AS "Region", MAX(r.label) AS "Region name", SUM(o.score) AS "Total" '
        "FROM db.orders o LEFT JOIN db.regions r ON r.region = o.region "
        'GROUP BY 1 ORDER BY "Total" DESC'
    )
    assert unkept(beside, unnamed, [], CATALOG) == []
    dropped = unnamed.replace('MAX(r.label) AS "Region name", ', "")
    assert unkept(beside, dropped, [], CATALOG) == ["column 'Region name'"]


def test_the_spec_s_own_names_kept_as_headers_are_columns_lost():
    """Copied from the previous SQL, `d0` and `m0` would be the headers a reader sees."""
    copied = (
        'SELECT t0."region" AS "d0", SUM(t0."score") AS "m0", COUNT(*) AS "Orders" '
        'FROM "db"."orders" t0 GROUP BY 1 ORDER BY 2 DESC'
    )
    said = [Change(part="columns", previous="the earlier headers", now="Orders")]
    assert unkept(BY_SPEC, copied, said, CATALOG)[:3] == [
        "column 'Region'",
        "column 'Region name'",
        "column 'Total'",
    ]


def test_the_order_of_a_column_the_edit_says_it_drops_goes_with_it():
    edited = (
        'SELECT o.region AS "Region", COUNT(*) AS "Orders" FROM db.orders o '
        'GROUP BY 1 ORDER BY "Orders" DESC'
    )
    said = [Change(part="columns", previous="Total, Region name", now="Orders")]
    assert unkept(BY_SPEC, edited, said, CATALOG) == []
    assert "ORDER BY m0 DESC" in unkept(BY_SPEC, edited, [], CATALOG)


# One row an order: grouped by the orders' own key.
BY_KEY = PreviousAnswer(
    question="Each order's number of lines",
    engine="direct",
    sql=(
        'SELECT o.id AS "Order", o.region AS "Region", COUNT(l.item) AS "Lines" '
        "FROM db.orders o LEFT JOIN db.lines l ON l.order_id = o.id GROUP BY o.id, o.region"
    ),
    columns=("Order", "Region", "Lines"),
)
KEYS = {"db.orders": [frozenset({"id"})]}


def test_a_group_of_one_row_is_kept_by_reading_the_rows_once_each():
    counted = (
        'SELECT o.id AS "Order", o.region AS "Region", n.lines AS "Lines" FROM db.orders o '
        "LEFT JOIN (SELECT l.order_id, COUNT(l.item) AS lines FROM db.lines l GROUP BY 1) n "
        "ON n.order_id = o.id"
    )
    assert unkept(BY_KEY, counted, [], CATALOG, KEYS) == []
    # By the key alone, the region its row holds follows.
    by_id = (
        'SELECT o.id AS "Order", MAX(o.region) AS "Region", COUNT(l.item) AS "Lines" '
        "FROM db.orders o LEFT JOIN db.lines l ON l.order_id = o.id GROUP BY o.id"
    )
    assert unkept(BY_KEY, by_id, [], CATALOG, KEYS) == []
    # A row for each line, and a key nothing counted, are not known to be one an order.
    repeated = (
        'SELECT o.id AS "Order", o.region AS "Region", l.item AS "Lines" '
        "FROM db.orders o LEFT JOIN db.lines l ON l.order_id = o.id"
    )
    assert unkept(BY_KEY, repeated, [], CATALOG, KEYS) == ["GROUP BY o.id", "GROUP BY o.region"]
    assert unkept(BY_KEY, counted, [], CATALOG) == ["GROUP BY o.id", "GROUP BY o.region"]


def test_rows_shown_once_each_are_grouped_by_what_they_show():
    before = PreviousAnswer(
        question="The regions with orders",
        engine="direct",
        sql='SELECT o.region AS "Region" FROM db.orders o GROUP BY o.region',
        columns=("Region",),
    )
    assert unkept(before, 'SELECT DISTINCT region AS "Region" FROM db.orders', [], CATALOG) == []
    every = 'SELECT region AS "Region" FROM db.orders'
    assert unkept(before, every, [], CATALOG) == ["GROUP BY o.region"]


GROUPED = PreviousAnswer(
    question="Total score by region",
    engine="direct",
    sql='SELECT o.region AS "Region", SUM(o.score) AS "Total" FROM db.orders o GROUP BY 1',
    columns=("Region", "Total"),
)


def test_a_column_added_before_a_grouped_position_loses_that_grouping():
    shifted = (
        'SELECT 100 AS "Floor", o.region AS "Region", SUM(o.score) AS "Total" '
        "FROM db.orders o GROUP BY 1"
    )
    assert unkept(GROUPED, shifted, [], CATALOG) == ["GROUP BY o.region"]
    named = shifted.replace("GROUP BY 1", "GROUP BY o.region")
    assert unkept(GROUPED, named, [], CATALOG) == []
    by_month = [Change(part="grouping", previous="1", now="o.month")]
    assert unkept(GROUPED, shifted, by_month, CATALOG) == []


# Each table the edits read, with its columns (database.table, as the SQL names it).
LAYOUT = {
    "db.orders": ["id", "region", "score", "amount"],
    "db.regions": ["region", "label"],
}
RANKED = PreviousAnswer(
    question="The 3 regions with the highest total score",
    engine="direct",
    sql=(
        "WITH top AS (SELECT o.region, SUM(o.score) AS total FROM db.orders o "
        "GROUP BY o.region ORDER BY total DESC LIMIT 3) "
        'SELECT t.region AS "Region", t.total AS "Total" FROM top t ORDER BY "Total" DESC'
    ),
    columns=("Region", "Total"),
)


def test_a_condition_the_edit_adds_after_the_rows_are_ranked_is_unplaced():
    late = (
        "WITH top AS (SELECT o.region, SUM(o.score) AS total FROM db.orders o "
        "GROUP BY o.region ORDER BY total DESC LIMIT 3) "
        'SELECT t.region AS "Region", SUM(o.score) AS "Total" FROM top t '
        "JOIN db.orders o ON o.region = t.region WHERE o.amount > 100 GROUP BY t.region"
    )
    [said] = unplaced(RANKED, late, LAYOUT)
    assert "o.amount > 100" in said and "the CTE top" in said
    placed = late.replace(
        "FROM db.orders o GROUP BY", "FROM db.orders o WHERE o.amount > 100 GROUP BY"
    )
    assert unplaced(RANKED, placed, LAYOUT) == []


def test_a_condition_read_through_a_ranking_step_or_beside_a_limited_subquery_is_unplaced():
    through = (
        "WITH x AS (SELECT id, amount, ROW_NUMBER() OVER (ORDER BY score DESC) AS rn "
        "FROM db.orders) SELECT id FROM x WHERE amount > 100 AND rn <= 3"
    )
    assert unplaced(RANKED, through, LAYOUT)
    beside = (
        "SELECT o.id FROM db.orders o WHERE o.amount > 100 AND o.region IN "
        "(SELECT region FROM db.orders GROUP BY region ORDER BY SUM(score) DESC LIMIT 3)"
    )
    assert unplaced(RANKED, beside, LAYOUT)


def test_rows_kept_by_what_a_ranking_step_selects_from_or_another_table_ranked_are_placed():
    joined = (
        "WITH f AS (SELECT id FROM db.orders WHERE amount > 100) "
        "SELECT o.region FROM db.orders o JOIN f ON f.id = o.id ORDER BY o.score DESC LIMIT 3"
    )
    assert unplaced(RANKED, joined, LAYOUT) == []
    other = (
        "WITH top AS (SELECT r.region FROM db.regions r ORDER BY r.label LIMIT 3) "
        "SELECT o.id FROM db.orders o JOIN top t ON t.region = o.region WHERE o.amount > 100"
    )
    assert unplaced(RANKED, other, LAYOUT) == []


def test_a_condition_the_previous_answer_held_where_it_is_is_its_own_placing():
    before = PreviousAnswer(
        question="q",
        engine="direct",
        sql=(
            "WITH top AS (SELECT o.id, o.region FROM db.orders o ORDER BY o.score DESC "
            "LIMIT 3) SELECT t.id FROM top t JOIN db.orders o ON o.id = t.id "
            "WHERE o.amount > 100"
        ),
        columns=("id",),
    )
    kept = before.sql.replace("SELECT t.id", "SELECT t.id, t.region")
    assert unplaced(before, kept, LAYOUT) == []
    assert unplaced(before, "not sql (", LAYOUT) == []


def test_authored_takes_the_host_cap_and_window_off():
    capped = f"SELECT id FROM db.orders ORDER BY id LIMIT {ROWS_SHOWN + 1}"
    assert "LIMIT" not in authored(capped)
    kept = "SELECT id FROM db.orders ORDER BY id LIMIT 5"
    assert "LIMIT 5" in authored(kept)
    inner = select(column(None, "id")).from_("db.orders")
    cut = cut_first(inner, [(1, True, False)], [(1, True, False)], ROWS_SHOWN + 1, Names())
    assert authored(cut.sql(dialect="trino")) == authored(inner.sql(dialect="trino"))
    assert authored("not sql at all (") == "not sql at all ("


def test_no_previous_answer_says_nothing_and_changes_no_tool():
    assert payload("sql") == payload("spec") == payload("sparql") == payload("review") == {}
    assert "edits_previous" not in json.dumps(direct.tool_spec())
    assert "edits_previous" not in json.dumps(intent.tool_spec())


def test_each_reader_reads_the_answer_as_its_path_wrote_it():
    spec = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [{"table": "db.orders", "aggregation": "count", "label": "orders"}],
        }
    )
    by_spec = PreviousAnswer(question="q", engine="queryspec", sql="SELECT 1", spec=spec)
    by_ontop = PreviousAnswer(question="q", engine="ontop", sql="SELECT 1", sparql="SELECT ?x {}")
    with following(by_spec):
        assert "spec" in payload("spec")["previous_answer"]
        assert payload("sql")["previous_answer"]["sql"].strip() == "SELECT\n  1"
    with following(by_ontop):
        assert payload("sparql")["previous_answer"]["sparql"] == "SELECT ?x {}"
        assert "sql" in payload("spec")["previous_answer"]
    with following(BEFORE):
        said = payload("review")["previous_answer"]
        assert said["columns"] == ["Order", "Score"] and said["rule"]
    assert payload("sql") == {}


def _counted(**more):
    count = {"table": "db.orders", "aggregation": "count", "label": "orders"}
    return QuerySpec.model_validate({"answerable": True, "measures": [count], **more})


BY_SHOP = [{"table": "db.orders", "column": "shop", "label": "Shop"}]


@pytest.mark.parametrize(
    "spec, sql, told",
    [
        (_counted(dimensions=BY_SHOP), "", True),
        (_counted(dimensions=BY_SHOP, top={"n": 3}), "", True),
        (_counted(dimensions=BY_SHOP, top={"n": 1}), "", False),  # the first of them alone
        (_counted(), "", False),
        (_counted(dimensions=BY_SHOP, measures=[]), "", False),  # a list of shops, no figure
        (None, "SELECT shop, COUNT(*) FROM db.orders GROUP BY shop", True),
        (
            None,
            "WITH a AS (SELECT shop, COUNT(*) n FROM db.orders GROUP BY 1) SELECT * FROM a",
            True,
        ),
        (None, "SELECT COUNT(*) FROM db.orders", False),
        (None, "not sql at all (", False),
    ],
)
def test_an_answer_broken_down_says_how_one_number_of_all_of_it_is_answered(spec, sql, told):
    """ "How many of them are new?", after the sites of each type: each type's was shown again,
    and no row said how many. A request after any other answer is as it was, to the byte."""
    before = PreviousAnswer(
        question="q", engine="direct" if sql else "queryspec", sql=sql, spec=spec
    )
    with following(before):
        for reader in ("spec", "sql", "sparql"):
            assert ("broken_down" in payload(reader)["previous_answer"]) == told
        assert "broken_down" not in payload("review")["previous_answer"]


def test_the_path_that_wrote_it_is_asked_first():
    paths = [Path("ontop", lambda *_: None), Path("direct", lambda *_: None)]
    assert [p.engine for p in preferred(paths)] == ["ontop", "direct"]
    with following(BEFORE):
        assert [p.engine for p in preferred(paths)] == ["direct", "ontop"]


class Model:
    def __init__(self, *inputs):
        self.inputs = iter(inputs)
        self.calls = []

    def converse(self, **request):
        self.calls.append(request)
        return {
            "output": {"message": {"content": [{"toolUse": {"input": next(self.inputs)}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


def _sent(request):
    return json.loads(request["messages"][-1]["content"][0]["text"])


def test_the_spec_writer_steps_aside_for_an_answer_another_path_wrote():
    model = Model({"answerable": False, "edits_previous": True})
    with following(BEFORE), pytest.raises(IntentError) as caught:
        to_spec("Also show the amount", snapshot(), model, "test", TODAY)
    assert caught.value.code == FOLLOWS_ELSEWHERE and not caught.value.raw
    request = model.calls[0]
    assert _sent(request)["previous_answer"]["sql"]
    tool = request["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert "edits_previous" in tool["properties"]


def test_a_follow_up_editing_sql_goes_to_the_path_that_wrote_it():
    model = Model({"answerable": False, "edits_previous": True})
    asked = []

    def run(question, known, periods):
        asked.append(question)
        return PathAnswer(status="answered", sql=BEFORE_SQL, columns=["Order"], rows=[["1"]])

    with following(BEFORE):
        found = answer(
            "Also show the amount",
            snapshot(),
            client=model,
            model_id="test",
            today=TODAY,
            check=False,
            run_sql=lambda *_: QueryResult([], [], 0),
            later=[Path("direct", run)],
        )
    assert found.status == "answered" and found.engine == "direct"
    assert asked == ["Also show the amount"]
    assert FOLLOWS_ELSEWHERE in [f.kind for f in found.fallthrough]


def _asked_of_an_edit(question="What counts as a big order?", **more):
    asking = {"kind": "term", "term": "big", "question": question, "reads_as": "condition"}
    return {"answerable": False, "edits_previous": True, "clarify": asking | more}


def _edited(*inputs, look_again=False, answered=None):
    """An edit of SQL's answer, its writer giving each of `inputs`, and what the path that wrote
    that answer was asked (begun beside that writer, it is asked whatever that writer says:
    test_early_paths.py)."""
    model, asked = Model(*inputs), []

    def run(question, known, periods):
        asked.append(question)
        return PathAnswer(status="answered", sql=BEFORE_SQL, columns=["Order"], rows=[["1"]])

    with following(BEFORE):
        found = answer(
            "Only the big ones",
            snapshot(),
            client=model,
            model_id="test",
            today=TODAY,
            check=False,
            run_sql=lambda *_: QueryResult([], [], 0),
            later=[Path("direct", run)],
            look_again=look_again,
            answered=answered,
        )
    return found, asked, model


def test_what_an_edit_of_sql_leaves_open_is_asked_before_the_path_that_wrote_it_edits_it():
    # That path can ask the person nothing: it would answer by a reading of its own.
    found, *_ = _edited(_asked_of_an_edit())
    assert found.status == "needs_clarification" and not found.rows
    assert found.clarification.question == "What counts as a big order?"
    assert found.clarification.term == "big"


BIG_SAID = {"term": "big", "meaning": "An order of 500 or more.\n«500 or more»"}


def _asking(term: str, *more: str) -> dict:
    also = [{"term": t, "reads_as": "condition"} for t in more]
    asking = {"kind": "term", "term": term, "question": "Which?", "reads_as": "condition"}
    return {"answerable": False, "edits_previous": True, "clarify": asking | {"also": also}}


@pytest.mark.parametrize(
    "answered",
    [
        [BIG_SAID],
        [BIG_SAID | {"meaning": "An order of 500 or more.\n«yes»"}],
        [BIG_SAID | {"earlier": "1"}],  # settled in an earlier turn
        [BIG_SAID | {"term": "Big  orders"}],  # the word with more of the question's
    ],
    ids=["just now", "yes", "before", "written longer"],
)
def test_what_they_have_said_is_not_asked_of_them_again(answered):
    """The path that wrote the answer edits it, by what they said: it is given that."""
    found, asked, _ = _edited(_asking("big"), answered=answered)
    assert found.engine == "direct" and asked == ["Only the big ones"]
    assert FOLLOWS_ELSEWHERE in [f.kind for f in found.fallthrough]
    # Every word asked of, those asked beside the first too.
    both = [*answered, {"term": "recent", "meaning": "Of the last 30 days.\n«30 days»"}]
    found, asked, _ = _edited(_asking("big", "recent"), answered=both)
    assert found.engine == "direct" and asked == ["Only the big ones"]


@pytest.mark.parametrize("asking", [_asking("recent"), _asking("big", "recent")])
def test_a_word_they_have_not_answered_is_asked_of_them(asking):
    found, *_ = _edited(asking, answered=[BIG_SAID])
    assert found.status == "needs_clarification" and not found.rows


@pytest.mark.parametrize("clarify", [None, {}, {"term": "big", "question": ""}])
def test_an_edit_that_asks_nothing_goes_to_the_path_that_wrote_it(clarify):
    found, asked, _ = _edited({"answerable": False, "edits_previous": True, "clarify": clarify})
    assert found.engine == "direct" and asked == ["Only the big ones"]


def test_an_edit_its_writer_answers_beside_a_question_goes_to_the_path_that_wrote_it():
    found, asked, model = _edited(_asked_of_an_edit() | {"answerable": True})
    assert found.engine == "direct" and asked == ["Only the big ones"] and len(model.calls) == 1
    assert FOLLOWS_ELSEWHERE in [f.kind for f in found.fallthrough]


def test_an_edit_seen_again_with_nothing_open_goes_to_the_path_that_wrote_it():
    nothing_open = {"answerable": False, "edits_previous": True}
    found, asked, model = _edited(_asked_of_an_edit(), nothing_open, look_again=True)
    assert len(model.calls) == 2
    assert found.status == "answered" and found.engine == "direct"
    assert asked == ["Only the big ones"]
    assert FOLLOWS_ELSEWHERE in [f.kind for f in found.fallthrough]


def test_an_edit_seen_again_is_asked_as_its_writer_asks_it_then():
    whole = "What counts as a big order? The list would have one row per order. Is that right?"
    found, *_ = _edited(_asked_of_an_edit(), _asked_of_an_edit(whole), look_again=True)
    assert found.status == "needs_clarification" and not found.rows
    assert found.clarification.question == whole


def test_a_step_aside_no_later_path_took_is_said_in_the_reader_s_language():
    # The step-aside's reason is the cascade's, never the reader's words (BIRD-Interact
    # s2d: its Korean reason ended an English follow-up the later path failed).
    from core.query.asked_words import asked as asked_sentence
    from core.query.previous_answer import FOLLOWS_ELSEWHERE_REASON

    model = Model({"answerable": False, "edits_previous": True})

    def run(question, known, periods):
        return PathAnswer(status="failed", message="실행 실패: boom")

    with following(BEFORE):
        found = answer(
            "Also show the amount",
            snapshot(),
            client=model,
            model_id="test",
            today=TODAY,
            check=False,
            run_sql=lambda *_: QueryResult([], [], 0),
            later=[Path("direct", run)],
        )
    assert found.status == "failed"
    assert found.message == asked_sentence("path_failed", options="", language="en")
    stepped = found.fallthrough[0]
    assert stepped.code == FOLLOWS_ELSEWHERE or stepped.kind == FOLLOWS_ELSEWHERE
    assert stepped.reason == FOLLOWS_ELSEWHERE_REASON.format(engine="direct")


def test_a_new_question_in_the_conversation_is_the_spec_writer_s_own():
    spec = {
        "answerable": True,
        "edits_previous": False,
        "measures": [{"table": "db.orders", "aggregation": "count", "label": "orders"}],
    }
    with following(BEFORE):
        found, _ = to_spec("How many orders?", snapshot(), Model(spec), "test", TODAY)
    assert found.measures[0].aggregation == "count"


def test_the_sql_writer_s_edit_dropping_a_condition_is_sent_back_once(monkeypatch):
    dropped = WrittenSql(
        answerable=True,
        sql='SELECT o.id AS "Order", o.score AS "Score" FROM db.orders o '
        "WHERE o.region = 'North' ORDER BY \"Score\" DESC LIMIT 10",
        edits_previous=True,
    )
    kept = dropped.model_copy(update={"sql": BEFORE_SQL})
    writes, told = iter([dropped, kept]), []

    def written(*args, failed=None, **kwargs):
        told.append(failed)
        return next(writes), {}

    monkeypatch.setattr("core.query.direct.write_sql", written)
    with following(BEFORE):
        found = answer_directly(
            "Also only big ones",
            snapshot(),
            client=None,
            model_id="test",
            run_sql=lambda *_: QueryResult(["Order", "Score"], [["1", "2"]], 0),
            today=TODAY,
        )
    assert found.status == "answered"
    assert told[0] is None and "o.amount > 100" in told[1][1]
    # What it was sent back for, said on the answer: coded, with the part it dropped.
    sent = [n for n in found.notes if not isinstance(n, str)]
    assert [(n.code, n.params) for n in sent] == [("sent_back.unkept", {"part": "o.amount > 100"})]


def test_what_an_edit_was_sent_back_for_is_noted_by_its_parts():
    late = unplaced_parts(
        RANKED,
        "WITH top AS (SELECT o.region, SUM(o.score) AS total FROM db.orders o "
        "GROUP BY o.region ORDER BY total DESC LIMIT 3) "
        'SELECT t.region AS "Region", SUM(o.score) AS "Total" FROM top t '
        "JOIN db.orders o ON o.region = t.region WHERE o.amount > 100 GROUP BY t.region",
        LAYOUT,
    )
    notes = sent_notes(["column 'Score'", "condition o.region = 'North'", "LIMIT 10"], late)
    assert [(n.code, n.params) for n in notes] == [
        ("sent_back.unkept", {"part": "Score"}),
        ("sent_back.unkept", {"part": "o.region = 'North'"}),
        ("sent_back.unkept", {"part": "LIMIT 10"}),
        ("sent_back.unplaced", {"condition": "o.amount > 100", "table": "db.orders"}),
    ]


@pytest.mark.parametrize(
    "written_sql",
    [
        # kept (unkept)
        'SELECT o.id AS "Order", ROUND(o.score, 2) AS "Score" FROM db.orders o '
        'WHERE ROUND(o.score, 2) > 8 ORDER BY "Score" DESC LIMIT 10',
        # where the previous answer put it, after the ranking (unplaced)
        "WITH top AS (SELECT o.id, o.score FROM db.orders o ORDER BY o.score DESC LIMIT 10) "
        'SELECT t.id AS "Order", t.score AS "Score" FROM top t '
        "JOIN db.orders o ON o.id = t.id WHERE ROUND(o.score, 2) > 8",
    ],
)
def test_an_edit_keeping_a_compared_rounding_is_read_as_the_previous_answer_ran(
    monkeypatch, written_sql
):
    """The previous answer's SQL is the one that ran, its compared rounding unrounded
    (exact_numbers): the edit, written with that rounding again, is compared as it runs
    too, so the condition it keeps is neither dropped nor added."""
    from core.query.exact_numbers import exact_numbers

    ran = exact_numbers(written_sql, snapshot())
    assert "WHERE o.score > 8" in ran
    # The writer is shown that SQL and may write it back: it runs as it is.
    assert exact_numbers(ran, snapshot()) == ran
    before = PreviousAnswer(
        question="Top 10 orders scoring over 8",
        engine="direct",
        sql=ran,
        columns=("Order", "Score"),
    )
    kept = WrittenSql(answerable=True, sql=written_sql, edits_previous=True)
    told = []

    def written(*args, failed=None, **kwargs):
        told.append(failed)
        return kept, {}

    monkeypatch.setattr("core.query.direct.write_sql", written)
    with following(before):
        found = answer_directly(
            "The same again",
            snapshot(),
            client=None,
            model_id="test",
            run_sql=lambda *_: QueryResult(["Order", "Score"], [["1", "8.5"]], 0),
            today=TODAY,
        )
    assert found.status == "answered"
    assert told == [None]


def test_a_dropped_condition_and_one_added_after_the_ranking_are_sent_back_together(monkeypatch):
    both = WrittenSql(
        answerable=True,
        sql=(
            "WITH top AS (SELECT o.id, o.score FROM db.orders o WHERE o.amount > 100 "
            "ORDER BY o.score DESC LIMIT 10) "
            'SELECT t.id AS "Order", t.score AS "Score" FROM top t '
            'JOIN db.orders o ON o.id = t.id WHERE o.score > 5 ORDER BY "Score" DESC'
        ),
        edits_previous=True,
    )
    kept = both.model_copy(
        update={"sql": BEFORE_SQL.replace("o.amount > 100", "o.amount > 100 AND o.score > 5")}
    )
    writes, told = iter([both, kept]), []

    def written(*args, failed=None, **kwargs):
        told.append(failed)
        return next(writes), {}

    monkeypatch.setattr("core.query.direct.write_sql", written)
    with following(BEFORE):
        found = answer_directly(
            "Still only those scoring over 5",
            snapshot(),
            client=None,
            model_id="test",
            run_sql=lambda *_: QueryResult(["Order", "Score"], [["1", "6"]], 0),
            today=TODAY,
        )
    assert found.status == "answered" and len(told) == 2
    back = told[1][1]
    assert "o.region = 'North'" in back  # unkept
    assert "o.score > 5" in back and "the CTE top" in back  # unplaced, the same turn


def test_the_sql_writer_s_request_carries_the_answer_and_its_edit_fields():
    model = Model({"answerable": True, "sql": BEFORE_SQL, "edits_previous": True, "changed": []})
    with following(BEFORE):
        written, _ = direct.write_sql("Also the amount", snapshot(), model, "test", TODAY)
    assert written.edits_previous is True
    request = model.calls[0]
    assert "LIMIT 10" in _sent(request)["previous_answer"]["sql"]
    schema = request["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert {"edits_previous", "changed"} <= set(schema["properties"])


# A follow-up keeps the form the person saw a column in (the 2026-12-10 decision for
# museum_6, whose follow-up asked its artifact IDs comma-separated: the form kept in a
# follow-up question).
IDS = "ARRAY_AGG(CAST(o.id AS VARCHAR) ORDER BY o.id)"


def _listing(orders: str, where: str = "") -> str:
    return f'SELECT o.region AS "Region", {orders} AS "Orders" FROM db.orders o {where}GROUP BY 1'


JOINED = PreviousAnswer(
    question="Each region's order IDs, comma-separated",
    engine="direct",
    sql=_listing(f"ARRAY_JOIN({IDS}, ', ')"),
    columns=("Region", "Orders"),
)
UNSPACED = PreviousAnswer(
    question="Each region's order IDs joined by commas without spaces",
    engine="direct",
    sql=_listing(f"ARRAY_JOIN({IDS}, ',')"),
    columns=("Region", "Orders"),
)
TABBED = PreviousAnswer(
    question="Each region's order IDs, tab-separated",
    engine="direct",
    sql=_listing(f"ARRAY_JOIN({IDS}, CHR(9))"),
    columns=("Region", "Orders"),
)
BY_NOTHING = PreviousAnswer(
    question="Each region's order IDs run together",
    engine="direct",
    sql=_listing(f"ARRAY_JOIN({IDS}, '')"),
    columns=("Region", "Orders"),
)
AS_JSON = PreviousAnswer(
    question="Each region's order IDs as a JSON array",
    engine="direct",
    sql=_listing(f"CAST({IDS} AS JSON)"),
    columns=("Region", "Orders"),
)


@pytest.mark.parametrize(
    ("previous", "orders", "lost"),
    [
        # Joined by the same characters: kept.
        (JOINED, f"ARRAY_JOIN({IDS}, ', ')", []),
        (UNSPACED, f"ARRAY_JOIN({IDS}, ',')", []),
        (TABBED, f"ARRAY_JOIN({IDS}, CHR(9))", []),
        # By other characters, a mark spaced otherwise too (the characters the person saw,
        # whether they fixed them or named the mark alone: no stored answer says which), or
        # as JSON or an array: the form it showed is lost.
        (JOINED, f"ARRAY_JOIN({IDS}, ',')", ["'Orders' as text joined by ', '"]),
        (UNSPACED, f"ARRAY_JOIN({IDS}, ', ')", ["'Orders' as text joined by ','"]),
        (TABBED, f"ARRAY_JOIN({IDS}, ' ')", ["'Orders' as text joined by '\\t'"]),
        (JOINED, f"ARRAY_JOIN({IDS}, '; ')", ["'Orders' as text joined by ', '"]),
        (JOINED, f"CAST({IDS} AS JSON)", ["'Orders' as text joined by ', '"]),
        (JOINED, IDS, ["'Orders' as text joined by ', '"]),
        # Joined by nothing between them: by that, not by any separator.
        (BY_NOTHING, f"ARRAY_JOIN({IDS}, '')", []),
        (BY_NOTHING, f"ARRAY_JOIN({IDS}, ', ')", ["'Orders' as text joined by ''"]),
        # JSON shown: kept as JSON (or an array), lost as joined text.
        (AS_JSON, f"CAST(ARRAY_SORT({IDS}) AS JSON)", []),
        (AS_JSON, f"ARRAY_JOIN({IDS}, ', ')", ["'Orders' as JSON or an array"]),
        # What the edit's SQL does not tell (a stored column) is not read.
        (JOINED, "MAX(o.region)", []),
    ],
)
def test_an_edit_keeps_the_form_its_previous_answer_showed_a_column_in(previous, orders, lost):
    edited = _listing(orders, "WHERE o.amount > 100 ")
    assert unkept(previous, edited, [], CATALOG) == lost


def test_a_form_the_edit_lists_as_changed_or_keeps_where_it_computes_it_is_no_loss():
    other = _listing(f"ARRAY_JOIN({IDS}, '; ')")
    changed = [Change(part="columns", previous='"Orders"', now="joined by '; '")]
    assert unkept(JOINED, other, changed, CATALOG) == []
    unspaced = _listing(f"ARRAY_JOIN({IDS}, ',')")
    respaced = [Change(part="columns", previous='"Orders"', now="joined by ','")]
    assert unkept(JOINED, unspaced, respaced, CATALOG) == []
    in_cte = (
        f"WITH per AS (SELECT o.region, ARRAY_JOIN({IDS}, ', ') AS ids FROM db.orders o "
        'GROUP BY 1) SELECT p.region AS "Region", p.ids AS "Orders" FROM per p'
    )
    assert unkept(JOINED, in_cte, [], CATALOG) == []


def test_a_follow_up_writing_its_joined_text_as_json_is_sent_back_once(monkeypatch):
    as_json = WrittenSql(
        answerable=True,
        sql=_listing(f"CAST({IDS} AS JSON)", "WHERE o.amount > 100 "),
        edits_previous=True,
    )
    kept = as_json.model_copy(
        update={"sql": _listing(f"ARRAY_JOIN({IDS}, ', ')", "WHERE o.amount > 100 ")}
    )
    writes, told = iter([as_json, kept]), []

    def written(*args, failed=None, **kwargs):
        told.append(failed)
        return next(writes), {}

    monkeypatch.setattr("core.query.direct.write_sql", written)
    with following(JOINED):
        found = answer_directly(
            "Only the orders over 100",
            snapshot(),
            client=None,
            model_id="test",
            run_sql=lambda *_: QueryResult(["Region", "Orders"], [["North", "1, 2"]], 0),
            today=TODAY,
        )
    assert found.status == "answered" and len(told) == 2
    assert told[0] is None and "'Orders' as text joined by ', '" in told[1][1]
    sent = [n for n in found.notes if not isinstance(n, str)]
    assert [(n.code, n.params) for n in sent] == [
        ("sent_back.unkept", {"part": "'Orders' as text joined by ', '"})
    ]


@pytest.mark.parametrize(
    ("previous", "question", "expected"),
    [
        (BEFORE, "Give the count of valid observations by region.", True),
        (None, "Give the count of valid observations by region.", False),
        (BEFORE, "Count sites by region.", False),
    ],
)
def test_observation_population_guidance_requires_a_previous_report(previous, question, expected):
    model = Model({"answerable": True, "sql": "SELECT 1"})
    with following(previous):
        direct.write_sql(question, snapshot(), model, "test", TODAY)
    sent = _sent(model.calls[0])
    assert ("observation_population" in sent) == expected
    if expected:
        assert "one row per entity" in sent["observation_population"]


def test_the_sql_of_a_spec_is_read_with_the_numbers_it_was_asked_with():
    """A plan compares a number worked out in doubles at its digits (exact_numbers.told); SQL a
    person or a model wrote is read as it is written."""
    sql = (
        "SELECT region AS r, SUM(score) AS s FROM db.orders GROUP BY 1 HAVING SUM(score) > 0.3 "
        "+ 5E-16 ORDER BY TRY_CAST(FORMAT('%.14e', SUM(score)) AS DOUBLE) DESC, 1 LIMIT 3"
    )
    before = PreviousAnswer(question="q", engine="queryspec", sql=sql, columns=("r", "s"))
    with following(before):
        said = " ".join(payload("sql")["previous_answer"]["sql"].split())
    assert said.endswith("HAVING SUM(score) > 0.3 ORDER BY 2 DESC, 1 LIMIT 3")
    with following(replace(before, engine="direct")):
        said = payload("sql")["previous_answer"]["sql"]
    assert "5E-16" in said and "FORMAT(" in said
