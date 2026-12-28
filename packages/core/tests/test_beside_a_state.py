"""What happened over a month, asked beside the state of its last day (settle.by_sense).

A question states one sense of time for all its figures. "The water left on the last day of May over
what was let out in it" is of two, and stated as a day's state it was refused for good: what was let
out is no state. Each figure is read by its own sense, as where none is stated, and the answer says
its days. The refusal stands where no figure is the state asked for (it would be answered with what
happened) and where what happened has no first day or no last. Of figures that have no sense of time
of their own, the answer says which rows a day's state was counted over: those of the days asked,
or those there are now where the table keeps no others. Made-up tables only."""

from datetime import date
from typing import Any

import pytest
from test_query import FakeModel
from test_query_semantics import column, join, on_duck, snapshot, table

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.answer import Answer, _compiled, answer
from core.query.period_coverage import said
from core.query.settle import by_sense
from core.query.spec import QuerySpec

TODAY = date(2026, 12, 24)
MAY = ["2026-05-01", "2026-05-31"]


def _dam(name: str, **extra: Any) -> dict[str, Any]:
    return {
        "key_columns": name.split(),
        "grain_columns": name.split(),
        "key_verified": True,
    } | extra


TANKS = table(
    "dam.tanks",
    [column("tank_id", "string", "identifier"), column("built_on", "date", "time")],
    **_dam("tank_id", role="dimension", time_character="current_state"),
)
# Read every evening: a row for each tank and day, the day a column like any other.
LEVELS = table(
    "dam.levels",
    [
        column("read_on", "date", "time"),
        column("tank_id", "string", "identifier"),
        column("litres", "bigint", "measure"),
    ],
    **_dam("read_on tank_id", role="snapshot", time_character="periodic"),
)
# The same, each day a partition.
GAUGES = table(
    "dam.gauges",
    [
        column("dt", "string", "time", partition_key=True),
        column("tank_id", "string", "identifier"),
        column("litres", "bigint", "measure"),
    ],
    **_dam("dt tank_id", role="snapshot", time_character="periodic"),
    temporal_partition_keys=["dt"],
    latest_partition={"dt": "2026-06-01"},
)
# As they are now: a row for each pump.
PUMPS = table(
    "dam.pumps",
    [
        column("pump_id", "string", "identifier"),
        column("tank_id", "string", "identifier"),
        column("litres_a_day", "bigint", "measure"),
    ],
    **_dam("pump_id", role="snapshot", time_character="current_state"),
)
RELEASES = table(
    "dam.releases",
    [
        column("release_id", "string", "identifier"),
        column("tank_id", "string", "identifier"),
        column("let_out_on", "date", "time"),
        column("litres", "bigint", "measure"),
    ],
    **_dam("release_id", time_character="event"),
)
# What each gate let out of a release.
GATES = table(
    "dam.gates",
    [
        column("release_id", "string", "identifier"),
        column("gate", "string", "code"),
        column("litres", "bigint", "measure"),
    ],
    **_dam("release_id gate", time_character="event"),
)
DAM = snapshot(
    [TANKS, LEVELS, GAUGES, PUMPS, RELEASES, GATES],
    [
        *(join(t.id, "dam.tanks", ("tank_id", "tank_id")) for t in (LEVELS, GAUGES, PUMPS)),
        join("dam.releases", "dam.tanks", ("tank_id", "tank_id")),
        join("dam.gates", "dam.releases", ("release_id", "release_id")),
    ],
)
_READ = [
    ("2026-04-30", "a", 90),
    ("2026-05-30", "a", 70),
    ("2026-05-30", "b", 50),
    ("2026-05-31", "a", 60),
    ("2026-05-31", "b", 40),
    ("2026-06-01", "a", 55),
]
# Of the last day of May 100 litres, of every day read in it 220; let out in May 40, before and
# after it 9.
ROWS: dict[str, list[tuple]] = {
    "dam.tanks": [("a", date(2026, 5, 3)), ("b", date(2020, 1, 1))],
    "dam.levels": [(date.fromisoformat(d), t, n) for d, t, n in _READ],
    "dam.gauges": list(_READ),
    "dam.pumps": [("p1", "a", 7), ("p2", "b", 3)],
    "dam.releases": [
        ("r1", "a", date(2026, 5, 2), 30),
        ("r2", "b", date(2026, 5, 31), 10),
        ("r3", "a", date(2026, 6, 1), 5),
        ("r4", "a", date(2026, 4, 30), 4),
    ],
    "dam.gates": [("r1", "x", 20), ("r1", "y", 10), ("r2", "x", 10), ("r3", "x", 5)],
}


