"""The days from one to another that a question's conditions say, read as its period (definition
table days.period).

The water let out in May, written `let_out_on >= 1 May` and `< 1 June`, kept the rows a period of
May keeps and said less, silently: nothing before May was read for the change on April, a month the
data has none of came to 0, the days ran to the last with a row, a tank's level was read on its
newest day, and the readings of the question's days were those of every day. However those days are
written they are the period, where a period says the same of them; else they stay conditions.
Made-up tables only."""

from typing import Any

import pytest
from test_beside_a_state import (
    BY_PARTITION,
    IN_MAY,
    LEVELS,
    MAY,
    RELEASES,
    ROWS,
    TANKS,
    TODAY,
    _count,
    _on,
    _sum,
    _with,
)
from test_days_said import OF_B, _asked, _changed, _refused, _spec
from test_query import FakeModel
from test_query_semantics import column, on_duck

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.answer import Answer, answer
from core.query.key_days import KeyConditionRefused, as_period, days_read
from core.query.spec import QuerySpec

DAY = "releases.let_out_on"
# The releases there are data of, from the last day of April to the first of June.
KNOWN = _with("dam.releases", earliest_date="2026-04-30", newest_date="2026-06-01")
IN_DAYS = {"start": MAY[0], "end": MAY[1]}
FROM_TO = [_on(DAY, ">=", MAY[0]), _on(DAY, "<", "2026-06-01")]


def _metric(of: str, on: str, **more: Any) -> MetricKnowledge:
    """How many rows a table has, by one of their dates."""
    return MetricKnowledge(
        id=f"dam.{of}.rows",
        name=f"{of}_rows",
        label=f"{of} rows",
        table=f"dam.{of}",
        aggregation="count",
        target_column=None,
        time_column=on,
        **more,
    )


def _of(name: str, start: str = MAY[0], end: str = MAY[1]) -> dict:
    table, of = name.split(".")
    return {"start": start, "end": end, "column": {"table": f"dam.{table}", "column": of}}


def _read(known: KnowledgeSnapshot, spec: QuerySpec) -> dict | None:
    """The period a question's conditions are read as (of the rows it is over, theirs)."""
    found = as_period(known, spec)
    period = (found.over or found).period
    return None if period is None else period.model_dump(mode="json", exclude_defaults=True)


# ======================================================================================
# However the days are written
# ======================================================================================

WAYS = {
    "between": [_on(DAY, "between", MAY)],
    "from a day to one": [_on(DAY, ">=", MAY[0]), _on(DAY, "<=", MAY[1])],
    "from a day, before one": FROM_TO,
    "after a day, to one": [_on(DAY, ">", "2026-04-30"), _on(DAY, "<=", MAY[1])],
    "in one condition": [{"all_of": FROM_TO}],
    "where two meet": [
        _on(DAY, "between", ["2026-03-01", MAY[1]]),
        _on(DAY, "between", [MAY[0], "2026-07-31"]),
    ],
}


@pytest.mark.parametrize("way", WAYS)
def test_days_from_one_to_another_are_the_period_however_they_are_written(way):
    said = as_period(KNOWN, _spec(_sum("releases"), filters=[OF_B, *WAYS[way]]))
    assert said == _spec(_sum("releases"), filters=[OF_B], period=_of(DAY))
    assert _asked(KNOWN, _spec(_sum("releases"), filters=WAYS[way]), ROWS)[0] == [["40"]]


AT = {"date": "date", "timestamp": "timestamp", "text": "string", "compact": "string"}


@pytest.mark.parametrize(
    ("kind", "said"),
    [
        ("date", [(">=", "2026-05-01 00:00:00"), ("<", "2026-06-01T00:00:00")]),
        ("timestamp", [(">=", "2026-05-01"), ("<=", "2026-05-31")]),
        ("timestamp", [(">=", "2026-05-01 00:00"), ("<", "2026-06-01 00:00:00.000")]),
        ("text", [(">=", "2026-05-01T00:00:00"), ("<", "2026-06-01")]),
        ("text", [("between", ["2026-05-01 00:00:00", "2026-05-31 23:59:59"])]),
        ("text", [(">", "2026-04-30 23:59:59"), ("<=", "2026-05-31T23:59:59")]),
        ("compact", [(">=", "20260501"), ("<=", "20260531")]),
    ],
)
def test_whole_days_are_days_whatever_the_column_holds(kind, said):
    known = _held_as(kind)
    conditions = [_on(DAY, op, value) for op, value in said]
    assert _read(known, _spec(_sum("releases"), filters=conditions)) == _of(DAY)


