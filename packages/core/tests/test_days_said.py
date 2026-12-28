"""What happened on the days a question's conditions say, of a table kept in a partition for each
day (definition table days.said).

A question of no period is of such a table's newest partition. "The water let out in May", its days
written as conditions, was counted there alone: 0 litres, and nothing said so. It is counted on the
partitions its days can be in, as over a period of the same days, whatever form they are written in
and wherever: the question's conditions, a figure's own, those of the rows elsewhere or of a
funnel's steps. A figure of no days is of the newest partition still, and is not read at once with
one of some. Made-up tables only."""

from datetime import date, datetime
from typing import Any

import pytest
from oracle.engine import differ
from test_beside_a_state import (
    BY_PARTITION,
    DAM,
    IN_MAY,
    LEFT,
    LET_OUT,
    MAY,
    RATE,
    ROWS_BY_PARTITION,
    TODAY,
    _count,
    _on,
    _sum,
    _with,
)
from test_beside_a_state import ROWS as ROWS_UNPARTED
from test_query import FakeModel
from test_query_semantics import column, join, on_duck, table

from core.knowledge.model import GeoColumns, KnowledgeSnapshot, PartitionLag
from core.query.answer import _compiled, answer
from core.query.plan import compile_plan
from core.query.scan_estimate import estimate
from core.query.settle import by_sense
from core.query.spec import QuerySpec

APRIL = ["2026-04-01", "2026-04-30"]
# Let out: in May 30 of tank a and 10 of b, on 1 June 5 and on 30 April 4 of a; each release in the
# partition of its day. Nothing says how far a day can be from its partition but what is measured.
KEPT = _with("dam.releases", **BY_PARTITION, earliest_partition={"dt": "2026-01-01"})
ROWS = ROWS_BY_PARTITION


def _lagged(known: KnowledgeSnapshot, low: int, high: int, name: str = "let_out_on"):
    """The knowledge with how far a date was measured to be from the partition it is in."""
    lag = PartitionLag(min_days=low, max_days=high, first="2026-01-01", last="2026-06-01", rows=9)
    return _changed(known, "dam.releases", partition_lag={name: lag})


def _changed(known: KnowledgeSnapshot, table_id: str, **changed: Any) -> KnowledgeSnapshot:
    tables = [t.model_copy(update=changed) if t.id == table_id else t for t in known.tables]
    return known.model_copy(update={"tables": tables})


def _spec(*measures: dict, **more: Any) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures)} | more)


def _made(known: KnowledgeSnapshot, spec: QuerySpec):
    reading = by_sense(known, spec)
    assert not reading.refused, reading.refused
    return _compiled(known, reading.spec, "?", TODAY, sense_read=reading.read)


def _asked(known: KnowledgeSnapshot, spec: QuerySpec, rows: Any = ROWS) -> tuple[Any, list[str]]:
    """What a question comes to, and what is said of the partitions it was read on."""
    made = _made(known, spec)
    assert made.ready is not None, made.said
    notes = [*made.ready.notes, *made.ready.basis]
    said = [n.code for n in notes if n.code.startswith(("period.", "scan."))]
    return on_duck(known, rows)("", made.ready.sql).rows, said


def _refused(known: KnowledgeSnapshot, spec: QuerySpec) -> str:
    made = _made(known, spec)
    assert made.ready is None and made.refusal is not None
    return made.refusal.code


def _part(place: str, part: str, op: str, value: Any) -> dict:
    return _on(place, op, value) | {"column": f"{place.split('.')[1]}.{part}"}


OF_B = _on("releases.tank_id", "=", "b")
TANK = {"table": "dam.releases", "column": "tank_id", "label": "tank"}
BY_TANK = {"dimensions": [TANK]}
BY_MONTH = {
    "dimensions": [
        {"table": "dam.releases", "column": "let_out_on", "label": "month", "time_grain": "month"}
    ]
}
IN_THE_MONTH = {"period": {"start": MAY[0], "end": MAY[1]}}
LAGS, ALL = "period.lag_unmeasured", "period.whole"
# Each way of saying days of a date `d`, the litres let out on them, and what is said of the
# partitions read where the date is another than theirs and was never measured from it: every one
# for that, or for days of no first and no last.
WAYS: dict[str, tuple[Any, str, str]] = {
    "a day": (lambda d: [_on(d, "=", "2026-05-31")], "10", LAGS),
    "a list of a day": (lambda d: [_on(d, "in", ["2026-05-31"])], "10", LAGS),
    "either of two days": (lambda d: [_on(d, "in", ["2026-04-30", "2026-05-31"])], "14", LAGS),
    "from a day to one": (lambda d: [_on(d, "between", MAY)], "40", LAGS),
    "from a day, before one": (
        lambda d: [_on(d, ">=", MAY[0]), _on(d, "<", "2026-06-01")],
        "40",
        LAGS,
    ),
    "after a day, to one": (
        lambda d: [_on(d, ">", "2026-04-30"), _on(d, "<=", MAY[1])],
        "40",
        LAGS,
    ),
    "from a day on": (lambda d: [_on(d, ">=", MAY[0])], "45", LAGS),
    "up to a day": (lambda d: [_on(d, "<=", MAY[1])], "44", LAGS),
    "two months": (
        lambda d: [{"any_of": [_on(d, "between", MAY), _on(d, "between", APRIL)]}],
        "44",
        LAGS,
    ),
    "a day, of a tank": (lambda d: [{"all_of": [_on(d, "=", "2026-05-31"), OF_B]}], "10", LAGS),
    "a month": (lambda d: [_part(d, "year_month", "=", "2026-05")], "40", ALL),
    "a month of a year": (
        lambda d: [_part(d, "year", "=", "2026"), _part(d, "month_of_year", "=", "5")],
        "40",
        ALL,
    ),
    "any but a day": (lambda d: [_on(d, "!=", "2026-05-31")], "39", ALL),
    "any but two days": (lambda d: [_on(d, "not in", ["2026-05-31", "2026-06-01"])], "34", ALL),
    "a month, or of a tank": (
        lambda d: [{"any_of": [_on(d, "between", APRIL), OF_B]}],
        "14",
        ALL,
    ),
    "none of a month": (lambda d: [{"none_of": [_on(d, "between", MAY)]}], "9", ALL),
}


def test_days_are_read_of_a_text_by_what_it_starts_with():
    """The days of a month as the partition's own text writes them."""
    for op, litres in (("like", "40"), ("not like", "9")):
        spec = _spec(_sum("releases", _on("releases.dt", op, "2026-05-%")))
        assert _asked(KEPT, spec) == ([[litres]], [ALL])
    # A partition of each month is compared as the text it is, which says no days to cut it by.
    months = {"latest_partition": {"dt": "2026-06"}, "earliest_partition": {"dt": "2026-01"}}
    known = _changed(KEPT, "dam.releases", **months)
    rows = ROWS | {"dam.releases": [(d[:7], *r) for d, *r in ROWS["dam.releases"]]}
    for op, value, litres in ((">=", "2026-05", "45"), ("<", "2026-06-01", "49")):
        spec = _spec(_sum("releases", _on("releases.dt", op, value)))
        assert _asked(known, spec, rows) == ([[litres]], [ALL])


