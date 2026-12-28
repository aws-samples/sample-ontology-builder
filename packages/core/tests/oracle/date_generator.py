"""Questions of the parts of dates (definition table date.part), drawn separately, so existing
survey seeds keep their meaning.

The world: visits (an event table of no partition), whose time `came_at` is a TIMESTAMP or a text
of one of three forms and whose `booked_on` is a DATE; sales (an event table of a dated partition
`dt`, with the time `sold_at`); a daily snapshot of shelves (`base_dt`, a text of either form or
a DATE, with `made_on`); and the guests visits and sales belong to, with the day they joined. The
days are of three months, their first and last ones and weekends among them; the hours lie on
both sides of midnight and of every bound a condition writes. A time is missing in some rows, and
where it is a text, a day alone, no date or a fraction of a second in others.

Each case is drawn on its own (date_draws):

- condition: figures under one or two conditions on parts, in every operator a part takes;
- breakdown: by one or two parts, the days of the table read or a period's;
- distinct: how many different days (hours, months) the rows of a group are of;
- night: hours over midnight, one of two ranges, neither, or beside other conditions;
- columns: a part of one date compared with the same part of another;
- elsewhere: subjects of so many different days, or with rows on such days;
- snapshot: a snapshot's figures of the days asked, by month or not;
- series: a time bucket of the date, its empty ones filled, read along time or left out;
- own: figures with conditions on parts of their own;
- labels: groups named by their days or hours;
- parent: a part of a parent's date;
- made: a number made of parts, or chosen by them (a night's fee half as much again);
- over: a question over an inner one by a part, or of the days asked;
- ratio: a figure over another, each of the days it is of;
- stepped: a funnel's steps, rows within days of another date or while something ran;
- across: figures of two tables side by side, one's or both's of the days asked;
- gap: the time since the row before of one guest, of the days asked or by a part of them;
- no_part: a value a part can never be, or a range whose end is before its start;
- moment: a time of day written in a condition (definition table cond.moment), as a person or a
  column writes one or by another clock, of a time held in each way and of rows that write none.
"""

import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.spec import (
    Case,
    CaseBranch,
    ColumnRef,
    ColumnsCompared,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Expression,
    Funnel,
    Gap,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    Period,
    QuerySpec,
    RowsHaving,
    RowsIn,
    Step,
    Window,
)
from oracle.generator import Chooser, Example, RandomChooser, World, _col, _join, _table

VISITS, SALES, SHELVES, GUESTS = "o.visits", "o.sales", "o.shelves", "o.guests"
# The date a period of each table is of.
ITS_DAY = {VISITS: "came_at", SALES: "dt", SHELVES: "base_dt"}
DATE_CASES = (
    "condition",
    "breakdown",
    "distinct",
    "night",
    "columns",
    "elsewhere",
    "snapshot",
    "series",
    "own",
    "labels",
    "parent",
    "made",
    "over",
    "ratio",
    "stepped",
    "across",
    "gap",
    "no_part",
    "moment",
)

FIRST, LAST = date(2026, 1, 25), date(2026, 4, 6)
EDGES = [
    date(2026, 1, 31),  # a Saturday, and the last
    date(2026, 2, 1),
    date(2026, 2, 2),  # a Monday
    date(2026, 2, 27),
    date(2026, 2, 28),
    date(2026, 3, 1),
    date(2026, 3, 30),
    date(2026, 3, 31),
    date(2026, 4, 1),
]
PERIODS = [
    (date(2026, 2, 1), date(2026, 2, 28)),
    (date(2026, 2, 1), date(2026, 3, 31)),
    (date(2026, 1, 1), date(2026, 12, 31)),
    (date(2026, 2, 26), date(2026, 3, 8)),
    (date(2026, 3, 1), date(2026, 3, 1)),
    (date(2026, 5, 1), date(2026, 5, 31)),
]
GUEST_IDS = ["g1", "g2", "g3", "g4"]
CLOCKS = ("timestamp", "iso", "iso_t", "compact")
MOMENTS = [
    (0, 0, 0),
    (0, 30, 0),
    (5, 59, 59),
    (6, 0, 0),
    (6, 0, 30),
    (12, 15, 0),
    (18, 0, 0),
    (18, 0, 59),
    (21, 59, 59),
    (22, 0, 0),
    (23, 59, 59),
]

NUMBERS = {
    "year": (2025, 2027),
    "quarter_of_year": (1, 4),
    "month_of_year": (1, 12),
    "day_of_month": (1, 31),
    "days_left_in_month": (0, 30),
    "day_of_week": (1, 7),
    "hour_of_day": (0, 23),
}
# The values a condition writes, those rows hold drawn more often.
WRITTEN: dict[str, list[str]] = {
    "date": [d.isoformat() for d in EDGES] + ["2026-02-15"],
    "year_month": ["2026-01", "2026-02", "2026-03", "2026-04", "2025-12"],
    "time_of_day": ["00:00", "06:00", "18:00", "21:59", "22:00", "23:59"],
    "year": ["2026", "2025"],
    "quarter_of_year": ["1", "2"],
    "month_of_year": ["1", "2", "3", "4"],
    "day_of_month": ["1", "2", "28", "31", "15"],
    "days_left_in_month": ["0", "1", "27"],
    "day_of_week": ["1", "5", "6", "7"],
    "hour_of_day": ["0", "5", "6", "18", "22", "23"],
}
DAY_PARTS = [p for p in WRITTEN if p not in ("hour_of_day", "time_of_day")]
TIME_PARTS = ["hour_of_day", "time_of_day"]
NEVER = [
    ("hour_of_day", "24"),
    ("hour_of_day", "-1"),
    ("hour_of_day", "10pm"),
    ("day_of_week", "0"),
    ("day_of_week", "8"),
    ("day_of_month", "32"),
    ("month_of_year", "13"),
    ("quarter_of_year", "0"),
    ("days_left_in_month", "31"),
    ("year_month", "2026-3"),
    ("year_month", "2026-13"),
    ("date", "2026-02-30"),
    ("date", "20260201"),
    ("time_of_day", "24:00"),
    ("time_of_day", "22:00:00"),
]


