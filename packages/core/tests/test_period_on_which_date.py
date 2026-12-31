"""A period asked of a table's own rows that names none of the dates they have is asked for
once (settle.on_which_date, answer._spec_path).

A count of a table of no time of its own (the members, not what they did) is read over a
period on a date the reading names (definition table D29, D54); the writer is asked to name
one only where a table has several, so a reading naming none was refused for good, though the
rows had one date and it was the one meant (an unseen business set, 2026-12-26: three of 108
turns). Here: sent back once with the dates the rows have, then left to a later path; never
taken for it. Made-up tables only."""

from datetime import date

import pytest
from test_query import told
from test_query_semantics import column, join, on_duck, snapshot, table

from core.analysis.athena import QueryResult
from core.query.answer import answer
from core.query.path import Path, PathAnswer
from core.query.settle import by_sense, on_which_date, row_dates
from core.query.spec import QuerySpec

QUESTION = "How many members did each club gain in March 2026?"
CLUBS = table(
    "crm.clubs",
    [
        column("club_id", "string", "identifier"),
        column("name", "string", "attribute", label="Club"),
        column("opened_on", "date", "time", label="Opening day"),
    ],
    role="dimension",
    key_columns=["club_id"],
    key_verified=True,
)
MEMBERS = table(
    "crm.members",
    [
        column("member_id", "string", "identifier"),
        column("club_id", "string", "identifier"),
        column("joined_on", "date", "time", label="Joining day"),
        column("loaded_at", "timestamp", "time", label="Loaded", time_sense="record_keeping"),
    ],
    role="dimension",
    key_columns=["member_id"],
    key_verified=True,
)
VISITS = table(
    "crm.visits",
    [column("visit_id", "string", "identifier"), column("day", "date", "time", label="Visit day")],
)
TO_CLUBS = join("crm.members", "crm.clubs", ("club_id", "club_id"))
CRM = snapshot([MEMBERS, CLUBS, VISITS], [TO_CLUBS])
MARCH = {"start": "2026-03-01", "end": "2026-03-31", "quote": "March 2026"}


def without(*names: str):
    """The same tables, the named columns not there."""
    kept = [
        t.model_copy(update={"columns": [c for c in t.columns if c.name not in names]})
        for t in CRM.tables
    ]
    return CRM.model_copy(update={"tables": kept})


def reading(on: str = "", **more) -> dict:
    """Members by club in March, on the date `on` names (table.column under crm), if any."""
    period = dict(MARCH)
    if on:
        of, name = on.split(".")
        period["column"] = {"table": f"crm.{of}", "column": name}
    return {
        "answerable": True,
        "measures": [{"table": "crm.members", "aggregation": "count", "label": "members"}],
        "dimensions": [{"table": "crm.clubs", "column": "name", "label": "club"}],
        "period": period,
        "time_sense": "period",
        **more,
    }


class _Readings:
    """A spec writer answering each reading in turn (the last again after)."""

    def __init__(self, *specs: dict):
        self.specs, self.calls = list(specs), []

    def converse(self, **request):
        self.calls.append(request)
        spec = self.specs[min(len(self.calls), len(self.specs)) - 1]
        return {
            "output": {"message": {"content": [{"toolUse": {"input": spec}}]}},
            "usage": {"inputTokens": 10, "outputTokens": 5},
        }


class _Sql:
    """A later path: what it was asked, answered with SQL of its own."""

    def __init__(self):
        self.asked: list[str] = []

    def __call__(self, question, snapshot, path):
        self.asked.append(question)
        return PathAnswer(
            status="answered",
            sql="SELECT 1",
            columns=["club", "members"],
            rows=[["North", "7"]],
        )


def ask(knowledge, model, later: _Sql | None = None):
    ran: list[str] = []

    def run(_, sql, *more):
        ran.append(sql)
        return QueryResult(["d0", "m0"], [["North", "3"]], 0)

    result = answer(
        QUESTION,
        knowledge,
        client=model,
        model_id="m",
        run_sql=run,
        today=date(2026, 12, 6),
        later=[Path("direct", later)] if later is not None else [],
    )
    return result, ran