@pytest.mark.parametrize("of", ["the question", "a figure"])
@pytest.mark.parametrize("on", ["releases.let_out_on", "releases.dt"])
@pytest.mark.parametrize("way", WAYS)
def test_days_are_counted_however_they_are_said(way, on, of):
    said, litres, read = WAYS[way]
    if of == "a figure":
        spec = _spec(_sum("releases", *said(on)))
    else:
        spec = _spec(_sum("releases"), filters=said(on))
    found, notes = _asked(KEPT, spec)
    assert found == [[litres]]
    if on == "releases.dt" and read == LAGS:
        # The partitions of the days themselves: as a period, where one says them.
        assert notes in ([], ["period.range"])
    else:
        assert notes == [read]


def test_with_no_day_said_it_is_the_newest_partition_as_before():
    for filters in ([], [_on("releases.tank_id", "=", "a")]):
        assert _asked(KEPT, _spec(_sum("releases"), filters=filters)) == (
            [["5"]],
            ["period.latest"],
        )
    # Whether there is a date, and one of a row beside another, say no day.
    for says_none in (
        _on("releases.let_out_on", "is not null", ""),
        _on("releases.dt", "!=", ""),
        {
            "columns": {
                "column": {"table": "dam.releases", "column": "let_out_on"},
                "op": "=",
                "other": {"table": "dam.tanks", "column": "built_on"},
            }
        },
    ):
        _, notes = _asked(KEPT, _spec(_sum("releases"), filters=[says_none]))
        assert notes == ["period.latest"]
    # Nor do two dates of what happened.
    columns = [*KEPT.table("dam.releases").columns, column("noted_on", "date", "time")]
    known = _changed(KEPT, "dam.releases", columns=columns)
    rows = ROWS | {"dam.releases": [(*r, r[3]) for r in ROWS["dam.releases"]]}
    of = {"table": "dam.releases"}
    late = {"column": of | {"column": "noted_on"}, "other": of | {"column": "let_out_on"}}
    spec = _spec(_sum("releases"), filters=[{"columns": late | {"op": ">="}}])
    assert _asked(known, spec, rows) == ([["5"]], ["period.latest"])
    # The day a tank was built is no day of what was let out of it.
    built = _on("tanks.built_on", ">=", "2026-01-01")
    assert _asked(KEPT, _spec(_sum("releases", built)))[0] == [["5"]]


def test_a_partition_key_says_days_whatever_its_column_was_taken_for():
    """Taken for a code its texts are not read as days: every partition is read for them."""
    key = column("dt", "string", "code", partition_key=True)
    columns = [key, *KEPT.table("dam.releases").columns[1:]]
    known = _changed(KEPT, "dam.releases", columns=columns)
    either = _on("releases.dt", "in", ["2026-05-02", "2026-05-31"])
    assert _asked(known, _spec(_sum("releases", either))) == ([["40"]], [ALL])


def test_beside_a_period_or_a_part_of_a_date_it_is_read_as_before():
    """A period says the days, and a condition narrows its rows; a part of a date that one figure
    reads has every day read for all of them."""
    last = ("2026-06-01", "r6", "c", date(2026, 6, 1), 8)
    rows = ROWS | {"dam.releases": [*ROWS["dam.releases"], last]}
    by_tank = {"dimensions": [{"table": "dam.releases", "column": "tank_id", "label": "tank"}]}
    year = {"period": {"start": "2026-01-01", "end": "2026-12-31"}}
    found = _asked(KEPT, _spec(LET_OUT, **by_tank, **year), rows)[0]
    assert found == [["a", "30"], ["b", "10"], ["c", "0"]]
    of_may = _sum("releases", _part("releases.let_out_on", "year_month", "=", "2026-05"))
    assert _asked(KEPT, _spec(of_may, _sum("releases", label="all")))[0] == [["40", "49"]]


def test_a_key_s_day_that_is_no_day_or_a_state_s_is_refused_saying_how_to_write_it():
    """As before: a list of what is no day, and a day of a daily snapshot beside one of events."""
    unknown = _on("releases.dt", "in", ["2026-05-31", "not known"])
    assert _refused(KEPT, _spec(_sum("releases", unknown))) == "period.key_condition"
    level = _sum("gauges", _on("gauges.dt", "=", "2026-05-30"))
    of_two = _sum("releases", _on("releases.dt", "in", ["2026-05-02", "2026-05-31"]))
    assert _refused(KEPT, _spec(level, of_two)) == "period.key_condition"


ASKED = [
    ("2026년 5월에 흘려보낸 물은 모두 몇 리터야?", "2026년 5월", "ko"),
    ("How many litres were let out in May 2026?", "May 2026", "en"),
    ("2026年5月に流した水は全部で何リットル?", "2026年5月", "ja"),
]


@pytest.mark.parametrize(("question", "period", "language"), ASKED, ids=["ko", "en", "ja"])
@pytest.mark.parametrize("at", ["the question", "a figure"])
def test_a_month_written_as_conditions_is_answered_with_what_was_read(
    question, period, language, at
):
    """Answered 0 litres before, with a note that it was of the newest day."""
    if at == "a figure":
        asked = {"measures": [LET_OUT]}
    else:
        asked = {"measures": [_sum("releases")], "filters": [IN_MAY]}
    written = {"answerable": True, "stated": [{"kind": "period", "quote": period}]} | asked
    model = FakeModel(written)
    run = on_duck(KEPT, ROWS)
    found = answer(question, KEPT, client=model, model_id="m", run_sql=run, today=TODAY)
    assert found.status == "answered", found.message
    assert found.rows == [["40"]] and len(model.calls) == 1
    codes = [n.code for n in found.notes]
    assert "period.lag_unmeasured" in codes and "period.latest" not in codes


# ======================================================================================
# The partitions read
# ======================================================================================


def _where(known: KnowledgeSnapshot, *said: dict) -> str:
    made = _made(known, _spec(_sum("releases", *said)))
    assert made.ready is not None, made.said
    return made.ready.sql


def test_the_partitions_are_those_a_measured_distance_widens_the_days_to():
    """What was let out on 31 May and came a day late is in the partition of 1 June."""
    known, late = _lagged(KEPT, -1, 0), ("2026-06-01", "r5", "b", date(2026, 5, 31), 7)
    rows = ROWS | {"dam.releases": [*ROWS["dam.releases"], late]}
    since, until = (_on("releases.let_out_on", op, "2026-05-31") for op in (">=", "<="))
    for said, litres, window, told in (
        (IN_MAY, "47", "BETWEEN '2026-05-01' AND '2026-06-01'", "2026-05-01~2026-06-01"),
        (since, "22", ">= '2026-05-31'", "2026-05-31~2026-06-01"),
        (until, "51", "<= '2026-06-01'", "2026-01-01~2026-06-01"),
    ):
        found, notes = _asked(known, _spec(_sum("releases", said)), rows)
        assert found == [[litres]] and "scan.lag" in notes and LAGS not in notes
        assert f'"dt" {window}' in _where(known, said)
        # Of the newest day more can still come, and the partitions told are those there are.
        assert ("period.late_rows" in notes) == (said is since)
        made = _made(known, _spec(_sum("releases", said)))
        assert made.ready is not None
        [lag] = [n.text for n in made.ready.basis if n.code == "scan.lag"]
        assert told in lag
    # Days of no first and no last, or beside something else a row may hold, cut none.
    for said in (
        [_on("releases.let_out_on", "!=", "2026-05-31")],
        [{"any_of": [IN_MAY, OF_B]}],
        [{"none_of": [IN_MAY]}],
    ):
        assert '"dt"' not in _where(known, *said)