def _day(c: Chooser) -> date:
    if c.chance(0.55):
        return c.pick(EDGES)
    return FIRST + timedelta(days=c.int(0, (LAST - FIRST).days))


def _moment(c: Chooser) -> datetime:
    d, (hour, minute, second) = _day(c), c.pick(MOMENTS)
    return datetime(d.year, d.month, d.day, hour, minute, second)


def _written(c: Chooser, t: datetime, clock: str) -> Any:
    """A row's time, as its column writes one."""
    if clock == "timestamp":
        return t
    if c.chance(0.06):
        return c.pick(["n/a", ""])
    if clock == "compact":
        return t.strftime("%Y%m%d") if c.chance(0.06) else t.strftime("%Y%m%d%H%M%S")
    if c.chance(0.06):
        return t.date().isoformat()  # a day alone
    text = t.isoformat(sep="T" if clock == "iso_t" else " ")
    return text + (c.pick([".9996", ".125"]) if c.chance(0.15) else "")


def _samples(clock: str) -> list[str]:
    t = datetime(2026, 2, 3, 9, 30, 0)
    if clock == "timestamp":
        return []
    return [
        t.strftime("%Y%m%d%H%M%S") if clock == "compact" else t.isoformat(sep=" "),
    ]


def date_world(c: Chooser) -> World:
    clock, shelf_day = c.pick(CLOCKS), c.pick(["iso", "compact", "date"])
    known = c.chance(0.8)  # the days the visits are of were measured
    features = {f"date.clock.{clock}", f"date.shelf.{shelf_day}"}
    blank = c.chance(0.5)
    visits = []
    for i in range(c.int(0, 16)):
        came = _moment(c)
        booked = came.date() - timedelta(days=c.pick([0, 0, 1, 3, 20, 40]))
        visits.append(
            (
                f"v{i}",
                None if blank and c.chance(0.2) else _written(c, came, clock),
                None if blank and c.chance(0.2) else booked,
                c.pick([*GUEST_IDS, None]),
                c.pick(["open", "done", None]),
                c.pick([1.0, 2.5, 10.0, None]),
            )
        )
    sales = []
    for i in range(c.int(0, 16)):
        sold = _moment(c)
        sales.append(
            (
                (sold.date() + timedelta(days=c.pick([0, 0, 1]))).isoformat(),
                f"s{i}",
                None if c.chance(0.1) else sold,
                c.pick([*GUEST_IDS, "g9"]),
                c.pick([1.0, 2.0, 5.0, None]),
            )
        )
    taken = sorted({_day(c) for _ in range(c.int(1, 9))})
    shelves = [
        (_stored(d, shelf_day), item, c.pick(["left", "right", None]), c.pick([1, 2, 5]), _day(c))
        for d in taken
        for item in c.subset(["i1", "i2", "i3"], 0, 3)
    ]
    guests = [
        (g, _day(c) if c.chance(0.9) else None, c.pick(["KR", "JP", None])) for g in GUEST_IDS
    ]
    days = [_as_day(r[1]) for r in visits]
    held = sorted(d for d in days if d is not None)
    sold_on = sorted(r[0] for r in sales) or ["2026-02-01"]
    first_known = c.chance(0.7)
    tables = [
        _table(
            VISITS,
            [
                _col("visit_id", "string", "identifier"),
                _col(
                    "came_at",
                    "timestamp" if clock == "timestamp" else "string",
                    "time",
                    values=_samples(clock),
                ),
                _col("booked_on", "date", "time"),
                _col("guest_id", "string", "identifier"),
                _col("state", "string", "code"),
                _col("fee", "double", "measure"),
            ],
            key_columns=["visit_id"],
            key_verified=True,
            newest_date=held[-1].isoformat() if held and known else None,
            earliest_date=held[0].isoformat() if held and known else None,
        ),
        _table(
            SALES,
            [
                _col("dt", "string", "time", partition_key=True),
                _col("sale_id", "string", "identifier"),
                _col("sold_at", "timestamp", "time"),
                _col("guest_id", "string", "identifier"),
                _col("amt", "double", "measure"),
            ],
            temporal_partition_keys=["dt"],
            latest_partition={"dt": sold_on[-1]},
            earliest_partition={"dt": sold_on[0]} if first_known else {},
        ),
        _table(
            SHELVES,
            [
                _col(
                    "base_dt",
                    "date" if shelf_day == "date" else "string",
                    "time",
                    partition_key=True,
                ),
                _col("item_id", "string", "identifier"),
                _col("side", "string", "code"),
                _col("qty", "bigint", "measure"),
                _col("made_on", "date", "time"),
            ],
            role="snapshot",
            temporal_partition_keys=["base_dt"],
            latest_partition={"base_dt": str(_stored(taken[-1], shelf_day))},
            earliest_partition={"base_dt": str(_stored(taken[0], shelf_day))}
            if first_known
            else {},
            key_columns=["base_dt", "item_id"],
            key_verified=True,
        ),
        _table(
            GUESTS,
            [
                _col("guest_id", "string", "identifier"),
                _col("joined_on", "date", "time"),
                _col("country", "string", "code"),
            ],
            role="dimension",
            key_columns=["guest_id"],
            key_verified=True,
        ),
    ]
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=tables,
        joins=[
            _join(VISITS, GUESTS, [("guest_id", "guest_id")], False),
            _join(SALES, GUESTS, [("guest_id", "guest_id")], False),
        ],
        code_domains=[],
        concepts=[],
        metrics=[
            MetricKnowledge(
                id=f"{table}.rows",
                name="rows",
                label="every row",
                table=table,
                aggregation="count",
                target_column=None,
                time_column=on,
            )
            for table, on in ITS_DAY.items()
        ],
    )
    rows = {VISITS: visits, SALES: sales, SHELVES: shelves, GUESTS: guests}
    return World(snapshot, rows, features)