def codes(result) -> list[str]:
    return [n.code for n in result.notes]


def test_a_period_naming_no_date_is_read_again_told_the_dates_its_rows_have():
    model, sql = _Readings(reading(), reading("members.joined_on")), _Sql()
    result, ran = ask(CRM, model, sql)
    assert result.status == "answered", result.message
    assert result.engine == "queryspec" and not sql.asked
    assert len(model.calls) == 2
    said = told(model.calls[1])
    # The counted table's own first, then that of the row each of them belongs to; not when a
    # row was written, nor the date of a table they do not reach.
    own = said.index("- crm.members.joined_on (Joining day): 세는 행의 날짜")
    assert own < said.index("- crm.clubs.opened_on (clubs.Opening day): 세는 행이 속한 행의 날짜")
    assert "loaded_at" not in said and "crm.visits" not in said
    assert "그 행의 날짜가 아닙니다" not in said  # none was named
    # Read on the date it named, said so, and what was sent back is said.
    assert "joined_on" in ran[-1] and "opened_on" not in ran[-1]
    noted = {n.code: n.params for n in result.notes}
    assert noted["sent_back.period_undated"] == {"measures": "members"}
    assert noted["sense.own_date"] == {"measure": "members", "column": "Joining day"}
    assert "answer.retried_sent_back" in noted


def test_the_only_date_of_a_row_is_told_never_taken_for_the_period():
    """The members of March are not those who joined in March: the question says which."""
    alone = without("opened_on", "loaded_at")
    model, sql = _Readings(reading()), _Sql()
    result, ran = ask(alone, model, sql)
    assert len(model.calls) == 2 and not ran
    assert result.engine == "direct" and sql.asked == [QUESTION]
    assert [(f.engine, f.kind, f.code) for f in result.fallthrough] == [
        ("queryspec", "compile", "sense.no_time")
    ]


def test_read_so_again_with_no_later_path_it_is_refused_as_it_was():
    model = _Readings(reading())
    result, ran = ask(CRM, model)
    assert len(model.calls) == 2 and not ran
    assert result.status == "not_answerable"
    assert result.refusal is not None and result.refusal.code == "sense.no_time"
    assert codes(result).count("sent_back.period_undated") == 1


def test_rows_of_no_date_at_all_are_refused_for_every_path():
    none = without("joined_on", "loaded_at", "opened_on")
    model, sql = _Readings(reading()), _Sql()
    result, _ = ask(none, model, sql)
    assert len(model.calls) == 1 and not sql.asked
    assert result.status == "not_answerable"
    assert result.refusal is not None and result.refusal.code == "sense.no_time"
    assert "sent_back.period_undated" not in codes(result)


def test_a_date_its_rows_do_not_reach_is_said_to_be_none_of_theirs():
    model, sql = _Readings(reading("visits.day"), reading("clubs.opened_on")), _Sql()
    result, ran = ask(CRM, model, sql)
    assert "적은 crm.visits.day은(는) 그 행의 날짜가 아닙니다" in told(model.calls[1])
    assert result.engine == "queryspec" and "opened_on" in ran[-1]
    # Rows of no date of their own, the period on another's: a later path may reach it.
    none = without("joined_on", "loaded_at", "opened_on")
    model, sql = _Readings(reading("visits.day")), _Sql()
    result, _ = ask(none, model, sql)
    assert len(model.calls) == 1 and result.engine == "direct"


def test_when_a_row_was_written_is_told_as_that_and_only_where_there_is_no_other_date():
    clock = without("joined_on", "opened_on")
    spec = QuerySpec.model_validate(reading())
    assert [(d.column, d.clock) for d in row_dates(clock, spec)] == [("loaded_at", True)]
    said = "- crm.members.loaded_at (Loaded): 세는 행의 날짜, 그 행이 기록된 때"
    assert said in on_which_date(clock, spec)
    assert [d.column for d in row_dates(CRM, spec)] == ["joined_on", "opened_on"]