def test_days_with_an_open_end_are_cut_at_the_other_alone():
    """The end that nothing says is no partition of the table's, neither its first nor its last."""
    since = _where(KEPT, _on("releases.dt", ">=", MAY[0]))
    assert since.count("'2026-05-01'") == since.count("\"dt\" >= '2026-05-01'") > 0
    until = _where(KEPT, _on("releases.dt", "<=", MAY[1]))
    assert until.count("'2026-05-31'") == until.count("\"dt\" <= '2026-05-31'") > 0
    for sql in (since, until):
        assert "2026-06-01" not in sql and "2026-01-01" not in sql
    known = _lagged(KEPT, 0, 0)
    for op, read in ((">=", "2026-05-31~ for"), ("<=", "in ~2026-05-31 for")):
        spec = _spec(_sum("releases", _on("releases.let_out_on", op, "2026-05-31")))
        assert read in compile_plan(known, spec, today_is=TODAY).explain


def test_each_date_said_cuts_the_partitions_by_its_own_days():
    known = _lagged(KEPT, 0, 0)
    both = [IN_MAY, _on("releases.dt", ">=", "2026-05-20")]
    assert "\"dt\" BETWEEN '2026-05-20' AND '2026-05-31'" in _where(known, *both)
    assert _asked(known, _spec(_sum("releases", *both)))[0] == [["10"]]
    # Never measured, one says nothing of the partitions, and the other cuts them.
    assert _asked(KEPT, _spec(_sum("releases", *both)))[0] == [["10"]]
    first = [IN_MAY, _on("releases.dt", "<=", "2026-05-20")]
    assert "\"dt\" BETWEEN '2026-05-01' AND '2026-05-20'" in _where(known, *first)
    # Either of two months, each from its first day to its last.
    month = [_on("releases.let_out_on", op, day) for op, day in ((">=", MAY[0]), ("<=", MAY[1]))]
    april = _on("releases.let_out_on", "between", APRIL)
    either = {"any_of": [{"all_of": month}, april]}
    assert "\"dt\" BETWEEN '2026-04-01' AND '2026-05-31'" in _where(known, either)


def test_what_is_no_day_of_the_rows_own_cuts_no_partition():
    """A text that is no day, and the day of what a row is a part of: its partitions are others."""
    dates = [column("let_out_on", "string", "time", values=["2026-05-31"])]
    columns = [c for c in KEPT.table("dam.releases").columns if c.name != "let_out_on"]
    known = _lagged(_changed(KEPT, "dam.releases", columns=[*columns, *dates]), 0, 0)
    for days, cut in ((["2026-05-31"], True), (["2026-05-31", "not known"], False)):
        assert ('"dt"' in _where(known, _on("releases.let_out_on", "in", days))) == cut
    # What gate x let through of May's releases, read there in May and again in June.
    gates = DAM.table("dam.gates")
    known = _changed(
        DAM,
        "dam.gates",
        columns=[
            *BY_PARTITION["columns"][:1],
            *gates.columns,
            column("let_out_on", "date", "time"),
        ],
        temporal_partition_keys=["dt"],
        latest_partition={"dt": "2026-06-01"},
        partition_lag=_lagged(KEPT, 0, 0).table("dam.releases").partition_lag,
    )
    read = [("2026-05-31", date(2026, 5, 31)), ("2026-06-01", date(2026, 6, 1))]
    rows = ROWS_UNPARTED | {"dam.gates": [(d, "r1", "x", 20, on) for d, on in read]}
    assert _asked(known, _spec(_sum("gates", IN_MAY)), rows) == ([["40"]], [ALL])
    own = _on("gates.let_out_on", "between", MAY)
    assert _asked(known, _spec(_sum("gates", own)), rows) == ([["20"]], ["scan.lag"])


def test_where_no_day_is_of_all_that_is_asked_nothing_was_and_it_is_no_error():
    known = _lagged(KEPT, 0, 0)
    never = [IN_MAY, _on("releases.dt", "=", "2026-06-01")]
    apart = [
        _on("releases.dt", ">=", "2026-06-01"),
        _on("releases.dt", "in", ["2026-05-30", "2026-05-31"]),
    ]
    for said in (never, apart):
        assert _asked(known, _spec(_count("releases", *said)))[0] == [["0"]]
        assert _asked(known, _spec(_count("releases"), filters=said))[0] == [["0"]]
    # No partition holds one: all are read, and none beside what another figure's days are in.
    in_may = [IN_MAY, _on("releases.dt", ">=", "2026-06-01")]
    for said in (apart, in_may):
        assert _asked(known, _spec(_count("releases", *said))) == ([["0"]], [ALL])
        both = compile_plan(known, _spec(LET_OUT, _count("releases", *said)), today_is=TODAY)
        assert "\"dt\" BETWEEN '2026-05-01' AND '2026-05-31'" in both.sql


def test_a_time_of_day_is_read_on_the_partition_of_its_day():
    """What was let out before noon, or after it, is of the day itself."""
    at = column("let_out_at", "timestamp", "time")
    columns = [at if c.name == "let_out_on" else c for c in KEPT.table("dam.releases").columns]
    known = _lagged(_changed(KEPT, "dam.releases", columns=columns), 0, 0, "let_out_at")
    rows = ROWS | {
        "dam.releases": [
            (d, r, t, datetime(on.year, on.month, on.day, 8), n)
            for d, r, t, on, n in ROWS["dam.releases"]
        ]
    }
    for said, litres, window in (
        ([_on("releases.let_out_at", "<", "2026-05-31 12:00:00")], "44", "<= '2026-05-31'"),
        ([_on("releases.let_out_at", "<", "2026-05-31 00:00:00")], "34", "<= '2026-05-30'"),
        ([_on("releases.let_out_at", ">", "2026-05-31 07:00:00")], "15", ">= '2026-05-31'"),
        ([_on("releases.let_out_at", ">", "2026-05-31 12:00:00")], "5", ">= '2026-05-31'"),
        ([_on("releases.let_out_at", ">", "2026-05-31")], "5", ">= '2026-06-01'"),
        ([_on("releases.let_out_at", "<=", "2026-05-31")], "44", "<= '2026-05-31'"),
    ):
        assert _asked(known, _spec(_sum("releases", *said)), rows)[0] == [[litres]], said
        assert f'"dt" {window}' in _where(known, *said), said


def test_a_time_of_another_clock_is_read_on_the_partition_it_is_of_at_utc():
    """A June that starts nine hours before UTC's has 31 May's evening in it."""
    at = column("let_out_at", "string", "time", values=["2026-05-31T20:00:00Z"])
    columns = [at if c.name == "let_out_on" else c for c in KEPT.table("dam.releases").columns]
    known = _lagged(_changed(KEPT, "dam.releases", columns=columns), 0, 0, "let_out_at")
    rows = ROWS | {
        "dam.releases": [(d, r, t, f"{on}T20:00:00Z", n) for d, r, t, on, n in ROWS["dam.releases"]]
    }
    june = _on("releases.let_out_at", ">=", "2026-06-01T00:00:00+09:00")
    assert _asked(known, _spec(_sum("releases", june)), rows)[0] == [["15"]]
    assert "\"dt\" >= '2026-05-31'" in _where(known, june)