@pytest.mark.parametrize(
    ("kind", "said"),
    [
        ("timestamp", [(">=", "2026-05-01 09:00:00"), ("<", "2026-06-01")]),
        ("timestamp", [(">", "2026-05-01 00:00:00"), ("<", "2026-06-01")]),
        # What comes in the last second of the day is after it.
        ("timestamp", [(">=", "2026-05-01"), ("<=", "2026-05-31 23:59:59")]),
        ("timestamp", [(">=", "2026-05-01T00:00:00+09:00"), ("<", "2026-06-01T00:00:00+09:00")]),
        ("text", [(">=", "2026-05-01"), ("<=", "2026-05-31 23:59:00")]),
        ("date", [(">=", "2026-05-01"), ("like", "2026-05%")]),
        ("date", [(">=", "2026-05-01"), ("<=", "the last of May")]),
        ("unknown", [(">=", "2026-05-01"), ("<=", "2026-05-31")]),
    ],
)
def test_a_part_of_a_day_or_what_is_no_day_stays_a_condition(kind, said):
    known = _held_as(kind)
    asked = _spec(_sum("releases"), filters=[_on(DAY, op, value) for op, value in said])
    assert as_period(known, asked) is asked


def _held_as(kind: str) -> KnowledgeSnapshot:
    """The releases with the day of each held as a date, a time or a text (`unknown`: a text of no
    form the knowledge can say)."""
    values = {
        "text": ["2026-05-02T08:00:00", "2026-05-31T09:30:00"],
        "compact": ["20260502", "20260531"],
        "unknown": ["2 May", "31 May"],
    }
    of = column("let_out_on", AT.get(kind, "string"), "time", values=values.get(kind, []))
    columns = [of if c.name == "let_out_on" else c for c in RELEASES.columns]
    return _changed(KNOWN, "dam.releases", columns=columns)


# ======================================================================================
# What a period says that its rows alone do not
# ======================================================================================

BY_DAY = {"table": "dam.releases", "column": "let_out_on", "label": "day", "time_grain": "day"}
LOW = {"table": "dam.levels", "filters": [_on("levels.litres", "<", "60")]}
IN_SEPTEMBER = ["2026-09-01", "2026-09-30"]
MORE: dict[str, tuple[QuerySpec, dict, Any]] = {
    "the month before the first": (
        _spec(
            _sum("releases"),
            {"label": "before", "derive": {"op": "previous", "of": 0}},
            dimensions=[BY_DAY | {"time_grain": "month"}],
            filters=FROM_TO,
        ),
        _of(DAY),
        [["2026-05-01", "40", "4"]],
    ),
    "a month there is no data of": (
        _spec(_count("releases"), filters=[_on(DAY, "between", IN_SEPTEMBER)]),
        _of(DAY, *IN_SEPTEMBER),
        [[None]],
    ),
    "the tanks read on its last day": (
        _spec(
            _count("gauges"),
            filters=[_on("gauges.dt", ">=", MAY[0]), _on("gauges.dt", "<=", MAY[1])],
        ),
        _of("gauges.dt"),
        [["2"]],
    ),
    # Of tank a, below 60 on 1 June alone, two in May.
    "the readings of its days": (
        _spec(_count("releases"), rows_in=[LOW], filters=FROM_TO),
        _of(DAY),
        [["1"]],
    ),
}


@pytest.mark.parametrize("what", MORE)
def test_all_a_period_says_is_said_of_the_days_conditions_say(what):
    asked, period, want = MORE[what]
    kept = [c for c in asked.filters if getattr(c, "column", None) not in ("let_out_on", "dt")]
    of_period = QuerySpec.model_validate(
        asked.model_dump(exclude_defaults=True) | {"filters": kept, "period": period}
    )
    rows, said = _asked(KNOWN, asked, ROWS)
    assert rows == want
    assert (rows, said) == _asked(KNOWN, of_period, ROWS)