def test_it_takes_no_other_check_s_turn():
    """The reading after it, in a column the table has not, is sent back as any other is."""
    named = reading("members.joined_on")
    unknown = {**named, "dimensions": [{"table": "crm.clubs", "column": "town", "label": "town"}]}
    model, sql = _Readings(reading(), unknown, named), _Sql()
    result, _ = ask(CRM, model, sql)
    assert len(model.calls) == 3
    assert result.status == "answered" and result.engine == "queryspec" and not sql.asked


def test_the_nearer_date_is_told_before_the_farther():
    """Of a member's club and coach, then of the club's region."""

    def dated(name: str, *keys: str):
        columns = [
            *(column(k, "string", "identifier") for k in keys),
            column("since", "date", "time"),
        ]
        return table(f"crm.{name}", columns, role="dimension")

    knowledge = snapshot(
        [
            dated("regions", "region_id"),
            dated("coaches", "coach_id"),
            dated("clubs", "club_id"),
            MEMBERS,
        ],
        [
            TO_CLUBS,
            join("crm.clubs", "crm.regions", ("region_id", "region_id")),
            join("crm.members", "crm.coaches", ("coach_id", "coach_id")),
        ],
    )
    dates = row_dates(knowledge, QuerySpec.model_validate(reading()))
    assert [f"{d.table}.{d.column}" for d in dates] == [
        "crm.members.joined_on",
        "crm.clubs.since",
        "crm.coaches.since",
        "crm.regions.since",
    ]


def test_an_inner_question_s_rows_are_told_their_dates():
    """The clubs of a month, by how many members each gained: the period is the inner's."""
    counted = reading()
    inner = {k: counted[k] for k in ("measures", "dimensions")}
    spec = {
        "answerable": True,
        "measures": [{"table": "over", "column": "m0", "aggregation": "avg", "label": "a club's"}],
        "over": inner,
        "time_sense": "period",
    }
    for level in ({"period": MARCH}, {"over": {**inner, "period": MARCH}}):
        asked = QuerySpec.model_validate({**spec, **level})
        assert by_sense(CRM, asked).code == "sense.no_time"
        assert "- crm.members.joined_on (Joining day)" in on_which_date(CRM, asked)

        def on(of: str, name: str, level=level) -> QuerySpec:
            named = {"period": {**MARCH, "column": {"table": f"crm.{of}", "column": name}}}
            put = named if "period" in level else {"over": {**inner, **named}}
            return QuerySpec.model_validate({**spec, **put})

        assert not by_sense(CRM, on("members", "joined_on")).refused
        elsewhere = on("visits", "day")
        assert by_sense(CRM, elsewhere).code == "sense.no_time"
        said = on_which_date(CRM, elsewhere)
        assert "적은 crm.visits.day은(는) 그 행의 날짜가 아닙니다" in said


@pytest.mark.parametrize("on", ["", "members.joined_on"])
def test_a_total_up_to_a_day_of_such_rows_is_left_to_a_later_path(on):
    """No definition of the spec's says it (D29): the writer has nothing to name."""
    model, sql = _Readings(reading(on, time_sense="to_date")), _Sql()
    result, _ = ask(CRM, model, sql)
    assert len(model.calls) == 1 and result.engine == "direct"


def test_a_sense_no_event_has_is_refused_for_every_path():
    visits = {"table": "crm.visits", "aggregation": "count", "label": "visits"}
    asked = reading(measures=[visits], dimensions=[], time_sense="to_date")
    model, sql = _Readings(asked), _Sql()
    result, _ = ask(CRM, model, sql)
    assert result.refusal is not None and result.refusal.code == "sense.event_period"
    assert len(model.calls) == 1 and not sql.asked