def test_what_a_wider_read_costs_is_what_it_is_checked_for():
    """The bytes the scan limit is held to are those of the partitions the days are in."""
    size = {c.name: 10 for c in KEPT.table("dam.releases").columns}
    known = _changed(_lagged(KEPT, 0, 0), "dam.releases", column_bytes=size, scan_floor=1.0)

    def days(*said: dict) -> int:
        [read] = estimate(known, _where(known, *said)).reads
        return read.partitions

    assert days() == 1
    assert days(IN_MAY) == 31
    assert days(_on("releases.let_out_on", ">=", MAY[0])) == 32  # to the newest, 1 June
    assert days(_on("releases.let_out_on", "<", "2026-02-01")) == 31  # from the first, 1 January
    assert days(_on("releases.let_out_on", "!=", MAY[0])) == 152  # every one


# ======================================================================================
# Figures of days beside figures of others
# ======================================================================================


# The data is of 1 January to 1 June 2026.
JULY = ["2026-07-01", "2026-07-31"]
PAST = {
    "after its newest": lambda d: _on(d, "between", JULY),
    "one day after": lambda d: _on(d, "=", "2026-06-02"),
    "from a day on": lambda d: _on(d, ">=", "2026-06-02"),
    "after its newest day": lambda d: _on(d, ">", "2026-06-01"),
    "before its first": lambda d: _on(d, "between", ["2025-01-01", "2025-12-31"]),
    "up to a day": lambda d: _on(d, "<", "2026-01-01"),
    "days on both sides": lambda d: _on(d, "in", ["2025-12-31", "2026-06-02"]),
    "either": lambda d: {"any_of": [_on(d, "=", "2025-12-31"), _on(d, "=", "2026-06-02")]},
    "a month": lambda d: _part(d, "year_month", "=", "2026-07"),
    "one of two months": lambda d: _part(d, "year_month", "in", ["2025-12", "2026-07"]),
    "months": lambda d: _part(d, "year_month", "between", ["2026-07", "2026-09"]),
}
LIFTED = ("after its newest", "before its first")
KNOWN_AS = {
    "of the partition": (KEPT, "releases.dt"),
    "measured": (_lagged(KEPT, 0, 0), "releases.let_out_on"),
    "never measured": (KEPT, "releases.let_out_on"),
}


def _uncovered(known: KnowledgeSnapshot, spec: QuerySpec, rows: Any = ROWS) -> str | None:
    """What the definitions say of a question they do not answer."""
    found = differ(known, spec, {t.id: rows.get(t.id, []) for t in known.tables})
    return found.undefined or found.kind


@pytest.mark.parametrize("which", KNOWN_AS)
@pytest.mark.parametrize("way", PAST)
def test_days_the_data_has_none_of_are_not_said_to_have_nothing(way, which):
    """July's litres where the data ends on 1 June: 0 was the answer, and nothing said that July is
    not there. As conditions say them, such days are another path's, which reads what the data
    covers; a period of them says so itself."""
    known, on = KNOWN_AS[which]
    july = PAST[way](on)
    asked = [
        _spec(_sum("releases"), filters=[july]),
        _spec(_sum("releases", july)),
        # Beside a month that is there, and what is made of the two.
        _spec(LET_OUT, _sum("releases", july, label="other"), RATE),
        _spec(_sum("releases"), filters=[july, OF_B]),
        # By a date, and by what is none.
        _spec(_sum("releases"), filters=[july], **BY_MONTH),
        _spec(_sum("releases"), filters=[july], **BY_TANK),
        # The tanks something was let out of then, or nothing was.
        *(
            _spec(_count("tanks"), rows_in=[{"table": "dam.releases", "filters": [july]} | more])
            for more in ({}, {"present": False}, {"within": "ever"})
            if "any_of" not in july
        ),
    ]
    # (One day of the partition's own, or those from one to one, are read as a period of them.)
    told = 0
    for spec in asked:
        if (made := _made(known, spec)).ready is not None:
            assert which == "of the partition" and way in ("one day after", *LIFTED)
            codes = {n.code for n in made.ready.notes}
            assert codes & {"period.no_data", "period.no_data_before"}, codes
            told += 1
            continue
        assert made.refusal is not None and made.refusal.code == "plan.unplanned"
        assert _uncovered(known, spec) in ("days.said_past", "date.part_newest")
    # And a list of them.
    listed = _spec(records_from={"table": "dam.releases"}, dimensions=[TANK], filters=[july])
    assert told or _refused(known, listed) == "plan.unplanned"


def test_what_is_not_all_past_the_data_is_answered():
    """Days of which it holds some, or that something else stands beside; none that anyone asked."""
    known = _lagged(KEPT, 0, 0)
    july, may = _on("releases.dt", "between", JULY), _on("releases.dt", "between", MAY)
    for filters, litres in (
        ([{"any_of": [july, may]}], "40"),
        ([{"any_of": [july, OF_B]}], "10"),
        ([{"none_of": [july]}], "49"),
        ([_on("releases.dt", "!=", "2026-07-01")], "49"),
        ([july, may], "0"),  # no day is of both
    ):
        for m in (KEPT, known):
            spec = _spec(_sum("releases"), filters=filters)
            assert _asked(m, spec)[0] == [[litres]], filters
            assert _uncovered(m, spec) == "match", filters
    # A date said ahead of the partition it is written in, as far as it was measured to be.
    ahead = _lagged(KEPT, 0, 30)
    soon = _spec(_sum("releases", _on("releases.let_out_on", "=", "2026-06-20")))
    assert _asked(ahead, soon)[0] == [["0"]] and _uncovered(ahead, soon) == "match"
    late = _spec(_sum("releases", _on("releases.let_out_on", "=", "2026-07-02")))
    assert _refused(ahead, late) == "plan.unplanned"


@pytest.mark.parametrize("which", KNOWN_AS)
def test_where_the_data_ends_in_the_days_said_is_said(which):
    """May to July, of which it holds May and 1 June: what was counted is said, as of a period."""
    known, on = KNOWN_AS[which]
    long = _on(on, "between", [MAY[0], JULY[1]])
    until = {"start": MAY[0], "newest": "2026-06-01"}
    apart = [_sum("releases", _on(on, "between", MAY)), _sum("releases", long, label="long")]
    for spec, rows in (
        (_spec(_sum("releases"), filters=[long]), [["45"]]),
        (_spec(_sum("releases", long)), [["45"]]),
        (_spec(*apart), [["40", "45"]]),
        (_spec(_sum("releases", _part(on, "date", "<=", JULY[1]), long)), None),
    ):
        made = _made(known, spec)
        assert made.ready is not None, made.said
        if rows is not None:
            assert on_duck(known, ROWS)("", made.ready.sql).rows == rows
            assert [n.params for n in made.ready.notes if n.code == "period.covered_until"] == [
                until
            ]
    # Up to a day it does not reach, from the first it has; from a day on, there is no last.
    upto = _made(known, _spec(_sum("releases"), filters=[_on(on, "<=", JULY[1])]))
    assert upto.ready is not None
    codes = {n.code: n.params for n in upto.ready.notes}
    assert codes["period.covered_until"] == {"start": "2026-01-01", "newest": "2026-06-01"}
    for whole in (_on(on, ">=", MAY[0]), _on(on, "between", MAY), _on(on, "<=", "2026-06-01")):
        made = _made(known, _spec(_sum("releases"), filters=[whole]))
        assert made.ready is not None
        assert "period.covered_until" not in {n.code for n in made.ready.notes}