def _stored(d: date, form: str) -> Any:
    return d if form == "date" else d.strftime("%Y%m%d") if form == "compact" else d.isoformat()


def _as_day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    text = str(value or "").replace("-", "")[:8]
    try:
        return datetime.strptime(text, "%Y%m%d").date()
    except ValueError:
        return None


# ======================================================================================
# Specs
# ======================================================================================

# (table, date's column, whether it writes a time) of the dates a spec may read a part of.
DATES = [
    (VISITS, "came_at", True),
    (VISITS, "booked_on", False),
    (SALES, "dt", False),
    (SALES, "sold_at", True),
    (SHELVES, "base_dt", False),
    (SHELVES, "made_on", False),
]
AMOUNTS = {VISITS: "fee", SALES: "amt", SHELVES: "qty"}
THINGS = {VISITS: "guest_id", SALES: "guest_id", SHELVES: "item_id"}
CODES = {VISITS: "state", SHELVES: "side"}


def _part(c: Chooser, timed: bool) -> str:
    return c.pick(TIME_PARTS) if timed and c.chance(0.5) else c.pick(DAY_PARTS)


def _condition(
    c: Chooser, table: str, of: str, part: str, feats: set[str], prefix: str = "date.op"
) -> Condition:
    """A condition on a part, by any operator a column takes."""
    column, values = f"{of}.{part}", WRITTEN[part]
    op = c.pick(
        ["=", "=", "!=", "in", "not in", ">", ">=", "<", "<=", "between", "is null", "is not null"]
    )
    feats |= {f"date.part.{part}", f"{prefix}.{op}"}
    value: Any = c.pick(values)
    if op in ("is null", "is not null"):
        value = ""
    elif op in ("in", "not in"):
        value = c.subset(values, 1, 3)
    elif op == "between":
        kind = float if part in NUMBERS else str
        value = sorted((c.pick(values), c.pick(values)), key=kind)
    return Condition(table=table, column=column, op=op, value=value)


def _figure(c: Chooser, table: str, label: str = "n", *, adds: bool = False) -> Measure:
    kinds = ["count", "count", "sum", "count_distinct"] + ([] if adds else ["avg", "max"])
    how = c.pick(kinds)
    column = {"count": None, "count_distinct": THINGS[table]}.get(how, AMOUNTS[table])
    return Measure(table=table, aggregation=how, column=column, label=label)


def _period(c: Chooser, table: str, p: float) -> Period | None:
    if not c.chance(p):
        return None
    start, end = c.pick(PERIODS)
    return Period(start=start, end=end, column=ColumnRef(table=table, column=ITS_DAY[table]))


def _unlike(conditions: list[Condition]) -> list[Condition]:
    """No two conditions asking one column to equal two values: both sides refuse those."""
    kept: list[Condition] = []
    for one in conditions:
        if not any(k.column == one.column and k.op == one.op == "=" for k in kept):
            kept.append(one)
    return kept


def _by(c: Chooser, table: str, p: float) -> list[Dimension]:
    """A breakdown by what is no date, now and then."""
    if not c.chance(p):
        return []
    options = [Dimension(table=table, column=THINGS[table], label="thing")]
    if table in CODES:
        options.append(Dimension(table=table, column=CODES[table], label="code"))
    if table != SHELVES:
        options.append(Dimension(table=GUESTS, column="country", label="country"))
    return [c.pick(options)]


def _condition_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    table, of, timed = c.pick(DATES)
    filters = [_condition(c, table, of, _part(c, timed), feats)]
    if c.chance(0.4):
        other, on, clocked = c.pick([d for d in DATES if d[0] == table])
        filters.append(_condition(c, other, on, _part(c, clocked), feats))
    return {
        "measures": [_figure(c, table)],
        "filters": _unlike(filters),
        "dimensions": _by(c, table, 0.3),
        "period": _period(c, table, 0.5),
    }