def test_only_the_nearest_dates_are_told_of_a_table_that_reaches_many():
    days = [f"day_{n:02d}" for n in range(30)]
    wide = CLUBS.model_copy(
        update={"columns": [*CLUBS.columns, *(column(d, "date", "time") for d in days)]}
    )
    knowledge = snapshot([MEMBERS, wide, VISITS], [TO_CLUBS])
    lines = [
        line
        for line in on_which_date(knowledge, QuerySpec.model_validate(reading())).splitlines()
        if line.startswith("- ")
    ]
    assert len(lines) == 20 and lines[0].startswith("- crm.members.joined_on ")


# What a member has in another table: orders, each on a day of its own.
ORDERS = table(
    "crm.orders",
    [
        column("order_id", "string", "identifier"),
        column("member_id", "string", "identifier"),
        column("ordered_on", "date", "time", label="Order day"),
        column("loaded_at", "timestamp", "time", label="Loaded", time_sense="record_keeping"),
    ],
    label="Orders",
)
SHOP = snapshot(
    [MEMBERS, CLUBS, ORDERS],
    [TO_CLUBS, join("crm.orders", "crm.members", ("member_id", "member_id"))],
)
# Of five members, u1 and u2 ordered in March (one joined then, one before), and u3 in April.
SHOP_ROWS: dict[str, list[tuple]] = {
    "crm.members": [
        ("u1", "c1", date(2026, 1, 10), None),
        ("u2", "c1", date(2026, 3, 5), None),
        ("u3", "c2", date(2026, 3, 9), None),
        ("u4", "c2", date(2025, 12, 1), None),
        ("u5", "c2", date(2025, 12, 2), None),
    ],
    "crm.clubs": [("c1", "North", None), ("c2", "South", None)],
    "crm.orders": [
        ("o1", "u1", date(2026, 3, 2), None),
        ("o2", "u2", date(2026, 3, 20), None),
        ("o3", "u3", date(2026, 4, 2), None),
    ],
}
WHO_ORDERED = [
    ("2026년 3월에 주문한 회원은 몇 명이야?", "2026년 3월"),
    ("How many members ordered in March 2026?", "in March 2026"),
    ("2026年3月に注文した会員は何人?", "2026年3月"),
]
COUNTED = {"table": "crm.members", "aggregation": "count", "label": "members"}


def _shop(*left_out: str):
    """The shop, these columns (table.column, under crm) not there."""
    return SHOP.model_copy(
        update={
            "tables": [
                t.model_copy(
                    update={
                        "columns": [c for c in t.columns if f"{t.name}.{c.name}" not in left_out]
                    }
                )
                for t in SHOP.tables
            ]
        }
    )


def _day(op: str, value: str | list[str]) -> dict:
    return {"table": "crm.orders", "column": "ordered_on", "op": op, "value": value}


IN_MARCH = _day("between", ["2026-03-01", "2026-03-31"])


def _of_orders(*filters: dict, **more) -> dict:
    return {"table": "crm.orders", "filters": list(filters)} | more


def _who(words: str, *rows: dict, **more) -> dict:
    """The members with (or without) such orders, the period listed in `words`."""
    return {
        "answerable": True,
        "measures": [COUNTED],
        "rows_in": list(rows),
        "stated": [{"kind": "period", "quote": words}],
        "time_sense": "period",
    } | more


def _counted(question: str, *specs: dict, known=SHOP, later: _Sql | None = None):
    """The answer over the orders' rows, and what its writer was told before each reading."""
    model = _Readings(*specs)
    kept = {t.id: [c.name for c in t.columns] for t in known.tables}
    rows = {
        of: [
            tuple(v for c, v in zip(whole.columns, row, strict=True) if c.name in kept[of])
            for row in SHOP_ROWS[of]
        ]
        for of, whole in ((t.id, t) for t in SHOP.tables)
    }
    result = answer(
        question,
        known,
        client=model,
        model_id="m",
        run_sql=on_duck(known, rows),
        today=date(2026, 12, 6),
        later=[Path("direct", later)] if later is not None else [],
    )
    return result, [told(call) for call in model.calls]