def _on(place: str, op: str, value: Any) -> dict:
    of, name = place.split(".")
    return {"table": f"dam.{of}", "column": name, "op": op, "value": value}


def _sum(of: str, *filters: dict, name: str = "litres", **more: Any) -> dict:
    return {
        "table": f"dam.{of}",
        "aggregation": "sum",
        "column": name,
        "label": of,
        "filters": list(filters),
    } | more


def _count(of: str, *filters: dict, **more: Any) -> dict:
    return _sum(of, *filters, aggregation="count", **more) | {"column": None}


LAST_DAY = _on("levels.read_on", "=", "2026-05-31")
THAT_DAY = _on("gauges.dt", "=", "2026-05-31")
IN_MAY = _on("releases.let_out_on", "between", MAY)
LEFT, LET_OUT = _sum("levels", LAST_DAY), _sum("releases", IN_MAY)
RATE = {"label": "rate", "derive": {"op": "ratio", "of": 0, "other": 1}}
PERIOD = {"period": {"start": MAY[0], "end": MAY[1]}}


def _spec(*measures: dict, sense: str = "day_state", **more: Any) -> QuerySpec:
    return QuerySpec.model_validate(
        {"answerable": True, "measures": list(measures), "time_sense": sense} | more
    )


def _figures(spec: QuerySpec) -> list[list[str | None]]:
    """What the figures of a spec come to, read by its sense of time."""
    reading = by_sense(DAM, spec)
    assert not reading.refused, reading.refused
    made = _compiled(DAM, reading.spec, "?", TODAY, sense_read=reading.read)
    assert made.ready is not None, made.said
    return on_duck(DAM, ROWS)("", made.ready.sql).rows


ASKED = [
    ("2026년 5월 마지막 날 남은 물은 그 달에 내보낸 물의 몇 배야?", "2026년 5월"),
    ("How many times what was let out in May 2026 was the water left at its end?", "May 2026"),
    ("2026年5月の最終日に残っていた水は、その月に流した水の何倍?", "2026年5月"),
]


def _asked(question: str, spec: QuerySpec, *stated: str) -> tuple[Answer, FakeModel]:
    listed = [{"kind": "period", "quote": q} for q in stated]
    written = spec.model_dump(mode="json", exclude_defaults=True) | {"stated": listed}
    model = FakeModel(written | {"answerable": True})
    run = on_duck(DAM, ROWS)
    found = answer(question, DAM, client=model, model_id="m", run_sql=run, today=TODAY)
    return found, model


@pytest.mark.parametrize("listed", [True, False], ids=["the period listed", "not listed"])
@pytest.mark.parametrize(("question", "period"), ASKED, ids=["ko", "en", "ja"])
def test_a_month_s_events_beside_its_last_day_s_state_are_each_of_their_own_days(
    question, period, listed
):
    stated = (period,) if listed else ()
    found, model = _asked(question, _spec(LEFT, LET_OUT, RATE), *stated)
    assert found.status == "answered", found.message
    assert found.rows == [["100", "40", "2.5"]] and len(model.calls) == 1
    # Which days each is of is said, once, and nothing says the table has none.
    dated = [n.text for n in found.notes if n.code.startswith("sense.")]
    assert dated == [
        "levels: read_on이(가) 2026-05-31인 행으로 계산했습니다.",
        "releases: let_out_on이(가) 2026-05-01~2026-05-31인 행으로 계산했습니다.",
    ]
    # As where no sense of time is stated.
    unstated, _ = _asked(question, _spec(LEFT, LET_OUT, RATE, sense="unstated"), *stated)
    assert unstated.sql == found.sql


@pytest.mark.parametrize(("question", "period"), ASKED, ids=["ko", "en", "ja"])
def test_what_happened_is_not_given_for_the_state_asked(question, period):
    """The reason for the refusal: of what was let out alone, no figure is the state asked. How
    many tanks there are is none of a day, and how many ran dry on one is what happened on it."""
    tanks = _count("tanks", label="tanks")
    dry = _count("levels", _on("levels.litres", "=", "0") | {"reading": "entries"}, LAST_DAY)
    for beside in ([], [tanks], [dry], [_sum("levels")]):
        found, _ = _asked(question, _spec(*beside, LET_OUT), period)
        assert found.status == "not_answerable" and found.refusal is not None
        assert found.refusal.code == "sense.event_period"
        assert found.refusal.params["measure"] == "releases"