def _breakdown_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    table, of, timed = c.pick(DATES)
    parts = [_part(c, timed)]
    if c.chance(0.35):
        parts.append(c.pick([p for p in WRITTEN if p != parts[0] and (timed or p in DAY_PARTS)]))
    feats |= {f"date.by.{p}" for p in parts}
    dimensions = [Dimension(table=table, column=f"{of}.{p}", label=p) for p in parts]
    filters = []
    if c.chance(0.3):
        filters = [_condition(c, table, of, _part(c, timed), feats)]
    figures = [_figure(c, table)]
    if c.chance(0.2):
        figures.append(
            Measure(label="share", derive=Derived(op="share", of=0))
            if c.chance(0.5)
            else _figure(c, table, "m")
        )
    return {
        "measures": figures,
        "dimensions": dimensions,
        "filters": filters,
        "period": _period(c, table, 0.5),
    }


def _distinct_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    table, of, timed = c.pick(DATES)
    part = _part(c, timed)
    feats.add(f"date.distinct.{part}")
    return {
        "measures": [
            Measure(
                table=table, aggregation="count_distinct", column=f"{of}.{part}", label="different"
            )
        ],
        "dimensions": _by(c, table, 0.5),
        "period": _period(c, table, 0.7),
    }


def _night_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """From an evening hour to a morning one, over midnight."""
    table, of = c.pick([(VISITS, "came_at"), (SALES, "sold_at")])
    if c.chance(0.5):
        late, early = ("hour_of_day", "22"), ("hour_of_day", "6")
    else:
        late, early = ("time_of_day", "22:00"), ("time_of_day", "06:00")
    feats |= {f"date.night.{late[0]}"}
    ranges = [
        Condition(table=table, column=f"{of}.{late[0]}", op=">=", value=late[1]),
        Condition(table=table, column=f"{of}.{early[0]}", op="<", value=early[1]),
    ]
    kind = c.pick(["any_of", "any_of", "none_of"])
    feats.add(f"date.night.{kind}")
    filters: list[Any] = [ConditionTree(**{kind: ranges})]
    if c.chance(0.4):
        filters.append(_condition(c, table, of, c.pick(DAY_PARTS), feats))
    if c.chance(0.3) and table in CODES:
        filters.append(Condition(table=table, column=CODES[table], op="=", value="done"))
    return {
        "measures": [_figure(c, table)],
        "filters": filters,
        "dimensions": _by(c, table, 0.3),
        "period": _period(c, table, 0.7),
    }


def _columns_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """One date's part and another's: of one month, of one day, before it."""
    table, one, other = c.pick(
        [
            (VISITS, "booked_on", "came_at"),
            (SALES, "sold_at", "dt"),
            (SHELVES, "made_on", "base_dt"),
        ]
    )
    part = c.pick(["date", "year_month", "year_month", "day_of_week", "year"])
    op = c.pick(["=", "=", "!=", "<", "<=", ">", ">="])
    feats |= {f"date.columns.{part}", f"date.columns.{op}"}
    return {
        "measures": [_figure(c, table)],
        "filters": [
            ConditionTree(
                columns=ColumnsCompared(
                    column=ColumnRef(table=table, column=f"{one}.{part}"),
                    op=op,
                    other=ColumnRef(table=table, column=f"{other}.{part}"),
                )
            )
        ],
        "dimensions": _by(c, table, 0.3),
        "period": _period(c, table, 0.6),
    }


def _elsewhere_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """The rows of guests who have rows on so many different days, or on such days."""
    counted, elsewhere = c.pick([(VISITS, VISITS), (SALES, VISITS), (VISITS, SALES)])
    of = {VISITS: "came_at", SALES: "sold_at"}[elsewhere]
    filters, having = [], None
    if c.chance(0.6):
        part = c.pick(["date", "date", "year_month", "day_of_week", "hour_of_day"])
        feats.add(f"date.having.{part}")
        having = RowsHaving(
            aggregation="count_distinct",
            column=f"{of}.{part}",
            op=c.pick([">=", ">=", "=", "<"]),
            value=c.pick([1, 2, 3]),
        )
    else:
        filters = [_condition(c, elsewhere, of, _part(c, True), feats, "date.elsewhere")]
    period = None
    if elsewhere == SALES and c.chance(0.5):  # visits are of two dates: none is theirs
        period = Period(
            start=date(2026, 1, 1),
            end=c.pick([date(2026, 2, 28), date(2026, 12, 31)]),
            column=ColumnRef(table=SALES, column="dt"),
        )
    return {
        "measures": [_figure(c, counted)],
        "rows_in": [
            RowsIn(
                table=elsewhere,
                subject=GUESTS,
                filters=filters,
                having=having,
                present=having is not None or c.chance(0.7),
                period=period,
                within="question" if period is not None or c.chance(0.4) else "ever",
            )
        ],
        "period": _period(c, counted, 0.6),
    }


def _snapshot_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """A snapshot's days: the first of each month, Mondays, the last one taken of them."""
    part = c.pick(["day_of_month", "days_left_in_month", "day_of_week", "date", "month_of_year"])
    filters: list[Any] = [_condition(c, SHELVES, "base_dt", part, feats, "date.snapshot")]
    if c.chance(0.25):
        filters.append(Condition(table=SHELVES, column="side", op="=", value="left"))
    if c.chance(0.15):
        both = [filters[0], Condition(table=SHELVES, column="side", op="=", value="right")]
        filters = [ConditionTree(any_of=both)]
        feats.add("date.snapshot.mixed")
    dimensions = []
    if c.chance(0.6):
        grain = c.pick(["month", "month", "week", "day", "year"])
        feats.add(f"date.snapshot.by.{grain}")
        dimensions = [
            Dimension(
                table=SHELVES,
                column="base_dt",
                time_grain=grain,
                label=grain,
                fill=c.chance(0.3),
            )
        ]
    elif c.chance(0.3):
        dimensions = [Dimension(table=SHELVES, column="side", label="side")]
    return {
        "measures": [_figure(c, SHELVES)],
        "filters": filters,
        "dimensions": dimensions,
        "period": _period(c, SHELVES, 0.6),
    }