def test_a_calendar_runs_from_the_first_of_the_days_to_the_last():
    asked = _spec(_count("releases"), dimensions=[BY_DAY | {"fill": True}], filters=FROM_TO)
    rows, _ = _asked(KNOWN, asked, ROWS)
    assert [r[0] for r in rows] == [f"2026-05-{n:02}" for n in range(1, 32)]
    assert [r[0] for r in rows if r[1] != "0"] == ["2026-05-02", "2026-05-31"]


def test_several_days_of_a_snapshot_s_key_that_meet_are_read_and_no_other():
    """Two `between` were refused as two days, though they meet in the days of May."""
    key = "gauges.dt"
    two = [_on(key, "between", ["2026-04-01", MAY[1]]), _on(key, "between", [MAY[0], "2026-06-01"])]
    asked = _spec(_count("gauges"), filters=two)
    assert _read(KNOWN, asked) == _of(key) and _asked(KNOWN, asked, ROWS)[0] == [["2"]]
    # The first alone was the period, whose last day the other keeps no row of: 0 tanks.
    until = _spec(_count("gauges"), filters=[two[0], _on(key, "<=", "2026-05-15")])
    assert _read(KNOWN, until) == _of(key, "2026-04-01", "2026-05-15")
    assert _asked(KNOWN, until, ROWS)[0] == [["1"]]
    # The inner question of one that asks a period of its own reads its key as it did.
    outer = {"label": "tanks", "table": "over", "aggregation": "count"}
    by_tank = [{"table": "dam.gauges", "column": "tank_id", "label": "tank"}]
    inner = {"measures": [_sum("gauges")], "dimensions": by_tank, "filters": two}
    assert _read(KNOWN, _spec(outer, over=inner)) == _of(key)
    apart = _on(key, "in", ["2026-05-30", "2026-06-01"])
    never = [_on(key, "=", "2026-05-30"), _on(key, "=", "2026-05-31")]
    for refused in ([apart], [two[0], apart], never):
        assert _refused(KNOWN, _spec(_sum("gauges"), filters=refused)) == "period.key_condition"


def test_the_days_a_definition_is_made_of_are_no_days_of_the_question():
    """They say which rows are meant, before the first of the question's days too."""

    def defined(*filters: dict) -> dict:
        return {"all_of": list(filters), "held": "doc:0a1b2c3d@1"}

    late = defined(_on(DAY, ">=", "2026-05-15"))
    for beside in (late, {"any_of": [late, OF_B]}):
        said = as_period(KNOWN, _spec(_sum("releases"), filters=[beside, *FROM_TO]))
        assert said == _spec(_sum("releases"), filters=[beside], period=_of(DAY))
    alone = _spec(_sum("releases"), filters=[defined(*FROM_TO)])
    assert as_period(KNOWN, alone) is alone
    # The one day of a state's that a definition names is still the day it is read on.
    then = defined(_on("gauges.dt", "=", "2026-05-30"))
    in_may = [_on("gauges.dt", ">=", MAY[0]), _on("gauges.dt", "<=", MAY[1])]
    assert _asked(KNOWN, _spec(_sum("gauges"), filters=[then, *in_may]), ROWS)[0] == [["120"]]


def test_a_list_of_the_days_is_of_the_period():
    """Of a table's rows as they are, or of what they say."""
    listed = {"records_from": {"table": "dam.releases"}}
    for along, asked in (([TANK], listed), ([TANK, BUILT], listed), ([TANK], {})):
        assert _read(KNOWN, _spec(dimensions=along, filters=FROM_TO, **asked)) == _of(DAY)


def test_the_key_of_what_is_kept_whole_each_day_is_its_date_whatever_its_metrics_are_of():
    days = [_on("tanks.dt", ">=", MAY[0]), _on("tanks.dt", "<=", MAY[1])]
    assert _read(KEPT_WHOLE, _spec(_count("tanks"), filters=days)) == _of("tanks.dt")


def test_a_calendar_of_another_date_is_laid_out_beside_the_period_of_the_question_itself():
    along = [TANK | {"column": "checked_on", "label": "month", "time_grain": "month", "fill": True}]
    assert _read(TWO_DATES, _spec(_sum("releases"), dimensions=along, filters=FROM_TO)) == _of(DAY)