OF_A = _on("levels.tank_id", "=", "a")


def _of_a(which: str, *days: dict, by: str = "read_on") -> dict:
    """The first or the last reading of one tank."""
    return _sum("levels", OF_A, *days, aggregation=which, by=by)


FROM = _on("levels.read_on", ">=", "2026-05-30")
UNTIL = _on("levels.read_on", "<=", "2026-05-31")
# A snapshot's figure of one day, and what each question comes to: by its conditions, the question's
# period or neither.
OF_ONE_DAY = {
    "a day": (LEFT, {}, "100"),
    "a list of a day": (_sum("levels", _on("levels.read_on", "in", ["2026-05-31"])), {}, "100"),
    "from a day to itself": (
        _sum("levels", _on("levels.read_on", "between", ["2026-05-31", "2026-05-31"])),
        {},
        "100",
    ),
    "from a day, to it": (
        _sum("levels", _on("levels.read_on", ">", "2026-05-30"), UNTIL),
        {},
        "100",
    ),
    "a day of the period": (LEFT, PERIOD, "100"),
    "the last of the period": (_of_a("last"), PERIOD, "60"),
    "the last until a day": (_of_a("last", UNTIL), {}, "60"),
    "the first from a day": (_of_a("first", FROM), {}, "70"),
    "the newest partition": (_sum("gauges"), {}, "55"),
    "how many on a day of the period": (_count("gauges"), PERIOD, "2"),
    "the last partition of the period": (
        _sum("gauges", _on("gauges.tank_id", "=", "a"), aggregation="last", by="dt"),
        PERIOD,
        "60",
    ),
    "as they are now": (_sum("pumps", name="litres_a_day"), {}, "10"),
}


@pytest.mark.parametrize("kind", OF_ONE_DAY)
def test_a_state_is_a_snapshot_s_figure_of_one_day(kind):
    state, asked, value = OF_ONE_DAY[kind]
    let_out = _sum("releases") if asked else LET_OUT
    for figures in ([state, let_out], [let_out, state]):
        spec = _spec(*figures, **asked)
        assert sorted(_figures(spec)[0]) == sorted([value, "40"])
        assert _figures(spec) == _figures(spec.model_copy(update={"time_sense": "unstated"}))


@pytest.mark.parametrize(
    ("state", "asked"),
    [
        (_sum("levels"), {}),
        (_sum("levels", _on("levels.read_on", "between", MAY)), {}),
        (_sum("levels", UNTIL), {}),
        (_sum("levels", _on("levels.read_on", "in", MAY)), {}),
        (_sum("levels"), PERIOD),
        (_sum("levels", aggregation="avg"), PERIOD),
        (_count("levels"), PERIOD),
        # Of one day, and nothing would say which: the last of all, or until no day it says.
        (_of_a("last"), {}),
        (_of_a("last", FROM), {}),
        (_of_a("first", UNTIL), {}),
        (_of_a("last", UNTIL, _on("levels.read_on", ">=", "2026-06-01")), {}),
        # Of either of two days: a tree says no first and no last.
        (_sum("levels", {"any_of": [LAST_DAY, _on("levels.read_on", "=", "2026-05-30")]}), {}),
        (_sum("gauges", {"any_of": [THAT_DAY, _on("gauges.dt", "=", "2026-05-30")]}), {}),
        (_sum("gauges"), PERIOD),
        (_sum("gauges", aggregation="count_distinct", name="tank_id"), PERIOD),
        (_sum("pumps", name="litres_a_day"), PERIOD),
        # A partition a day is read on its newest where the question has no period, whatever days
        # a condition keeps: none is left of those before it.
        (_sum("gauges", _on("gauges.dt", "<=", "2026-05-31")), {}),
        (_sum("gauges", _on("gauges.dt", "not in", ["2026-06-01"])), {}),
        (_sum("gauges", _on("gauges.dt", "<", "2026-06-01"), aggregation="last", by="dt"), {}),
        # The day before the question's period, of which it has no row.
        (_sum("levels", _on("levels.read_on", "=", "2026-04-30")), PERIOD),
        (_of_a("last", _on("levels.read_on", "<=", "2026-04-30")), PERIOD),
        (_sum("levels", _on("levels.read_on", "between", ["2026-04-30", "2026-05-31"])), PERIOD),
    ],
)
def test_a_snapshot_added_up_over_days_is_no_state_to_stand_beside(state, asked):
    """Whatever the writer calls it: the water of each evening counted again for the next."""
    let_out = _sum("releases") if asked else LET_OUT
    # Nor does a figure of one day stand for one of several: neither is what was asked.
    for figures in ([state, let_out], [let_out, state], [LEFT, state, let_out]):
        reading = by_sense(DAM, _spec(*figures, **asked))
        assert reading.code == "sense.event_period" and reading.params["measure"] == "releases"