def _series_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """A bucket of the date whose part is asked: those of none of the days asked are none."""
    table, of = c.pick([(VISITS, "came_at"), (SALES, "dt"), (VISITS, "booked_on")])
    grain = c.pick(["day", "day", "week", "month"])
    feats.add(f"date.series.{grain}")
    asked: list[Any] = [_condition(c, table, of, c.pick(DAY_PARTS), feats, "date.series.op")]
    if c.chance(0.3):
        asked = [
            ConditionTree(
                **{
                    c.pick(["any_of", "none_of", "all_of"]): [
                        asked[0],
                        _condition(c, table, of, c.pick(DAY_PARTS), feats, "date.series.op"),
                    ]
                }
            )
        ]
        feats.add("date.series.tree")
    measures = [_figure(c, table, adds=True)]
    along = c.pick([None, None, "previous", "running_total", "moving_average", "change_rate"])
    if along is not None:
        periods = 2 if along == "moving_average" else None
        measures.append(Measure(label="along", derive=Derived(op=along, of=0, periods=periods)))
        feats.add(f"date.series.{along}")
    dimensions = [
        Dimension(table=table, column=of, time_grain=grain, label=grain, fill=c.chance(0.4))
    ]
    if c.chance(0.2):
        dimensions.append(Dimension(table=table, column=f"{of}.day_of_week", label="weekday"))
        feats.add("date.series.beside")
    elif c.chance(0.25):
        dimensions += _by(c, table, 1.0)
    period = _period(c, table, 0.7)
    if period is not None:
        period = period.model_copy(update={"column": ColumnRef(table=table, column=of)})
    return {
        "measures": measures,
        "filters": asked if c.chance(0.85) else [],
        "dimensions": dimensions,
        "period": period,
    }


def _own_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """Figures of the rows of their own days or hours, one beside another."""
    table, of, timed = c.pick(DATES)
    figures = []
    for n in range(c.int(1, 3)):
        figure = _figure(c, table, f"n{n}")
        if n == 0 or c.chance(0.6):
            own = _condition(c, table, of, _part(c, timed), feats, "date.own")
            figure = figure.model_copy(update={"filters": [own]})
        figures.append(figure)
    dimensions = _by(c, table, 0.4)
    # Of the date its period is of too: a bucket of another one is no calendar of the figures.
    if of == ITS_DAY[table] and c.chance(0.6):
        grain = c.pick(["month", "month", "week", "day"])
        feats.add(f"date.own.by.{grain}")
        dimensions.append(
            Dimension(table=table, column=of, time_grain=grain, label=grain, fill=c.chance(0.3))
        )
    return {
        "measures": figures,
        "dimensions": dimensions,
        "period": _period(c, table, 0.6),
    }


def _labels_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """Weekends and weekdays, night and day: a label of each row by a part."""
    table, of, timed = c.pick(DATES)
    if timed and c.chance(0.5):
        part, when = "hour_of_day", {"op": "<", "value": "6"}
    else:
        part, when = "day_of_week", {"op": "in", "value": ["6", "7"]}
    feats.add(f"date.labels.{part}")
    labels = Labels(
        branches=[
            LabelBranch(when=Condition(table=table, column=f"{of}.{part}", **when), label="one")
        ],
        otherwise=c.pick(["other", None]),
    )
    return {
        "measures": [_figure(c, table)],
        "dimensions": [Dimension(table=table, label="kind", labels=labels)],
        "period": _period(c, table, 0.6),
    }


def _parent_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    table = c.pick([VISITS, SALES])
    part = c.pick(DAY_PARTS)
    if c.chance(0.5):
        feats.add("date.parent.by")
        return {
            "measures": [_figure(c, table)],
            "dimensions": [Dimension(table=GUESTS, column=f"joined_on.{part}", label=part)],
            "period": _period(c, table, 0.6),
        }
    feats.add("date.parent.condition")
    return {
        "measures": [_figure(c, table)],
        "filters": [_condition(c, GUESTS, "joined_on", part, feats, "date.parent.op")],
        "dimensions": _by(c, table, 0.3),
        "period": _period(c, table, 0.6),
    }


def _made_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """A fee half as much again at night or on some days, the days left of a month added up."""
    table, of, timed = c.pick(DATES)

    def column(name: str) -> Expression:
        return Expression(column=ColumnRef(table=table, column=name))

    how = c.pick(["case", "case", "number", "aggregate"])
    feats.add(f"date.made.{how}")
    if how == "aggregate":
        part = c.pick([p for p in NUMBERS if timed or p in DAY_PARTS])
        figure = Measure(
            table=table,
            aggregation=c.pick(["sum", "avg", "min", "max"]),
            column=f"{of}.{part}",
            label="n",
        )
    else:
        part = c.pick(["hour_of_day", "time_of_day"] if timed and c.chance(0.6) else DAY_PARTS)
        when = _condition(c, table, of, part, feats, "date.made.op")
        half = Case(
            branches=[CaseBranch(when=when, then=Expression(number=1.5))],
            otherwise=Expression(number=1.0) if c.chance(0.7) else None,
        )
        by = Expression(case=half)
        if how == "number":
            by = column(f"{of}.{c.pick(['day_of_month', 'days_left_in_month', 'month_of_year'])}")
        figure = Measure(
            table=table,
            aggregation=c.pick(["sum", "avg"]),
            expression=Expression(op="*", left=column(AMOUNTS[table]), right=by),
            label="n",
        )
    return {
        "measures": [figure],
        "dimensions": _by(c, table, 0.4),
        "period": _period(c, table, 0.6),
    }