def test_a_figure_of_no_day_is_not_counted_beside_one_of_some():
    """One is of the newest day and one of May: another path's, whichever is written first."""
    every = _sum("releases", label="all")
    for figures in ([LET_OUT, every], [every, LET_OUT]):
        assert _refused(KEPT, _spec(*figures)) == "plan.unplanned"
    of_a = _sum("releases", _on("releases.tank_id", "=", "a"), label="a")
    assert _refused(KEPT, _spec(LET_OUT, of_a)) == "plan.unplanned"
    # The question's days are of every figure of it.
    assert _asked(KEPT, _spec(every, of_a, filters=[IN_MAY]))[0] == [["40", "30"]]


def test_each_figure_is_of_its_own_days():
    april = _sum("releases", _on("releases.let_out_on", "between", APRIL), label="april")
    assert _asked(KEPT, _spec(LET_OUT, april))[0] == [["40", "4"]]
    rate = {"label": "rate", "derive": {"op": "ratio", "of": 0, "other": 1}}
    assert _asked(KEPT, _spec(LET_OUT, april, rate))[0] == [["40", "4", "10.0"]]
    # Read once, on the partitions of both.
    known = _lagged(KEPT, 0, 0)
    made = _made(known, _spec(LET_OUT, april))
    assert made.ready is not None
    assert "\"dt\" BETWEEN '2026-04-01' AND '2026-05-31'" in made.ready.sql


def test_figures_of_other_tables_are_read_each_by_what_is_said_of_them():
    tanks = _count("tanks", label="tanks")
    gauges = _sum("gauges")
    assert _asked(KEPT, _spec(LET_OUT, tanks, gauges))[0] == [["40", "2", "55"]]


def test_the_groups_are_of_the_rows_of_the_days_said():
    """A tank of which none was let out on them is no group, as over a period."""
    last = ("2026-06-01", "r6", "c", date(2026, 6, 1), 8)
    rows = ROWS | {"dam.releases": [*ROWS["dam.releases"], last]}
    by_tank = {"dimensions": [{"table": "dam.releases", "column": "tank_id", "label": "tank"}]}
    april = _sum("releases", _on("releases.let_out_on", "between", APRIL), label="april")
    found = sorted(_asked(KEPT, _spec(LET_OUT, april, **by_tank), rows)[0])
    assert [r[:2] for r in found] == [["a", "30"], ["b", "10"]]
    # Of April, or of tank b: no days alone, so every tank is.
    either = {"any_of": [_on("releases.let_out_on", "between", APRIL), OF_B]}
    found = dict(_asked(KEPT, _spec(_sum("releases", either), **by_tank), rows)[0])
    assert found == {"a": "4", "b": "10", "c": "0"}
    # A figure of May and of tank b: every tank of May is a group.
    of_b = _sum("releases", IN_MAY, OF_B)
    found = dict(_asked(KEPT, _spec(of_b, **by_tank), rows)[0])
    assert found.keys() == {"a", "b"} and found["b"] == "10"
    # Said by the question they are all its rows' days.
    found = _asked(KEPT, _spec(_sum("releases"), filters=[IN_MAY], **by_tank), rows)[0]
    assert sorted(found) == [["a", "30"], ["b", "10"]]
    # By the year each tank was built, which lays out no days of what was let out.
    built = {"table": "dam.tanks", "column": "built_on", "time_grain": "year", "label": "built"}
    found = _asked(KEPT, _spec(LET_OUT, dimensions=[built]), rows)[0]
    assert found == [["2020-01-01", "10"], ["2026-01-01", "30"]]
    # By the months it was let out in every one is read, and each is a group.
    month = {"table": "dam.releases", "column": "let_out_on", "time_grain": "month", "label": "m"}
    found, notes = _asked(KEPT, _spec(LET_OUT, dimensions=[month]), rows)
    assert found == [["2026-04-01", "0"], ["2026-05-01", "40"], ["2026-06-01", "0"]]
    assert notes == [ALL]


def test_days_may_be_said_by_what_a_number_or_a_label_is_chosen_by():
    in_may = {"branches": [{"when": IN_MAY, "then": _litres()}], "otherwise": {"number": 0}}
    chosen = _sum("releases", name=None, expression={"case": in_may})
    assert _asked(KEPT, _spec(chosen))[0] == [["40"]]
    labels = {"branches": [{"when": IN_MAY, "label": "May"}], "otherwise": "not"}
    by = {"table": "dam.releases", "label": "when", "labels": labels}
    spec = _spec(_sum("releases"), dimensions=[by])
    assert sorted(_asked(KEPT, spec)[0]) == [["May", "40"], ["not", "9"]]


def _litres() -> dict:
    return {"column": {"table": "dam.releases", "column": "litres"}}


# ======================================================================================
# Rows elsewhere, and what a row is a part of
# ======================================================================================

CHECKS = table(
    "dam.checks",
    [
        column("dt", "string", "time", partition_key=True),
        column("tank_id", "string", "identifier"),
        column("checked_on", "date", "time"),
    ],
    temporal_partition_keys=["dt"],
    latest_partition={"dt": "2026-06-01"},
    earliest_partition={"dt": "2026-01-01"},
)
CHECKED = KEPT.model_copy(
    update={
        "tables": [*KEPT.tables, CHECKS],
        "joins": [*KEPT.joins, join("dam.checks", "dam.tanks", ("tank_id", "tank_id"))],
    }
)
CHECKED_ROWS = ROWS | {
    "dam.checks": [
        (d, t, date.fromisoformat(d)) for d, t in (("2026-05-30", "b"), ("2026-06-01", "a"))
    ]
}


def test_rows_elsewhere_are_of_the_days_their_own_conditions_say():
    """The tanks something was let out of in May: of the newest day's releases, none was."""
    let_out = {"table": "dam.releases", "filters": [IN_MAY]}
    assert _asked(KEPT, _spec(_count("tanks"), rows_in=[let_out]))[0] == [["2"]]
    assert _asked(KEPT, _spec(_count("tanks"), rows_in=[let_out | {"present": False}]))[0] == [
        ["0"]
    ]
    # With no day said, those of the newest.
    newest = {"table": "dam.releases"}
    assert _asked(KEPT, _spec(_count("tanks"), rows_in=[newest]))[0] == [["1"]]
    # What they come to for each tank, over the days it says.
    figures = [{"aggregation": "sum", "column": "litres", "filters": [IN_MAY]}]
    having = {"aggregation": "made", "figures": figures, "op": ">=", "value": 20}
    spec = _spec(_count("tanks"), rows_in=[newest | {"having": having}])
    assert _asked(KEPT, spec)[0] == [["1"]]
    # Once at most in May: a tank let out of in June alone has no row there.
    figures = [{"aggregation": "count", "filters": [IN_MAY]}]
    having = {"aggregation": "made", "figures": figures, "op": "<=", "value": 1}
    spec = _spec(_count("tanks"), rows_in=[newest | {"having": having}])
    rows = {
        "dam.tanks": [*ROWS["dam.tanks"], ("c", date(2020, 1, 1))],
        "dam.releases": [*ROWS["dam.releases"], ("2026-06-01", "r6", "c", date(2026, 6, 1), 8)],
    }
    assert _asked(KEPT, spec, ROWS | rows)[0] == [["2"]]


