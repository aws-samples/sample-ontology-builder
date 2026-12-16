"""A follow-up is answered as an edit of the answer shown before it (previous_answer.py):
each path reads that answer as data, the path that wrote it edits it, and the SQL writer's
edit keeps what it does not say it changes, the form it showed a column in too. Synthetic
warehouse only."""

import json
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