def _over_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """The most a day of the week came to, the average of the days asked."""
    table, of, timed = c.pick(DATES)
    if c.chance(0.6):
        part = _part(c, timed)
        dimensions = [Dimension(table=table, column=f"{of}.{part}", label=part)]
        feats.add(f"date.over.by.{part}")
    else:
        dimensions = [Dimension(table=table, column=THINGS[table], label="thing")]
        feats.add("date.over.things")
    filters = []
    if c.chance(0.6):
        filters = [_condition(c, table, of, _part(c, timed), feats, "date.over.op")]
    inner = InnerQuery(
        measures=[_figure(c, table, adds=True)],
        dimensions=dimensions,
        filters=filters,
        period=_period(c, table, 0.6),
    )
    return {
        "over": inner,
        "measures": [
            Measure(
                table="over", aggregation=c.pick(["avg", "max", "count"]), column="m0", label="n"
            )
        ],
    }


def _ratio_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """Visits at night of all visits, Saturday's fees of a week's; of each bucket, by one that
    divides itself too."""
    table, of, timed = c.pick(DATES)
    dimensions = _by(c, table, 0.4)
    if of == ITS_DAY[table] and c.chance(0.4):
        grain = c.pick(["month", "week", "day"])
        feats.add(f"date.ratio.by.{grain}")
        dimensions.append(Dimension(table=table, column=of, time_grain=grain, label=grain))
    if c.chance(0.4):
        feats.add("date.ratio.divided")
        figure = _figure(c, table, "of", adds=True)
        own = _condition(c, table, of, _part(c, timed), feats, "date.ratio.op")
        divided = {"filters": [own], "divide_by": f"{table}.rows"}
        return {
            "measures": [figure.model_copy(update=divided)],
            "dimensions": dimensions,
            "period": _period(c, table, 0.6),
        }
    figures = []
    for n in range(2):
        figure = Measure(table=table, aggregation="count", label=f"n{n}")
        if n == 0 or c.chance(0.4):
            own = _condition(c, table, of, _part(c, timed), feats, "date.ratio.op")
            figure = figure.model_copy(update={"filters": [own]})
        figures.append(figure)
    figures.append(Measure(label="of", derive=Derived(op="ratio", of=0, other=1)))
    filters = []
    if c.chance(0.3):
        filters = [_condition(c, table, of, _part(c, timed), feats, "date.ratio.op")]
        feats.add("date.ratio.both")
    return {
        "measures": figures,
        "filters": filters,
        "dimensions": dimensions,
        "period": _period(c, table, 0.6),
    }


def _stepped_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    how = c.pick(["funnel", "window"])
    feats.add(f"date.stepped.{how}")
    if how == "funnel":
        steps = []
        for n in range(2):
            own = [_condition(c, VISITS, "came_at", _part(c, True), feats, "date.stepped.op")]
            steps.append(Step(label=f"s{n}", filters=own if n == 0 or c.chance(0.5) else []))
        return {
            "funnel": Funnel(table=VISITS, subject="guest_id", time="came_at", steps=steps),
            "period": _period(c, VISITS, 0.6),
        }
    return {
        "measures": [_figure(c, VISITS)],
        "filters": [_condition(c, VISITS, "came_at", _part(c, True), feats, "date.stepped.op")],
        "windows": [
            Window(
                column=ColumnRef(table=VISITS, column="booked_on"),
                anchor=ColumnRef(table=GUESTS, column="joined_on"),
                start_days=0,
                end_days=c.pick([7, 30]),
            )
        ],
        "period": _period(c, VISITS, 0.6),
    }


def _across_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """Figures of two tables side by side, one's or both's of the days or hours asked."""
    if c.chance(0.6):
        grain = c.pick(["day", "week", "month"])
        feats.add(f"date.across.{grain}")
        dates = {SALES: ("dt", False), SHELVES: ("base_dt", False)}
        by = Dimension(table=SALES, column="dt", time_grain=grain, label=grain, fill=c.chance(0.4))
    else:
        feats.add("date.across.guests")
        dates = {SALES: ("sold_at", True), VISITS: ("came_at", True)}
        by = Dimension(table=GUESTS, column="country", label="country")
    asked = c.subset(list(dates), 1, 2)
    figures = []
    for n, (table, (of, timed)) in enumerate(dates.items()):
        figure = _figure(c, table, f"n{n}")
        if table in asked:  # its own: of a condition of the question's, the other table has none
            one = _condition(c, table, of, _part(c, timed), feats, "date.across.op")
            figure = figure.model_copy(update={"filters": [one]})
        figures.append(figure)
    filters = []
    if by.table == GUESTS and c.chance(0.4):
        filters = [_condition(c, GUESTS, "joined_on", c.pick(DAY_PARTS), feats, "date.across.op")]
    period = None
    if SHELVES in dates and c.chance(0.6):
        start, end = c.pick(PERIODS)
        period = Period(start=start, end=end)
    return {"measures": figures, "filters": filters, "dimensions": [by], "period": period}