def _with(table_id: str, **changed: Any) -> KnowledgeSnapshot:
    """The dam's knowledge with one of its tables otherwise."""
    tables = [t.model_copy(update=changed) if t.id == table_id else t for t in DAM.tables]
    return DAM.model_copy(update={"tables": tables})


def test_the_day_of_a_state_is_the_one_its_table_is_kept_by():
    """The rows of the tanks last cleaned on one day are of every day they were read since."""
    cleaned = column("cleaned_on", "date", "time")
    known = _with("dam.levels", columns=[*LEVELS.columns, cleaned])
    assert not by_sense(known, _spec(LEFT, LET_OUT)).refused
    day = _on("levels.cleaned_on", "=", "2026-05-31")
    for state in (_sum("levels", day), _of_a("last", UNTIL, by="cleaned_on")):
        assert by_sense(known, _spec(state, LET_OUT)).code == "sense.event_period"
    # So are those of the tanks cleaned in the question's period, the last of them too.
    on = {"column": {"table": "dam.levels", "column": "cleaned_on"}}
    for state in (_sum("levels"), _of_a("last")):
        spec = _spec(state, _sum("releases"), period=PERIOD["period"] | on)
        assert by_sense(known, spec).code == "sense.event_period"


@pytest.mark.parametrize("character", ["periodic", "event", None])
def test_a_snapshot_not_known_to_be_as_it_is_now_is_no_state_of_a_day(character):
    """Of a table that says no day of its rows, only what keeps one of each thing is a state."""
    beside = _spec(_sum("pumps", name="litres_a_day"), LET_OUT)
    assert not by_sense(DAM, beside).refused
    known = _with("dam.pumps", time_character=character)
    assert by_sense(known, beside).code == "sense.event_period"


@pytest.mark.parametrize(
    "of_days",
    [
        [],
        [_on("releases.let_out_on", "<=", "2026-05-31")],
        [_on("releases.let_out_on", ">=", "2026-05-01")],
        [_on("releases.let_out_on", "in", MAY)],
        [_on("releases.let_out_on", ">=", MAY[1]), _on("releases.let_out_on", "<=", MAY[0])],
        [{"any_of": [IN_MAY, _on("releases.litres", ">", "5")]}],
        [_on("tanks.built_on", "between", MAY)],
        [LAST_DAY],
    ],
    ids=["none", "no first", "no last", "a list", "no day", "a tree", "a tank's", "the state's"],
)
def test_what_happened_with_no_first_or_no_last_day_is_still_refused(of_days):
    """A total running to a day is no definition's (sense.event_day), beside a state too."""
    for figures in ([LEFT, _sum("releases", *of_days)], [_sum("releases", *of_days), LEFT]):
        reading = by_sense(DAM, _spec(*figures))
        assert reading.code == "sense.event_period" and reading.params["measure"] == "releases"


def test_the_days_are_those_of_the_event_and_not_of_what_its_rows_belong_to():
    # The part of a release is of the day it was let out.
    parts = _sum("gates", IN_MAY)
    assert _figures(_spec(LEFT, parts, RATE)) == [["100", "40", "2.5"]]
    let_out = {"column": {"table": "dam.releases", "column": "let_out_on"}}
    by_release = _spec(LEFT, _sum("gates"), period=PERIOD["period"] | let_out)
    assert not by_sense(DAM, by_release).refused
    # What was let out of the tanks built in May is of every day there is.
    built = PERIOD["period"] | {"column": {"table": "dam.tanks", "column": "built_on"}}
    for releases in (_sum("releases"), _sum("gates")):
        reading = by_sense(DAM, _spec(LEFT, releases, period=built))
        assert reading.code == "sense.event_period"


