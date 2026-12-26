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
from test_query_semantics import column, join, snapshot, table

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