@pytest.mark.parametrize(("question", "words"), WHO_ORDERED)
def test_a_period_of_the_rows_a_thing_has_elsewhere_is_read_as_it_is_written(question, words):
    """Who ordered in March: March is of the orders, and what is counted has another date. The
    writer was told to put it on the day they joined (the review of 2026-12-27: each such question
    refused, or answered with those who joined in March)."""
    march = {"start": "2026-03-01", "end": "2026-03-31", "quote": words}
    for rows in (_of_orders(IN_MARCH), _of_orders(period=march)):
        one_date = _shop("orders.loaded_at")
        result, given = _counted(question, _who(words, rows), known=one_date)
        assert (result.rows, len(given)) == ([["2"]], 1)
    lacking = _who(words, _of_orders(IN_MARCH, present=False))
    result, given = _counted(question, lacking)
    assert (result.rows, len(given)) == ([["3"]], 1)


@pytest.mark.parametrize(("question", "words"), WHO_ORDERED)
@pytest.mark.parametrize("on", [None, "orders.ordered_on"])
def test_the_dates_of_the_rows_elsewhere_are_told_where_the_period_is_written_of_all(
    question, words, on
):
    """The spec's own period keeps both the members and their orders: which of them it is of is
    the question's to say, so both are told, and how each is written."""
    period = {"start": "2026-03-01", "end": "2026-03-31", "quote": words}
    if on is not None:
        period["column"] = {"table": "crm.orders", "column": "ordered_on"}
    first = _who(words, _of_orders(), period=period)
    second = _who(words, _of_orders(IN_MARCH), period=None)
    result, given = _counted(question, first, second)
    assert (result.rows, len(given)) == ([["2"]], 2)
    own = given[1].index("- crm.members.joined_on (Joining day): 세는 행의 날짜")
    assert own < given[1].index("- crm.orders.ordered_on (Orders.Order day): rows_in의 행의 날짜")
    assert "filters에 그 행의 날짜를 between으로" in given[1] and "loaded_at" not in given[1]
    assert ("적은 crm.orders.ordered_on은(는)" in given[1]) == (on is not None)

    # Members of no date at all: their orders' is all there is.
    dateless = _shop("members.joined_on", "members.loaded_at", "clubs.opened_on")
    result, given = _counted(question, first, second, known=dateless)
    assert (result.rows, len(given)) == ([["2"]], 2)
    assert "세는 행에는 날짜가 없습니다." in given[1] and "joined_on" not in given[1]
    # Written so again, it is another path's: there is a date to read it by.
    result, given = _counted(question, first, known=dateless, later=(sql := _Sql()))
    assert (len(given), sql.asked, result.engine) == (2, [question], "direct")


def test_rows_elsewhere_that_no_period_of_the_question_is_of_are_not_told():
    march = {"start": "2026-03-01", "end": "2026-03-31", "quote": "March 2026"}
    joined = {"table": "crm.members", "column": "joined_on"}

    def said(rows: dict) -> str:
        spec = QuerySpec.model_validate(_who("March 2026", rows, period=march))
        assert by_sense(SHOP, spec).code == "sense.no_time"
        return on_which_date(SHOP, spec)

    assert "rows_in" in said(_of_orders())
    for rows in (
        _of_orders(_day(">=", "2026-04-01")),
        _of_orders(period=march | {"start": "2026-04-01", "end": "2026-04-30"}),
        _of_orders(date="ordered_on", of=joined, start_days=0, end_days=15),
        _of_orders(within="ever"),
    ):
        assert "rows_in" not in said(rows)
    # Days left out keep no rows of some: the period may still be of them.
    assert "rows_in" in said(_of_orders(_day("!=", "2026-03-05")))