ONE_DAY = {"period": {"start": MAY[1], "end": MAY[1]}}


@pytest.mark.parametrize(("question", "period"), ASKED, ids=["ko", "en", "ja"])
def test_what_happened_in_a_month_is_not_counted_over_the_state_s_day_alone(question, period):
    """Every figure is counted over the question's period, and a partition's day written as a
    condition of all of it is that period: what was let out in May was that day's, unsaid."""
    found, _ = _asked(question, _spec(_sum("gauges"), LET_OUT, RATE, filters=[THAT_DAY]), period)
    assert found.status == "not_answerable" and found.refusal is not None
    assert found.refusal.code == "sense.event_period"


@pytest.mark.parametrize(
    ("state", "asked"), [(_sum("levels"), ONE_DAY), (_sum("gauges"), {"filters": [THAT_DAY]})]
)
def test_what_happened_on_the_day_asked_is_read_of_that_day_alone(state, asked):
    # What was let out that day, asked beside the state it was left in, is that day's.
    for of_day in ([], [_on("releases.let_out_on", "=", MAY[1])]):
        assert _figures(_spec(state, _sum("releases", *of_day), **asked)) == [["100", "10"]]
    until_june = _on("releases.let_out_on", "between", ["2026-05-31", "2026-06-01"])
    for of_more in ([IN_MAY], [until_june], [_on("releases.let_out_on", "in", MAY)]):
        reading = by_sense(DAM, _spec(state, _sum("releases", *of_more), **asked))
        assert reading.code == "sense.event_period" and reading.params["measure"] == "releases"


def test_days_a_first_and_a_last_do_not_say_are_not_read_as_the_period_s():
    """Of what was let out on either of two days, or on days reached by a way a condition names,
    which of them the question's period holds is not said."""
    april = _on("releases.let_out_on", "=", "2026-04-30")
    either = {"any_of": [april, _on("releases.let_out_on", "=", MAY[1])]}
    by_way = april | {"via": ["dam.gates->dam.releases"]}
    on = {"column": {"table": "dam.releases", "column": "let_out_on"}}
    for let_out in (_sum("releases", either), _sum("gates", by_way)):
        reading = by_sense(DAM, _spec(LEFT, let_out, period=PERIOD["period"] | on))
        assert reading.code == "sense.event_period"


def test_a_period_named_on_one_figure_s_date_is_of_the_other_s_too():
    """The level of the last day of April beside what was let out in May: none, and unsaid."""
    on = {"column": {"table": "dam.releases", "column": "let_out_on"}}
    asked = {"period": PERIOD["period"] | on}
    for day, refused in ((MAY[1], False), ("2026-04-30", True)):
        state = _sum("levels", _on("levels.read_on", "=", day))
        assert bool(by_sense(DAM, _spec(state, _sum("releases"), **asked)).refused) is refused


# What was let out, a partition for each day it was, beside that day as a column like any other.
BY_PARTITION = {
    "columns": [column("dt", "string", "time", partition_key=True), *RELEASES.columns],
    "temporal_partition_keys": ["dt"],
    "latest_partition": {"dt": "2026-06-01"},
}
ROWS_BY_PARTITION = ROWS | {"dam.releases": [(str(r[2]), *r) for r in ROWS["dam.releases"]]}


@pytest.mark.parametrize("state", [LEFT, _sum("gauges"), _sum("pumps", name="litres_a_day")])
@pytest.mark.parametrize(("question", "period"), ASKED, ids=["ko", "en", "ja"])
def test_what_happened_is_not_counted_on_the_newest_partition_alone(question, period, state):
    """With no period of the question such a table is read on the partitions of the days a figure's
    conditions say (definition table days.said): what was let out in May came to 0."""
    known = _with("dam.releases", **BY_PARTITION)
    from_to = [_on("releases.dt", ">=", MAY[0]), _on("releases.dt", "<=", MAY[1])]
    for in_may in ([IN_MAY], from_to):
        written = _spec(state, _sum("releases", *in_may)).model_dump(mode="json")
        model = FakeModel(written | {"stated": [{"kind": "period", "quote": period}]})
        run = on_duck(known, ROWS_BY_PARTITION)
        found = answer(question, known, client=model, model_id="m", run_sql=run, today=TODAY)
        assert found.status == "answered", found.message
        assert found.rows == [[OF_THE_STATE[state["label"]], "40"]]