def _gap_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """The time from a guest's row before to each, of the rows on the days or at the hours asked."""
    table, by, timed = c.pick(
        [(VISITS, "came_at", True), (VISITS, "booked_on", False), (SALES, "sold_at", True)]
    )
    feats.add(f"date.gap.{by}")
    asked = [_condition(c, table, by, _part(c, timed), feats, "date.gap.op")]
    figure = Measure(
        table=table,
        aggregation=c.pick(["avg", "max", "count"]),
        label="between",
        gap=Gap(by=by, per="guest_id", unit=c.pick(["day", "hour"]) if timed else "day"),
    )
    own, dimensions = c.chance(0.4), []
    if c.chance(0.4):
        part = _part(c, timed)
        dimensions = [Dimension(table=table, column=f"{by}.{part}", label=part)]
        feats.add("date.gap.by")
    return {
        "measures": [figure.model_copy(update={"filters": asked if own else []})],
        "filters": [] if own else asked,
        "dimensions": dimensions,
        "period": _period(c, table, 0.6),
    }


def _no_part_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    if c.chance(0.3):
        part, low, high = c.pick(
            [
                ("hour_of_day", "22", "6"),
                ("time_of_day", "22:00", "06:00"),
                ("day_of_week", "6", "1"),
            ]
        )
        feats.add("date.no_part.between")
        bad = Condition(table=VISITS, column=f"came_at.{part}", op="between", value=[low, high])
    else:
        part, value = c.pick(NEVER)
        feats.add(f"date.no_part.{part}")
        op = c.pick(["=", "!=", ">=", "in"])
        written = [value, WRITTEN[part][0]] if op == "in" else value
        bad = Condition(table=VISITS, column=f"came_at.{part}", op=op, value=written)
    where = c.pick(["filters", "own", "tree"])
    figure = _figure(c, VISITS)
    if where == "own":
        return {"measures": [figure.model_copy(update={"filters": [bad]})]}
    beside = Condition(table=VISITS, column="state", op="=", value="done")
    filters: list[Any] = [bad] if where == "filters" else [ConditionTree(any_of=[bad, beside])]
    return {"measures": [figure], "filters": filters}


# Texts that write no time, in each of the two forms: a day and something after it, a time by
# another clock or as no clock says it.
NO_TIME = {
    "marked": [
        "2026-02-01 ",
        "2026-02-01T",
        "2026-02-01T06:00:00+09:00",
        "2026-02-01 06:00:00 UTC",
        "2026-02-01T24:00:00",
        "2026-02-01 6:00",
        "2026-02-01 06:60:00",
        "2026-02-30 06:00:00",
    ],
    "bare": [
        "20260201 ",
        "202602010600",
        "20260201T060000",
        "20260201240000",
        "20260201066000",
        "20260230060000",
    ],
}
SAID_AS = ("blank", "t", "minute", "z", "below", "bare", "hour_24", "ahead")
AS_DAYS = ("range", "from", "until", "to", "after")  # with their times; "but": days alone


def _said_time(c: Chooser, t: datetime, feats: set[str], ahead: float) -> str:
    """A moment as a condition writes it (an hour 24, its day's midnight): `ahead`, how often by a
    clock nine hours ahead of UTC."""
    how = "ahead" if c.chance(ahead) else c.pick(SAID_AS[:-1])
    if how == "minute" and t.second:
        how = "blank"
    feats.add(f"date.moment.said.{how}")
    match how:
        case "t":
            return t.isoformat()
        case "minute":
            return f"{t:%Y-%m-%d %H:%M}"
        case "z":
            return f"{t.isoformat()}Z"
        case "below":
            return f"{t} ".strip() + c.pick([".5", ".999999", ".1234567"])
        case "bare":
            return f"{t:%Y%m%d%H%M%S}"
        case "hour_24":
            return f"{t.date() - timedelta(days=1)} 24:00:00"
        case "ahead":
            return f"{(t + timedelta(hours=9)).isoformat()}+09:00"
    return str(t)


def _moments_held(rows: list[tuple]) -> list[datetime]:
    """The moments the visits' rows write."""
    held = []
    for value in (r[1] for r in rows):
        digits = value.strftime("%Y%m%d%H%M%S") if isinstance(value, datetime) else str(value)
        digits = re.sub(r"\D", "", digits)[:14]
        if len(digits) == 14:
            held.append(datetime.strptime(digits, "%Y%m%d%H%M%S"))
    return held