def test_a_day_or_what_its_thing_has_elsewhere_is_no_day_alone():
    """Let out in April, or of a tank that was checked: every tank is a group, one that has no such
    rows too. The interpreter's reading of the definition has it so as well."""
    last = ("2026-06-01", "r6", "c", date(2026, 6, 1), 8)
    checks = [row for row in CHECKED_ROWS["dam.checks"] if row[1] == "b"]
    rows = CHECKED_ROWS | {
        "dam.releases": [*ROWS["dam.releases"], last],
        "dam.checks": checks,
    }
    checked = {"thing_rows": {"table": "dam.checks", "within": "ever"}}
    either = {"any_of": [_on("releases.let_out_on", "between", APRIL), checked]}
    by_tank = {"dimensions": [{"table": "dam.releases", "column": "tank_id", "label": "tank"}]}
    spec = _spec(_sum("releases", either), **by_tank)
    assert dict(_asked(CHECKED, spec, rows)[0]) == {"a": "4", "b": "10", "c": "0"}
    every = {t.id: rows.get(t.id, []) for t in CHECKED.tables}
    found = differ(CHECKED, spec, every)
    assert (found.kind, found.detail) == ("match", "")


@pytest.mark.parametrize(
    "days",
    [
        {"filters": [_on("releases.let_out_on", "between", APRIL)]},
        {"period": {"start": APRIL[0], "end": APRIL[1]}},
    ],
    ids=["their own conditions", "a period of their own"],
)
def test_what_a_thing_has_elsewhere_is_read_by_the_distance_measured(days):
    """One of several conditions on a tank: that something was let out of it in April, of a table
    whose days were measured from its partitions. (Only of tank a; tank b is of 2020.)"""
    known = _lagged(KEPT, 0, 0)
    let_out = {"thing_rows": {"table": "dam.releases"} | days}
    old = _on("tanks.built_on", "<", "2021-01-01")
    for either, tanks in (({"any_of": [old, let_out]}, "2"), ({"none_of": [let_out]}, "1")):
        made = _made(known, _spec(_count("tanks"), filters=[either]))
        assert made.ready is not None, made.said
        assert "\"dt\" BETWEEN '2026-04-01' AND '2026-04-30'" in made.ready.sql
        assert on_duck(known, ROWS)("", made.ready.sql).rows == [[tanks]]


def test_rows_of_the_newest_day_alone_do_not_stand_beside_rows_of_days_said():
    """Of what was let out in May, that of the tanks checked: on 1 June alone, or in May."""
    checked = {"table": "dam.checks"}
    in_may = checked | {"filters": [_on("checks.checked_on", "between", MAY)]}
    assert _refused(CHECKED, _spec(LET_OUT, rows_in=[checked])) == "plan.unplanned"
    assert _asked(CHECKED, _spec(LET_OUT, rows_in=[in_may]), CHECKED_ROWS)[0] == [["10"]]
    ever = checked | {"within": "ever"}
    assert _asked(CHECKED, _spec(LET_OUT, rows_in=[ever]), CHECKED_ROWS)[0] == [["40"]]
    # Things kept whole in each partition are as they are now.
    whole = _changed(CHECKED, "dam.checks", role="dimension")
    assert _asked(whole, _spec(LET_OUT, rows_in=[checked]), CHECKED_ROWS)[0] == [["30"]]


# The tanks something was let out of twice or more, in the days of the question: tank a over all of
# them (April, May and June), and none within May.
TWICE = {
    "table": "dam.releases",
    "having": {"aggregation": "count", "op": ">=", "value": 2},
}
OF_TWICE = {"rows_in": [TWICE]}
IN_ITS_THINGS = {"thing_rows": TWICE}


def _by_month_label() -> dict:
    branch = {"label": "May", "when": {"all_of": [IN_MAY]}}
    return {"table": "dam.releases", "label": "month", "labels": {"branches": [branch]}}


OF_THE_QUESTION = _spec(_sum("releases"), filters=[IN_MAY], **OF_TWICE)
OF_ITS_THING = _spec(_sum("releases"), filters=[{"all_of": [IN_MAY, IN_ITS_THINGS]}])


@pytest.mark.parametrize(
    "spec",
    [
        _spec(LET_OUT, **OF_TWICE),
        _spec(_sum("releases", IN_MAY, rows_in=[TWICE])),
        _spec(_sum("releases", {"any_of": [IN_MAY, OF_B]}), **OF_TWICE),
        _spec(_sum("releases"), dimensions=[_by_month_label()], **OF_TWICE),
        _spec(LET_OUT, _sum("releases", label="all"), **OF_TWICE),
        _spec(
            _count("releases", _part("releases.let_out_on", "year_month", "=", "2026-05")),
            **OF_TWICE,
        ),
    ],
    ids=["figure", "its own", "either", "label", "one of two", "part"],
)
@pytest.mark.parametrize("known", [DAM, KEPT], ids=["one table", "a partition each day"])
def test_rows_elsewhere_are_not_read_of_every_day_for_a_question_of_some(spec, known):
    """What was let out in May of the tanks let out of twice in it, May written as a condition:
    their releases were counted over every day, and tank a's 30 litres were the answer. The rows
    elsewhere are of the question's days, which only a period lays on them: another path's."""
    _left_to_another(known, spec)


@pytest.mark.parametrize("spec", [OF_THE_QUESTION, OF_ITS_THING], ids=["question", "of its thing"])
def test_the_days_all_the_rows_are_of_are_those_of_the_rows_elsewhere(spec):
    """No tank was let out of twice in May. Of a table kept by the day its rows arrived, no metric
    says that the day they were let out is the one its data is of."""
    found = differ(DAM, spec, {t.id: ROWS_UNPARTED.get(t.id, []) for t in DAM.tables})
    assert (found.kind, found.actual) == ("match", [(0,)])
    _left_to_another(KEPT, spec)


def _left_to_another(known: KnowledgeSnapshot, spec: QuerySpec) -> None:
    assert _refused(known, spec) == "plan.unplanned"
    rows = ROWS if known is KEPT else ROWS_UNPARTED
    found = differ(known, spec, {t.id: rows.get(t.id, []) for t in known.tables})
    assert found.kind == "uncovered"
    # (Beside a figure of no day, a table of partitions leaves that first.)
    assert found.undefined in ("days.said_elsewhere", "days.said_some")