def test_a_state_at_the_end_is_that_of_the_last_of_the_days():
    """The last release of each tank by the end of May: tank a has one of June since."""
    state = {"one_row": LAST_OF_EACH | {"as_of": True}}
    asked = _spec(_count("releases"), filters=[*FROM_TO, state])
    of_period = _spec(_count("releases"), filters=[state], period=_of(DAY))
    assert _asked(KNOWN, asked, ROWS) == _asked(KNOWN, of_period, ROWS)
    assert _asked(KNOWN, asked, ROWS)[0] == [["2"]]


def test_a_figure_over_another_of_the_same_rows_is_of_the_period():
    known = _counted_by(KNOWN, _metric("releases", "let_out_on"))
    per_row = _sum("releases", divide_by="dam.releases.rows")
    assert _read(known, _spec(per_row, filters=FROM_TO)) == _of(DAY)
    assert _asked(known, _spec(per_row, filters=FROM_TO), ROWS)[0] == [["20.0"]]


def test_days_the_plan_refuses_are_read_as_they_are_written():
    """The plan is the one to say why."""
    asked = _spec(_sum("gauges"), filters=[_on("gauges.dt", "in", ["2026-05-30", "2026-06-01"])])
    with pytest.raises(KeyConditionRefused):
        as_period(KNOWN, asked)
    assert days_read(KNOWN, asked) is asked
    assert _read(KNOWN, days_read(KNOWN, _spec(_sum("releases"), filters=FROM_TO))) == _of(DAY)


def test_an_inner_question_s_days_are_the_period_of_its_own_rows():
    outer = {"label": "tanks", "table": "over", "aggregation": "count"}
    by_tank = [{"table": "dam.releases", "column": "tank_id", "label": "tank"}]
    inner = {"measures": [_sum("releases")], "dimensions": by_tank, "filters": FROM_TO}
    assert _read(KNOWN, _spec(outer, over=inner)) == _of(DAY)
    # Not of one laid out along another date: no plan has that of a period.
    by_month = {"column": "checked_on", "label": "month", "time_grain": "month"}
    for fill, period in ((True, None), (False, _of(DAY))):
        along = [TANK | by_month | {"fill": fill}]
        assert _read(TWO_DATES, _spec(outer, over=inner | {"dimensions": along})) == period
    # A period of the question itself is said of the rows it is over.
    asked = _spec(outer, over=inner, period=IN_DAYS)
    assert as_period(KNOWN, asked).over == asked.over


# ======================================================================================
# What stays a condition
# ======================================================================================

CHECKED = column("checked_on", "date", "time")
TWO_DATES = _changed(KNOWN, "dam.releases", columns=[*RELEASES.columns, CHECKED])
WHOLE = {"key_columns": ["dt", "tank_id"], "temporal_partition_keys": ["dt"]}
DT = column("dt", "string", "time", partition_key=True)
KEPT_WHOLE = _changed(KNOWN, "dam.tanks", columns=[DT, *TANKS.columns], **WHOLE).model_copy(
    update={"metrics": [_metric("tanks", "built_on")]}
)
JOINED = _changed(
    KNOWN, "dam.levels", columns=[*LEVELS.columns, column("filled_on", "date", "time")]
)
RELEASED = {"metric": "dam.releases.rows", "label": "released"}
LAST_OF_EACH = {"table": "dam.releases", "each": ["tank_id"], "by": "let_out_on"}


def _counted_by(known: KnowledgeSnapshot, *metrics: MetricKnowledge) -> KnowledgeSnapshot:
    return known.model_copy(update={"metrics": list(metrics)})