# The water left that evening, on the newest partition, and what the pumps raise.
OF_THE_STATE = {"levels": "100", "gauges": "55", "pumps": "10"}


def test_the_newest_partition_of_an_event_is_not_the_days_of_its_parts_either():
    known = _with("dam.releases", **BY_PARTITION)
    parts = by_sense(known, _spec(LEFT, _sum("gates", IN_MAY)))
    assert not parts.refused
    made = _compiled(known, parts.spec, "?", TODAY, sense_read=parts.read)
    assert made.ready is None and made.refusal is not None
    assert made.refusal.code == "plan.unplanned"
    # With a period of the question, the partitions of its days are read.
    for asked in ({}, {"column": {"table": "dam.releases", "column": "dt"}}):
        spec = _spec(LEFT, _sum("releases"), period=PERIOD["period"] | asked)
        reading = by_sense(known, spec)
        assert not reading.refused
        made = _compiled(known, reading.spec, "?", TODAY, sense_read=reading.read)
        assert made.ready is not None, made.said
        assert on_duck(known, ROWS_BY_PARTITION)("", made.ready.sql).rows == [["100", "40"]]


def test_a_partition_s_day_of_one_figure_is_left_to_the_plan_beside_a_state():
    """The plan says how such a day is written (period.key_condition), and counts nothing; what
    happened alone is refused here all the same."""
    for let_out in (LET_OUT, _sum("releases")):
        reading = by_sense(DAM, _spec(_sum("gauges", THAT_DAY), let_out))
        assert not reading.refused
        made = _compiled(DAM, reading.spec, "?", TODAY, sense_read=reading.read)
        assert made.ready is None and made.refusal is not None
        assert made.refusal.code == "period.key_condition"
    for others in ([], [_count("tanks", label="tanks")]):
        spec = _spec(*others, LET_OUT, filters=[_on("gauges.dt", "in", MAY)])
        assert by_sense(DAM, spec).code == "sense.event_period"


@pytest.mark.parametrize("sense", ["to_date", "period"])
def test_only_a_state_of_a_day_is_stood_beside(sense):
    """A total to a day asked of events is no definition's, whatever stands beside them; and what
    happened in a period is what was asked."""
    reading = by_sense(DAM, _spec(LEFT, LET_OUT, sense=sense))
    if sense == "to_date":
        assert reading.code == "sense.event_period"
    else:
        assert not reading.refused and not reading.apart


@pytest.mark.parametrize(("of", "refused"), [("levels", False), ("releases", True)])
def test_a_metric_beside_what_happened_is_judged_by_its_table_too(of, refused):
    metric = MetricKnowledge(
        id=f"dam.{of}.litres",
        name="litres",
        label="Litres",
        table=f"dam.{of}",
        aggregation="sum",
        target_column="litres",
        time_column="read_on" if of == "levels" else "let_out_on",
        description="",
        filters=[],
    )
    known = DAM.model_copy(update={"metrics": [metric]})
    kept = LAST_DAY if of == "levels" else IN_MAY
    litres = {"metric": metric.id, "label": "Litres", "filters": [kept]}
    reading = by_sense(known, _spec(litres, _count("releases", IN_MAY)))
    assert (reading.code == "sense.event_period") is refused
    if not refused:
        # Over days it is no state, as a figure of the table's rows is none.
        every = by_sense(known, _spec(litres | {"filters": []}, _count("releases", IN_MAY)))
        assert every.code == "sense.event_period"


def test_a_question_over_an_inner_one_is_read_alike():
    by_tank = [
        {"table": "dam.levels", "column": "tank_id", "label": "tank"},
    ]
    mean = {"table": "over", "column": "m0", "aggregation": "avg", "label": "mean"}
    every = {"table": "over", "column": "m1", "aggregation": "sum", "label": "all"}

    def asked(*figures: dict) -> QuerySpec:
        return _spec(mean, every, over={"measures": list(figures), "dimensions": by_tank})

    reading = by_sense(DAM, asked(LEFT, LET_OUT))
    assert not reading.refused and reading.apart == (0, 1)
    days = [n.text for n in said(DAM, asked(LEFT, LET_OUT), None, reading.apart)]
    assert len(days) == 2 and "2026-05-31인" in days[0] and "2026-05-01~2026-05-31" in days[1]
    assert by_sense(DAM, asked(_sum("levels"), LET_OUT)).code == "sense.event_period"