def test_rows_elsewhere_of_their_own_days_or_of_any_stand_beside_a_question_s():
    """Whose days are told, and what has none: each is answered, as its definition says."""

    def answered(spec: QuerySpec) -> Any:
        found = differ(DAM, spec, {t.id: ROWS_UNPARTED.get(t.id, []) for t in DAM.tables})
        assert (found.kind, found.detail) == ("match", "")
        made = compile_plan(DAM, spec, today_is=TODAY)
        return on_duck(DAM, ROWS_UNPARTED)("", made.sql).rows

    # Ever; within May, by the period of the question or of the rows; and what May itself has.
    assert answered(_spec(LET_OUT, rows_in=[TWICE | {"within": "ever"}])) == [["30"]]
    assert answered(_spec(_sum("releases"), **OF_TWICE, **IN_THE_MONTH)) == [["0"]]
    assert answered(_spec(LET_OUT, rows_in=[TWICE | IN_THE_MONTH])) == [["0"]]
    once = TWICE | {"having": {"aggregation": "count", "op": ">=", "value": 1}}
    assert answered(_spec(LET_OUT, rows_in=[once | {"filters": [IN_MAY]}])) == [["40"]]
    in_it = [{"aggregation": "count", "filters": [IN_MAY]}]
    made = {"aggregation": "made", "figures": in_it, "op": ">=", "value": 1}
    assert answered(_spec(LET_OUT, rows_in=[TWICE | {"having": made}])) == [["40"]]
    # No day is asked of the releases, or of what is no release: a tank, built on some day.
    assert answered(_spec(_sum("releases"), **OF_TWICE)) == [["39"]]
    built = [_on("tanks.built_on", ">=", "2026-01-01")]
    new = {"table": "dam.tanks", "subject": "dam.tanks", "filters": built}
    assert _asked(DAM, _spec(LET_OUT, rows_in=[new]), ROWS_UNPARTED)[0] == [["30"]]
    whole = _spec(_count("tanks", _on("tanks.built_on", "between", MAY)), **OF_TWICE)
    assert answered(whole) == [["1"]]


def test_places_near_by_are_those_of_the_newest_day_beside_rows_of_days_said():
    """What was let out in May near a post: where the posts are is read as it is now."""
    place = [column("lat", "double", "other"), column("lng", "double", "other")]
    geo = GeoColumns(lat="lat", lng="lng")
    posts = table(
        "dam.posts",
        [column("dt", "string", "time", partition_key=True), *place],
        role="snapshot",
        geo=geo,
        temporal_partition_keys=["dt"],
        latest_partition={"dt": "2026-06-01"},
    )
    releases = KEPT.table("dam.releases")
    known = _changed(KEPT, "dam.releases", columns=[*releases.columns, *place], geo=geo)
    known = known.model_copy(update={"tables": [*known.tables, posts]})
    rows = ROWS | {
        "dam.releases": [(*r, 37.5 if r[2] == "a" else 10.0, 127.0) for r in ROWS["dam.releases"]],
        "dam.posts": [("2026-05-31", 10.0, 127.0), ("2026-06-01", 37.5, 127.0)],
    }
    near = {"table": "dam.releases", "target": "dam.posts", "within_m": 500}
    assert _asked(known, _spec(LET_OUT, near=[near]), rows)[0] == [["30"]]


def test_the_steps_of_a_funnel_are_of_the_days_they_say():
    """Of the tanks let out of in May, those checked after it."""
    out = {"label": "let out", "filters": [IN_MAY]}
    then = {"label": "checked", "table": "dam.checks", "time": "checked_on"}
    since = then | {"filters": [_on("checks.checked_on", ">=", MAY[0])]}

    def funnel(*steps: dict) -> QuerySpec:
        on = {"table": "dam.releases", "subject": "tank_id", "time": "let_out_on"}
        return _spec(funnel=on | {"steps": list(steps)})

    rows = _asked(CHECKED, funnel(out, since), CHECKED_ROWS)[0]
    assert [r[1:3] for r in rows] == [["let out", "2"], ["checked", "1"]]
    assert _refused(CHECKED, funnel(out, then)) == "plan.unplanned"
    assert _refused(CHECKED, funnel(out | {"filters": []}, since)) == "plan.unplanned"
    again = {"label": "again", "filters": []}
    assert _refused(CHECKED, funnel(out, again)) == "plan.unplanned"
    # A step of things kept whole in each partition is read as it is now.
    whole = _changed(CHECKED, "dam.checks", role="dimension")
    rows = _asked(whole, funnel(out, then), CHECKED_ROWS)[0]
    assert [r[1:3] for r in rows] == [["let out", "2"], ["checked", "1"]]


def test_the_day_of_what_a_row_is_a_part_of_is_not_read_on_its_newest_partition_alone():
    """What each gate let out in May: the release a gate's row is of is met on the newest day."""
    for said in (IN_MAY, _on("releases.dt", "in", ["2026-05-02", "2026-05-31"])):
        assert _refused(KEPT, _spec(_sum("gates", said))) == "plan.unplanned"
        assert _refused(KEPT, _spec(_sum("gates"), filters=[said])) == "plan.unplanned"


def test_what_a_row_is_a_part_of_is_not_met_on_its_newest_partition_alone():
    """What the gates let out of tank b: the release a gate's row is of was on 31 May, and in the
    newest partition, of 1 June, it is of no release at all. Nothing said so. (No day is said.)"""
    for asked in (
        _spec(_sum("gates"), filters=[OF_B]),
        _spec(_sum("gates", OF_B)),
        _spec(_sum("gates"), **BY_TANK),
    ):
        assert _refused(KEPT, asked) == "plan.unplanned"
    # Kept in no partitions, they are all met; and a gate's rows alone need no release.
    assert _asked(DAM, _spec(_sum("gates"), filters=[OF_B]), ROWS_UNPARTED)[0] == [["10"]]
    assert _asked(KEPT, _spec(_sum("gates")))[0] == [["45"]]
    # Things kept whole in each partition are met as they are now, and what is joined to its own day
    # on that day.
    whole = _changed(KEPT, "dam.releases", role="dimension")
    assert _asked(whole, _spec(_sum("gates"), **BY_TANK))[0] == [[None, "40"], ["a", "5"]]
    gates = KEPT.table("dam.gates")
    dated = _changed(
        KEPT,
        "dam.gates",
        **BY_PARTITION
        | {"columns": [column("dt", "string", "time", partition_key=True), *gates.columns]},
    )
    by_day = [
        j.model_copy(update={"aligned_on": ("dt", "dt")}) if j.child_table == "dam.gates" else j
        for j in dated.joins
    ]
    day_of = {r[1]: r[0] for r in ROWS["dam.releases"]}
    rows = ROWS | {"dam.gates": [(day_of[r[0]], *r) for r in ROWS_UNPARTED["dam.gates"]]}
    by_tank = _spec(_sum("gates", _on("gates.dt", ">=", MAY[0])), **BY_TANK)
    aligned = dated.model_copy(update={"joins": by_day})
    assert sorted(_asked(aligned, by_tank, rows)[0]) == [["a", "35"], ["b", "10"]]