# Two metrics of the releases, each of a date of its own: the data is told of by the last.
BY_BOTH = _counted_by(
    TWO_DATES,
    _metric("releases", "checked_on"),
    _metric("releases", "let_out_on").model_copy(update={"id": "dam.releases.let_out"}),
)
PER_TANK = _counted_by(
    KNOWN,
    _metric("releases", "let_out_on", divide_by="dam.tanks.rows"),
    _metric("tanks", "built_on"),
)
TANK = {"table": "dam.releases", "column": "tank_id", "label": "tank"}
BUILT = {"table": "dam.tanks", "column": "built_on", "label": "built"}
SINCE_BUILT = {
    "column": {"table": "dam.releases", "column": "let_out_on"},
    "anchor": {"table": "dam.tanks", "column": "built_on"},
    "end_days": 90,
}
STAYS: dict[str, tuple[KnowledgeSnapshot, dict]] = {
    "no last day": (KNOWN, {"filters": [_on(DAY, ">=", MAY[0])]}),
    "no first day": (KNOWN, {"filters": [_on(DAY, "<=", MAY[1])]}),
    "days apart": (KNOWN, {"filters": [_on(DAY, "in", ["2026-05-02", "2026-05-31"])]}),
    "days one by one": (KNOWN, {"filters": [_on(DAY, "in", ["2026-05-30", "2026-05-31"])]}),
    "no day at all": (KNOWN, {"filters": [_on(DAY, ">=", MAY[1]), _on(DAY, "<=", MAY[0])]}),
    "all but a day": (KNOWN, {"filters": [_on(DAY, "!=", "2026-05-02")]}),
    "an alternative": (KNOWN, {"filters": [{"any_of": [IN_MAY, OF_B]}]}),
    "an alternative beside": (KNOWN, {"filters": [IN_MAY, {"any_of": [IN_MAY, OF_B]}]}),
    "a complement beside": (
        KNOWN,
        {"filters": [IN_MAY, {"none_of": [_on(DAY, "=", "2026-05-02")]}]},
    ),
    "one figure's own": (KNOWN, {"measures": [_sum("releases", IN_MAY), _count("releases")]}),
    "a figure of another table": (
        KNOWN,
        {"measures": [_sum("releases"), _count("tanks")], "filters": [IN_MAY]},
    ),
    "a figure of what is of the rows": (
        KNOWN,
        {"measures": [_sum("releases"), _count("gates")], "filters": [IN_MAY]},
    ),
    "another date of the rows": (
        TWO_DATES,
        {"filters": [_on("releases.checked_on", "between", MAY)]},
    ),
    "two dates of the rows": (
        TWO_DATES,
        {"filters": [IN_MAY, _on("releases.checked_on", "between", MAY)]},
    ),
    "a metric of another date": (BY_BOTH, {"measures": [RELEASED], "filters": [IN_MAY]}),
    "a metric over another table's": (PER_TANK, {"measures": [RELEASED], "filters": [IN_MAY]}),
    "a figure over another table's": (
        PER_TANK,
        {"measures": [_count("releases", divide_by="dam.tanks.rows")], "filters": [IN_MAY]},
    ),
    "a figure's own day of a state beside": (
        KNOWN,
        {
            "measures": [_count("gauges", _on("gauges.dt", ">=", MAY[1])), _sum("gauges")],
            "filters": [_on("gauges.dt", ">=", MAY[0]), _on("gauges.dt", "<=", MAY[1])],
        },
    ),
    "a list of two tables' columns": (
        KNOWN,
        {"measures": [], "dimensions": [TANK, BUILT], "filters": [IN_MAY]},
    ),
    "a tank's": (KNOWN, {"filters": [_on("tanks.built_on", "between", MAY)]}),
    "another release's": (KNOWN, {"filters": [IN_MAY | {"via": ["dam.the_one_before"]}]}),
    "a window's": (
        KNOWN,
        {"filters": [IN_MAY], "windows": [SINCE_BUILT]},
    ),
    "beside a period found later": (
        KNOWN,
        {"filters": [IN_MAY], "period_relative": {"relative": "last_month"}},
    ),
    "a state's other date": (
        JOINED,
        {
            "measures": [_sum("levels")],
            "filters": [_on("levels.filled_on", "between", MAY)],
        },
    ),
    "things kept whole each day": (
        KEPT_WHOLE,
        {"measures": [_count("tanks")], "filters": [_on("tanks.built_on", "between", MAY)]},
    ),
    "the day the last of each is told by": (
        KNOWN,
        {"filters": [IN_MAY, {"one_row": LAST_OF_EACH}]},
    ),
    "the day the last of each is told by where another is alike": (
        TWO_DATES,
        {
            "filters": [
                IN_MAY,
                {
                    "one_row": LAST_OF_EACH
                    | {"by": "checked_on", "then": [{"column": "let_out_on"}]}
                },
            ]
        },
    ),
}


@pytest.mark.parametrize("what", STAYS)
def test_days_a_period_would_say_otherwise_stay_conditions(what):
    known, asked = STAYS[what]
    more = {name: said for name, said in asked.items() if name != "measures"}
    spec = _spec(*asked.get("measures", [_sum("releases")]), **more)
    assert as_period(known, spec) is spec