def _moment_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """A time of day in a condition. The visits' texts gain a Z now and then, and lose what they
    were seen to be written in."""
    clock = next(f for f in w.features if f.startswith("date.clock.")).rpartition(".")[2]
    zoned = clock in ("iso", "iso_t") and c.chance(0.4)
    seen = c.pick(["as written"] * 8 + ["none", "both"]) if clock != "timestamp" else "as written"
    feats |= {f"date.moment.clock.{clock}{'.z' if zoned else ''}", f"date.moment.seen.{seen}"}

    def stored(value: Any) -> Any:
        return f"{value}Z" if zoned and re.match(r".{10}[ T]", str(value)) else value

    days_only = c.chance(0.1)  # a text of days alone
    whole = c.chance(0.6 if days_only else 0.25)
    but = not (days_only or whole) and c.chance(0.12)
    held = _moments_held(w.rows[VISITS])
    rows = [(r[0], stored(r[1]), *r[2:]) for r in w.rows[VISITS]]
    if clock != "timestamp":
        odd = NO_TIME["bare" if clock == "compact" else "marked"]
        rows = [(r[0], c.pick(odd), *r[2:]) if c.chance(0.15) else r for r in rows]
    w.rows[VISITS] = rows
    samples = {
        "as written": [stored(v) for v in _samples(clock)],
        "none": [],
        "both": ["2026-02-03 09:30:00", "20260203093000"],
    }[seen]
    visits = next(t for t in w.snapshot.tables if t.id == VISITS)
    columns = [
        x.model_copy(update={"values": samples}) if x.name == "came_at" else x
        for x in visits.columns
    ]
    tables = [
        t.model_copy(update={"columns": columns}) if t is visits else t for t in w.snapshot.tables
    ]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})

    table, of = c.pick([(VISITS, "came_at")] * 5 + [(SALES, "sold_at")])
    if days_only:
        table, of = SALES, "dt"
    elif table == SALES:
        held = [r[2] for r in w.rows[SALES] if r[2] is not None]

    def moment() -> datetime:
        return c.pick(held) if held and c.chance(0.5) else _moment(c)

    if whole:
        first, last = sorted((_day(c), _day(c)))
        how = c.pick([k for k in AS_DAYS if not (days_only and k == "range")])
        feats.add(f"date.moment.days.{how}")
        start = c.pick([f"{first} 00:00:00", f"{first}T00:00", str(first)])
        end = c.pick([f"{last} 23:59:59", f"{last}T23:59:59.999", f"{last} 23:59:59.9999999"])
        op, value = {
            "range": ("between", [start, c.pick([end, end, str(last)])]),
            "from": (">=", f"{first} 00:00:00"),
            "until": ("<", c.pick([f"{last}T00:00:00Z", f"{last - timedelta(days=1)} 24:00:00"])),
            "to": ("<=", end),
            "after": (">", end),
        }[how]
    elif but:
        op = c.pick(["!=", "not in"])
        feats.add("date.moment.days.but")
        value = str(_day(c)) if op == "!=" else [str(_day(c)) for _ in range(c.int(1, 3))]
    else:
        ahead = 0.3 if zoned else 0.04
        op = c.pick(["=", "!=", "in", "not in", "<", "<=", ">", ">=", "between", "between"])
        if days_only:
            op = c.pick(["<", "<=", ">", ">=", "!="])
        feats.add(f"date.moment.op.{op}")
        value: Any = _said_time(c, moment(), feats, ahead)
        if op in ("in", "not in"):
            value = [_said_time(c, moment(), feats, ahead) for _ in range(c.int(1, 3))]
            if c.chance(0.3):
                value = [str(_day(c)), *value]
                feats.add("date.moment.among_days")
        elif op == "between":
            low, high = sorted((moment(), moment()))
            value = [_said_time(c, low, feats, ahead), _said_time(c, high, feats, ahead)]
            if c.chance(0.5):
                end = c.pick([0, 1])
                value[end] = f"{(low, high)[end]:{c.pick(['%Y-%m-%d', '%Y-%m-%d', '%Y%m%d'])}}"
                feats.add(f"date.moment.beside_a_day.{('first', 'last')[end]}")
    asked: Any = Condition(table=table, column=of, op=op, value=value)
    where = c.pick(["filters", "filters", "own", "any_of", "none_of"])
    feats.add(f"date.moment.where.{where}")
    figure = _figure(c, table)
    beside = Condition(table=table, column=THINGS[table], op="=", value="g1")
    if where == "own":
        figure = figure.model_copy(update={"filters": [asked]})
    elif where in ("any_of", "none_of"):
        asked = ConditionTree(**{where: [asked, beside]})
    dimensions = _by(c, table, 0.3)
    if not dimensions and c.chance(0.4):
        on = ITS_DAY[table]
        dimensions = [
            Dimension(table=table, column=on, time_grain=c.pick(["day", "month"]), label="when")
        ]
        feats.add("date.moment.by_time")
    return {
        "measures": [figure],
        "filters": [] if where == "own" else [asked],
        "dimensions": dimensions,
        "period": _period(c, table, 0.4),
    }


_CASES = {
    "condition": _condition_case,
    "breakdown": _breakdown_case,
    "distinct": _distinct_case,
    "night": _night_case,
    "columns": _columns_case,
    "elsewhere": _elsewhere_case,
    "snapshot": _snapshot_case,
    "series": _series_case,
    "own": _own_case,
    "labels": _labels_case,
    "parent": _parent_case,
    "made": _made_case,
    "over": _over_case,
    "ratio": _ratio_case,
    "stepped": _stepped_case,
    "across": _across_case,
    "gap": _gap_case,
    "no_part": _no_part_case,
    "moment": _moment_case,
}


def date_example(c: Chooser, case: str) -> Example:
    w = date_world(c)
    feats = set(w.features) | {f"date.case.{case}"}
    spec = QuerySpec(answerable=True, **_CASES[case](c, w, feats))
    return Example(w, spec, feats)


def date_draws(n: int, seed: int = 0):
    """`n` draws of each case (DATE_CASES), seeded apart from the other grammars'."""
    for case in DATE_CASES:
        for i in range(n):
            at = seed * 1_000_003 + i
            yield at, case, date_example(RandomChooser(at), case)