@pytest.mark.parametrize("within", ["question", "ever"])
def test_which_of_two_dates_is_not_asked_where_neither_is_asked_of(within):
    """The tanks something was let out of: by no day, that a release says two (when it was asked
    for, when it was let out) leaves nothing to ask."""
    releases = KEPT.table("dam.releases")
    asked_on = column("asked_on", "date", "time")
    known = _changed(KEPT, "dam.releases", columns=[*releases.columns, asked_on])
    rows = ROWS | {"dam.releases": [(*r, date(2026, 1, 1)) for r in ROWS["dam.releases"]]}
    let_out = {"table": "dam.releases", "within": within}
    tanks = {"question": "1", "ever": "2"}[within]  # of the newest day, of any
    for asked in (
        _spec(_count("tanks"), rows_in=[let_out]),
        _spec(_count("tanks"), filters=[{"thing_rows": let_out}]),
    ):
        assert _asked(known, asked, rows)[0] == [[tanks]]


def test_rows_of_every_day_are_not_said_to_have_no_date():
    """Of the releases in May, those of the tanks anything was ever let out of: these rows have a
    date and none is asked of; the rows of the gates have none."""
    for of, other, code in (
        ("releases", {"table": "dam.releases", "subject": "dam.tanks"}, "rows_in.ever"),
        ("releases", {"table": "dam.gates", "subject": "dam.releases"}, "rows_in.undated"),
    ):
        spec = _spec(_sum(of), rows_in=[other | {"within": "ever"}], **IN_THE_MONTH)
        made = _made(DAM, spec)
        assert made.ready is not None, made.said
        assert on_duck(DAM, ROWS_UNPARTED)("", made.ready.sql).rows == [["40"]]
        said = {n.code for n in [*made.ready.notes, *made.ready.basis]}
        assert said & {"rows_in.ever", "rows_in.undated"} == {code}


@pytest.mark.parametrize("kind", ["int", "bigint", "string"])
def test_a_partition_that_writes_its_day_as_a_number_is_compared_with_numbers(kind):
    """20260531 in a column of int: a text beside it is a statement the engine refuses."""
    releases = DAM.table("dam.releases")
    known = _lagged(
        _with(
            "dam.releases",
            columns=[
                column("dt", kind, "time", partition_key=True, values=["20260531", "20260601"]),
                *releases.columns,
            ],
            temporal_partition_keys=["dt"],
            latest_partition={"dt": "20260601"},
            earliest_partition={"dt": "20260101"},
        ),
        0,
        0,
    )
    days = [int(str(r[2]).replace("-", "")) for r in ROWS_UNPARTED["dam.releases"]]
    if kind == "string":
        days = [str(d) for d in days]
    kept = [(d, *r) for d, r in zip(days, ROWS_UNPARTED["dam.releases"], strict=True)]
    first, last = ("'20260501'", "'20260531'") if kind == "string" else ("20260501", "20260531")
    for spec in (
        _spec(_sum("releases", IN_MAY)),
        _spec(_sum("releases"), filters=[IN_MAY]),
        _spec(_sum("releases", _on("releases.dt", "between", MAY))),
        _spec(_sum("releases"), **IN_THE_MONTH),
    ):
        made = _made(known, spec)
        assert made.ready is not None, made.said
        assert f'"dt" BETWEEN {first} AND {last}' in made.ready.sql
        assert on_duck(known, ROWS_UNPARTED | {"dam.releases": kept})("", made.ready.sql).rows == [
            ["40"]
        ]


def test_a_state_met_on_the_newest_day_is_none_of_the_rows_of_days_said():
    """The level of each tank is that of 1 June, and what is asked is of May (as over a period)."""
    known = KEPT.model_copy(
        update={"joins": [*KEPT.joins, join("dam.releases", "dam.gauges", ("tank_id", "tank_id"))]}
    )
    full = _on("gauges.litres", ">=", "50")
    assert _refused(known, _spec(LET_OUT, filters=[full])) == "join.day_unmatched"
    assert _refused(known, _spec(_sum("releases", IN_MAY, full))) == "join.day_unmatched"
    assert _asked(known, _spec(_sum("releases"), filters=[full]))[0] == [["5"]]
    # Joined by day it is the level of the day each release is of, with no end made up either.
    by_day = known.joins[-1].model_copy(update={"aligned_on": ("dt", "dt")})
    aligned = known.model_copy(update={"joins": [*KEPT.joins, by_day]})
    levels = [("2026-05-02", "a", 60), ("2026-05-31", "b", 10), ("2026-06-01", "a", 80)]
    since = _spec(_sum("releases", _on("releases.dt", ">=", MAY[0]), full))
    assert _asked(aligned, since, ROWS | {"dam.gauges": levels})[0] == [["35"]]
    assert "9999" not in compile_plan(aligned, since, today_is=TODAY).sql
    # Nor of rows elsewhere, by what they come to for each tank.
    level = {"column": {"table": "dam.gauges", "column": "litres"}}
    for said, found in (([IN_MAY], None), ([], [["1"]])):
        figures = [{"aggregation": "sum", "expression": level, "filters": said}]
        having = {"aggregation": "made", "figures": figures, "op": ">=", "value": 1}
        spec = _spec(_count("tanks"), rows_in=[{"table": "dam.releases", "having": having}])
        if found is None:
            assert _refused(known, spec) == "join.day_unmatched"
        else:
            assert _asked(known, spec)[0] == found


@pytest.mark.parametrize("role", ["dimension", "dictionary", "other", "snapshot"])
def test_a_table_kept_whole_in_each_partition_is_counted_once(role):
    """Each tank is in the partition of every day: those built in 2026 are one, not one a day."""
    tanks = KEPT.table("dam.tanks")
    known = _changed(
        KEPT,
        "dam.tanks",
        role=role,
        columns=[column("dt", "string", "time", partition_key=True), *tanks.columns],
        temporal_partition_keys=["dt"],
        latest_partition={"dt": "2026-06-01"},
    )
    days = ["2026-05-31", "2026-06-01"]
    rows = ROWS | {"dam.tanks": [(d, *r) for d in days for r in ROWS["dam.tanks"]]}
    built = _on("tanks.built_on", ">=", "2026-01-01")
    for spec in (_spec(_count("tanks", built)), _spec(_count("tanks"), filters=[built])):
        assert _asked(known, spec, rows)[0] == [["1"]]


def test_the_time_since_the_row_before_is_not_reported_of_days_said():
    """The rows it is reported of are the newest day's, and every one is read before them."""
    since = {"by": "let_out_on", "per": "tank_id", "unit": "day"}
    gap = _sum("releases", IN_MAY, name=None, aggregation="avg", gap=since)
    assert _refused(KEPT, _spec(gap)) == "plan.unplanned"


def test_an_inner_question_is_read_by_the_days_it_says():
    """The most let out of one tank in May."""
    inner = {
        "measures": [_sum("releases")],
        "filters": [IN_MAY],
        "dimensions": [{"table": "dam.releases", "column": "tank_id", "label": "tank"}],
    }
    most = {"table": "over", "aggregation": "max", "column": "m0", "label": "most"}
    assert _asked(KEPT, _spec(most, over=inner))[0] == [["30.0"]]


def test_beside_a_state_what_happened_is_of_its_days_too():
    """One day's level of the water and what was let out in the month."""
    for let_out in (LET_OUT, _sum("releases", _on("releases.dt", "between", MAY))):
        spec = _spec(LEFT, let_out, time_sense="day_state")
        assert _asked(KEPT, spec)[0] == [["100", "40"]]