def test_what_no_data_is_measured_by_is_none_of_a_date_its_period_is_not():
    """No tank was built in 1950 is 0. The data begins in 2026 of the water let out, and a period
    on another date of the rows is held to that all the same."""
    built = _changed(KNOWN, "dam.tanks", earliest_date="2026-01-01", newest_date="2026-06-01")
    columns = [column("met_on", "date", "time"), *TANKS.columns]
    of_two = _changed(built, "dam.tanks", columns=columns)
    rows = ROWS | {"dam.tanks": [(d, *r) for r in ROWS["dam.tanks"] for d in [r[1]]]}
    in_1950 = [_on("tanks.built_on", ">=", "1950-01-01"), _on("tanks.built_on", "<", "1951-01-01")]
    assert _asked(of_two, _spec(_count("tanks"), filters=in_1950), rows) == ([["0"]], [])


# ======================================================================================
# What the answer says
# ======================================================================================

# Of the releases kept by the day they arrived, a day never measured from the one they were of.
ARRIVED = _with("dam.releases", **BY_PARTITION, earliest_partition={"dt": "2026-04-30"}).model_copy(
    update={"metrics": [_metric("releases", "let_out_on")]}
)
ARRIVED_ROWS = ROWS | {"dam.releases": [(str(r[2]), *r) for r in ROWS["dam.releases"]]}
# The days of each, what was let out on them and what is said of the data there is of them.
MONTHS: dict[str, tuple[str, str, str, int, list[list[str]], str | None]] = {
    "all of it held": ("2026-05-01", "2026-05-31", "2026-06-01", 5, [["40"]], None),
    "held to its first day": (
        "2026-06-01",
        "2026-06-30",
        "2026-07-01",
        6,
        [["5"]],
        "period.covered_until",
    ),
    "none of it held": ("2026-09-01", "2026-09-30", "2026-10-01", 9, [], "period.no_data"),
}
NAMES = {5: "May", 6: "June", 9: "September"}


def _told(found: Answer) -> dict[str, Any]:
    """All that is said of an answer, but the spec it was made from and the time it took."""
    return found.model_dump(mode="json", exclude={"spec", "elapsed_ms"})


@pytest.mark.parametrize("known", ["as it is", "as it arrived"])
@pytest.mark.parametrize("month", MONTHS)
@pytest.mark.parametrize("language", ["ko", "en", "ja"])
def test_an_answer_says_of_days_written_as_conditions_what_it_says_of_the_period(
    language, month, known
):
    first, last, after, number, want, code = MONTHS[month]
    period, question = {
        "ko": (f"2026년 {number}월", "2026년 {}월에 흘려보낸 물은 모두 몇 리터야?"),
        "en": (f"{NAMES[number]} 2026", "How many litres were let out in {} 2026?"),
        "ja": (f"2026年{number}月", "2026年{}月に流した水は全部で何リットル?"),
    }[language]
    question = question.format(NAMES[number] if language == "en" else number)
    snapshot, rows = (KNOWN, ROWS) if known == "as it is" else (ARRIVED, ARRIVED_ROWS)
    on = {"table": "dam.releases", "column": "let_out_on"}
    said = {
        "period": {"period": {"start": first, "end": last, "column": on, "quote": period}},
        "conditions": {
            "filters": [_on(DAY, ">=", first), _on(DAY, "<", after)],
            "stated": [{"kind": "period", "quote": period}],
        },
    }
    told = {}
    for how, days in said.items():
        model = FakeModel({"answerable": True, "measures": [_sum("releases")]} | days)
        run = on_duck(snapshot, rows)
        found = answer(question, snapshot, client=model, model_id="m", run_sql=run, today=TODAY)
        assert found.status == ("answered" if want else "not_answerable"), found.message
        assert found.rows == want and len(model.calls) == 1
        told[how] = _told(found)
    # Which days were counted is said of the conditions, whose words nobody quoted, as before.
    [counted] = [n for n in told["conditions"]["notes"] if n["code"] == "sense.dated_by"]
    assert (counted["params"]["days"]["params"]) == {"start": first, "end": last}
    told["conditions"]["notes"].remove(counted)
    assert told["conditions"] == told["period"]
    codes = {n["code"] for n in told["period"]["notes"]}
    assert code is None or code in codes
    assert ("period.lag_unmeasured" in codes) == (known == "as it arrived")