def test_the_day_of_a_state_is_said_beside_a_period_of_every_figure():
    question, period = ASKED[1]
    asked = {"period": PERIOD["period"] | {"quote": period}}
    found, _ = _asked(question, _spec(LEFT, _sum("releases"), **asked), period)
    assert found.status == "answered" and found.rows == [["100", "40"]]
    assert [n.text for n in found.notes if n.code.startswith("sense.")] == [
        "levels: read_on이(가) 2026-05-31인 행으로 계산했습니다."
    ]


def test_a_state_of_no_day_is_said_to_have_no_condition_on_one():
    question = "How many times what was let out in May 2026 can the pumps move a day?"
    found, _ = _asked(question, _spec(_sum("pumps", name="litres_a_day"), LET_OUT))
    assert found.status == "answered" and found.rows == [["10", "40"]]
    assert [n.text for n in found.notes if n.code.startswith("sense.")] == [
        "releases: let_out_on이(가) 2026-05-01~2026-05-31인 행으로 계산했습니다.",
        "pumps: 날짜 조건 없이 계산했습니다.",
    ]
    # A partition a day is read on its newest, which the plan says.
    found, _ = _asked(question, _spec(_sum("gauges"), LET_OUT))
    assert found.rows == [["55", "40"]]
    assert not any("gauges" in n.text for n in found.notes if n.code.startswith("sense."))


def test_a_partition_a_day_is_not_said_to_have_no_day_whatever_its_table_is_called():
    known = _with("dam.gauges", role="dimension")
    asked = _spec(_sum("gauges"), LEFT, LET_OUT)
    reading = by_sense(known, asked)
    said_of = " ".join(n.text for n in said(known, asked, None, reading.apart))
    assert "levels" in said_of and "releases" in said_of and "gauges" not in said_of
    # What happened keeps its days where every table is kept so.
    known = _with("dam.releases", **BY_PARTITION)
    asked = _spec(_count("gauges"), LET_OUT, **PERIOD)
    reading = by_sense(known, asked)
    assert [n.text for n in said(known, asked, None, reading.apart)] == [
        "releases: let_out_on이(가) 2026-05-01~2026-05-31인 행으로 계산했습니다."
    ]


AS_NOW = "날짜로 나뉘지 않는 표라 지금 있는 행으로 셌습니다."
THE_DAY_BEFORE = _on("levels.read_on", "=", "2026-05-30")
LEFT_ON = [
    ("2026년 5월 31일에 남은 물은 그 전날보다 얼마나 적어?", "2026년 5월 31일"),
    ("How much less water was left on May 31, 2026 than the day before?", "May 31, 2026"),
    ("2026年5月31日に残っていた水は、その前日よりどれだけ少ない?", "2026年5月31日"),
]


@pytest.mark.parametrize("listed", [True, False], ids=["the period listed", "not listed"])
@pytest.mark.parametrize(("question", "period"), LEFT_ON, ids=["ko", "en", "ja"])
def test_a_state_of_a_day_is_said_to_be_of_that_day_and_not_of_the_rows_there_are_now(
    question, period, listed
):
    """A row for each tank and day, the day a column like any other: the figure is of the day its
    condition keeps. It was said to be counted over the rows there are now, of a table with no
    dates."""
    before = _sum("levels", THE_DAY_BEFORE, label="before")
    less = {"label": "less", "derive": {"op": "difference", "of": 0, "other": 1}}
    stated = (period,) if listed else ()
    found, model = _asked(question, _spec(LEFT, before, less), *stated)
    assert found.status == "answered", found.message
    assert found.rows == [["100", "120", "-20"]] and len(model.calls) == 1
    assert [n.text for n in found.notes if n.code.startswith("sense.")] == [
        "levels: read_on이(가) 2026-05-31인 행으로 계산했습니다.",
        "before: read_on이(가) 2026-05-30인 행으로 계산했습니다.",
    ]
    unstated, _ = _asked(question, _spec(LEFT, before, less, sense="unstated"), *stated)
    assert unstated.sql == found.sql


def _rows_said(known: KnowledgeSnapshot, spec: QuerySpec) -> list[str]:
    """What an answer says of the rows its figures are of, by their sense of time."""
    reading = by_sense(known, spec)
    assert not reading.refused and reading.spec.time_sense == "unstated"
    return [n.text for n in (*said(known, spec, None, reading.apart), *reading.notes)]