def test_the_rows_a_figure_or_a_group_looks_to_are_told_and_read_too():
    period = {"start": "2026-03-01", "end": "2026-03-31", "quote": "March 2026"}
    question = "How many members ordered in March 2026?"

    def of_figure(rows: dict, **more) -> dict:
        return _who("March 2026", **more) | {"measures": [COUNTED | {"rows_in": [rows]}]}

    def by_group(rows: dict, **more) -> dict:
        there = {"table": "crm.orders", "label": "ordered", "rows_in": rows}
        return _who("March 2026", **more) | {"dimensions": [there]}

    def over(rows: dict, **more) -> dict:
        club = {"table": "crm.clubs", "column": "name", "label": "club"}
        inner = {"measures": [COUNTED], "dimensions": [club], "rows_in": [rows]}
        each = {"table": "over", "column": "m0", "aggregation": "avg", "label": "of a club"}
        return _who("March 2026", **more) | {"measures": [each], "over": inner}

    for written, counted in ((of_figure, {"2"}), (by_group, {"2", "3"}), (over, {"2.0"})):
        first = written(_of_orders(), period=period)
        second = written(_of_orders(IN_MARCH), period=None)
        result, given = _counted(question, first, second)
        assert len(given) == 2 and "(Orders.Order day): rows_in의 행의 날짜" in given[1]
        assert result.status == "answered" and {row[-1] for row in result.rows} == counted
    # The writer is shown the call it made, not the inner question that was refused by itself: it
    # says what changes in it, and the figure over the inner one stands.
    first = over(_of_orders(), period=period)
    edit = {"answerable": True, "period": None, "over": over(_of_orders(IN_MARCH))["over"]}
    result, _ = _counted(question, first, edit)
    assert (result.status, result.columns, result.rows) == ("answered", ["of a club"], [["2.0"]])


def test_a_period_no_day_of_the_rows_elsewhere_holds_is_still_asked_about():
    def code(rows: dict, *periods: str) -> str:
        listed = [{"kind": "period", "quote": q} for q in periods]
        spec = _who("", rows) | {"stated": listed}
        return by_sense(SHOP, QuerySpec.model_validate(spec)).code

    held, unbounded = _of_orders(IN_MARCH), _of_orders()
    assert code(held, "March 2026") == code(held, "3월") == ""
    # None of the question's is listed, or one more that no day holds; or no day keeps the rows,
    # where a period of no number is said of any there is.
    assert code(held) == code(held, "3월", "4월") == "sense.no_time"
    assert code(unbounded, "March 2026") == code(unbounded, "last month") == "sense.no_time"


def test_the_days_that_hold_a_period_are_those_of_the_rows_counted_by_the_figure_it_names():
    in_april = _day("between", ["2026-04-01", "2026-04-30"])

    def code(*measures: dict, periods: tuple[str, ...]) -> str:
        listed = [{"kind": "period", "quote": q} for q in periods]
        spec = _who("") | {"measures": list(measures), "stated": listed}
        return by_sense(known, QuerySpec.model_validate(spec)).code

    def who(label: str, *days: dict) -> dict:
        return COUNTED | {"label": label, "rows_in": [_of_orders(*days)]}

    known, months = SHOP, ("3월", "4월")
    assert code(who("3월", IN_MARCH), who("4월", in_april), periods=months) == ""
    # Each of the two is held, and one figure is called by the other's.
    assert code(who("4월", IN_MARCH), who("나머지", in_april), periods=months) == "sense.no_time"

    # Nor is a month held by another column's own number: no day keeps those rows.
    members = MEMBERS.model_copy(
        update={"columns": [*MEMBERS.columns, column("level", "int", "attribute")]}
    )
    known = SHOP.model_copy(update={"tables": [members, *SHOP.tables[1:]]})
    third = {"table": "crm.members", "column": "level", "op": "=", "value": "3"}
    assert code(COUNTED | {"filters": [third]}, periods=("3월",)) == "sense.no_time"