@pytest.mark.parametrize(
    ("figure", "asked", "expected"),
    [
        (_sum("pumps", name="litres_a_day"), {}, [f"pumps: {AS_NOW}"]),
        (_count("tanks"), {}, [f"tanks: {AS_NOW}"]),
        # What is so now of the tanks there were by a day is not what was so on it.
        (
            _count("tanks", _on("tanks.built_on", "<=", "2026-05-31")),
            {},
            ["tanks: built_on이(가) 2026-05-31까지인 행으로 계산했습니다.", f"tanks: {AS_NOW}"],
        ),
        (LEFT, {}, ["levels: read_on이(가) 2026-05-31인 행으로 계산했습니다."]),
        (_sum("levels"), {"filters": [UNTIL, FROM]}, [
            "levels: read_on이(가) 2026-05-30~2026-05-31인 행으로 계산했습니다."
        ]),
        # Of every day there is: no day is asked, and none of them is now.
        (_sum("levels"), {}, ["levels: 날짜 조건 없이 계산했습니다."]),
        # Of the question's period, or a figure for each day: the question says it.
        (_of_a("last"), PERIOD, []),
        (_sum("levels"), {"dimensions": [
            {"table": "dam.levels", "column": "read_on", "label": "day", "time_grain": "day"}
        ]}, []),
    ],
    ids=["as now", "things", "things by a day", "a day", "days", "every day", "a period", "each"],
)  # fmt: skip
def test_the_rows_there_are_now_are_said_only_of_a_table_that_keeps_no_others(
    figure, asked, expected
):
    assert _rows_said(DAM, _spec(figure, **asked)) == expected
    # An inner question's figures are said alike.
    counted = figure["table"]
    by_tank = [{"table": counted, "column": "tank_id", "label": "tank"}]
    whole = {"table": "over", "column": "m0", "aggregation": "sum", "label": "all"}
    if "dimensions" not in asked:
        inner = {"measures": [figure], "dimensions": by_tank, "filters": asked.get("filters", [])}
        outer = {k: v for k, v in asked.items() if k != "filters"}
        assert _rows_said(DAM, _spec(whole, over=inner, **outer)) == expected


def test_each_figure_of_a_state_is_said_for_itself():
    asked = _spec(_sum("pumps", name="litres_a_day"), LEFT, _count("tanks"))
    assert _rows_said(DAM, asked) == [
        "levels: read_on이(가) 2026-05-31인 행으로 계산했습니다.",
        f"pumps, tanks: {AS_NOW}",
    ]


@pytest.mark.parametrize("character", ["periodic", "event", None])
@pytest.mark.parametrize("role", ["snapshot", "dimension", "other"])
def test_a_table_kept_by_date_is_told_by_its_rows_and_not_by_what_it_is_called(role, character):
    known = _with("dam.levels", role=role, time_character=character)
    assert _rows_said(known, _spec(LEFT)) == [
        "levels: read_on이(가) 2026-05-31인 행으로 계산했습니다."
    ]
    assert _rows_said(known, _spec(_sum("levels"))) == ["levels: 날짜 조건 없이 계산했습니다."]
    # Its day a text no one knows for a date: only what its rows are in time says so.
    text = [column("read_on", "string", "code"), *LEVELS.columns[1:]]
    known = _with("dam.levels", role=role, time_character=character, columns=text)
    said_so = f"levels: {AS_NOW}" if character is None else "levels: 날짜 조건 없이 계산했습니다."
    assert _rows_said(known, _spec(_sum("levels"))) == [said_so]


@pytest.mark.parametrize("role", ["dimension", "other"])
def test_the_newest_partition_is_said_by_the_plan_alone(role):
    """Of a table called no snapshot too, whose rows were said to be of no date beside it."""
    of_each = {"grain_columns": ["tank_id"], "time_character": None}
    for changed in ({}, of_each):
        known = _with("dam.gauges", role=role, **changed)
        reading = by_sense(known, _spec(_sum("gauges")))
        assert not reading.refused and not reading.notes and not reading.apart
        made = _compiled(known, reading.spec, "?", TODAY, sense_read=reading.read)
        assert made.ready is not None
        assert [n.code for n in made.ready.notes] == ["period.latest"]
        assert _rows_said(known, _spec(_sum("gauges", THAT_DAY))) == [
            "gauges: dt이(가) 2026-05-31인 행으로 계산했습니다."
        ]
