"""Questions that ask of each row what its thing has elsewhere (definition tables cond.thing_rows,
D62, and thing_rows.bucket, D63), told anew of each month or not (D65) and by a column of those rows
or of the row they belong to (rows_in.made, D56), drawn separately, so existing survey seeds keep
their meaning.

The world: huts, each on a side, of a size and built on a day; the stays there, each of a hut, of
one no table knows or of none, slept on a day (a DATE, a TIMESTAMP or a text of either form), in the
worlds of two dates asked for on another, and in those of two relations first given a hut that may
be another; the chores done there (an event table of a dated partition), and who helped with each,
at a hut only as its chore was; and a daily snapshot of what each hut keeps. The days are of three
months, their first and last ones among them, and a day or a hut is missing in some rows. A stay may
have been called off, which a rule of its table leaves out in a third of the worlds.

Each case is drawn on its own (things_draws):

- either: one of several conditions of which one is enough, or none may hold, beside the row's own;
- classes: each row in the class its hut is in, alone or beside another breakdown;
- own: figures of such rows alone, one beside another and over it;
- bucket: of one day, week or month of the hut, said by a date of the row or of its hut;
- anew: the same, said by the date the question reads the rows by;
- whose: by one of two columns of the rows asked of, or by the row each of them belongs to;
- each: each row shown or counted by its own key, or a chore by who helped with it;
- ranked: the first of a ranking, groups of so many;
- along: by a calendar, its empty days filled or not, with figures along time;
- before: the figures of the period before, or of a year ago, beside the period's;
- overall: a class's figure beside the one over every row, or over each group of a breakdown;
- across: stays and chores side by side, each by its own hut or its own day;
- gap: the days since the hut's stay before;
- stepped: rows within days of another date;
- over: an inner question's conditions and classes;
- snapshot: of a daily snapshot's rows, and of what one keeps;
- left: where the condition has no plan: refused by none, and answered by none.

And what a document's definition asks of each hut, held and referred to by its id (told_draws;
held.anew): a word of either of its numbers, a scale of classes, one class of it, and a number of
the rows at such huts; each of the days it says itself, of days the question says, or anew each
month.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from core.knowledge.model import KnowledgeSnapshot, MetricKnowledge
from core.query.class_rows import each_class, number_places
from core.query.held import HeldDefinition
from core.query.spec import (
    Case,
    CaseBranch,
    ColumnRef,
    Condition,
    ConditionTree,
    Derived,
    Dimension,
    Expression,
    FigureFormula,
    Gap,
    InnerQuery,
    LabelBranch,
    Labels,
    Measure,
    MeasureCompare,
    Overall,
    Period,
    QuerySpec,
    RowsFigure,
    RowsHaving,
    RowsIn,
    Top,
    Window,
)
from oracle.generator import Chooser, Example, RandomChooser, World, _col, _join, _table

HUTS, STAYS, CHORES = "o.huts", "o.stays", "o.chores"
HELPERS, KEPT = "o.helpers", "o.kept"
THINGS_CASES = (
    "either",
    "classes",
    "own",
    "bucket",
    "anew",
    "whose",
    "each",
    "ranked",
    "along",
    "before",
    "overall",
    "across",
    "gap",
    "stepped",
    "over",
    "snapshot",
    "left",
)
LEFT_AT = ("days", "elsewhere", "case", "every", "outer")

DAYS = [
    date(2026, 1, 31),
    date(2026, 2, 1),
    date(2026, 2, 2),  # a Monday
    date(2026, 2, 15),
    date(2026, 2, 28),
    date(2026, 3, 1),  # a Sunday
    date(2026, 3, 2),
    date(2026, 3, 17),
    date(2026, 3, 31),
    date(2026, 4, 1),
    date(2026, 4, 5),
]
PERIODS = [
    (date(2026, 2, 1), date(2026, 2, 28)),
    (date(2026, 3, 1), date(2026, 3, 31)),
    (date(2026, 2, 1), date(2026, 3, 31)),
    (date(2026, 1, 1), date(2026, 12, 31)),
    (date(2026, 2, 26), date(2026, 3, 8)),  # cut months
    (date(2026, 3, 1), date(2026, 3, 1)),
    (date(2026, 5, 1), date(2026, 5, 31)),
]
# The stays have a day they were asked for besides the one they were slept in: a period of another
# table's then says neither.
TWO_DATES = "things.two_dates"
HUT_IDS = ["h1", "h2", "h3", "h4", "h5"]
CLOCKS = ("date", "timestamp", "iso", "compact")

# The date a period of each table is of, what is added up there, what tells its rows apart by a
# few values, and what else there may be several of.
ITS_DAY = {HUTS: "built_on", STAYS: "slept_on", CHORES: "dt", KEPT: "base_dt"}
AMOUNTS = {HUTS: "size", STAYS: "beds", CHORES: "cost", HELPERS: "pails", KEPT: "qty"}
KEYS = {HUTS: "hut_id", STAYS: "stay_id", CHORES: "chore_id"}
CODES = {HUTS: "side", STAYS: "paid", CHORES: "kind", HELPERS: "helper", KEPT: "item_id"}
VALUES = {
    HUTS: ["north", "south"],
    STAYS: ["y", "n"],
    CHORES: ["whitewash", "kindling"],
    HELPERS: ["ann", "bo"],
    KEPT: ["i1", "i2"],
}


# ======================================================================================
# The world
# ======================================================================================


def _written(d: date, clock: str) -> Any:
    if clock == "timestamp":
        return datetime(d.year, d.month, d.day, 21, 30)
    return d if clock == "date" else d.strftime("%Y%m%d") if clock == "compact" else d.isoformat()


def things_world(
    c: Chooser, *, second: bool = False, two_dates: bool = False, one_table: bool = False
) -> World:
    """`second`: the stays are of a hut by two relations; `two_dates`: each was asked for on a day
    of its own; `one_table`: the chores are not kept in a partition for each day."""
    clock, ruled = c.pick(CLOCKS), c.chance(0.33)
    features = {f"things.clock.{clock}"} | ({"things.ruled"} if ruled else set())
    features |= {TWO_DATES} if two_dates else set()
    huts = [
        (h, c.pick(["north", "south", None]), c.pick([1, 2, 5, None]), _maybe(c, c.pick(DAYS)))
        for h in HUT_IDS[: c.int(3, 5)]
    ]
    their = [*(h[0] for h in huts), *(h[0] for h in huts), "h9", None]
    stays = []
    for i in range(c.int(0, 16)):
        slept = c.pick(DAYS)
        asked = slept - timedelta(days=c.pick([0, 1, 3, 20, 40]))
        hut = c.pick(their)
        row = (
            f"s{i}",
            hut,
            _maybe(c, _written(slept, clock)),
            *([_maybe(c, asked)] if two_dates else []),
            c.pick([1.0, 2.0, 3.5, None]),
            c.pick(["y", "n", None]),
            c.pick(["kept", "kept", "off", None]),
        )
        stays.append((*row, hut if c.chance(0.4) else c.pick(their)) if second else row)
    chores = [
        (
            c.pick(DAYS).isoformat(),
            f"c{i}",
            c.pick(their),
            c.pick(["whitewash", "kindling", None]),
            cost,
        )
        for i, cost in enumerate(c.pick([1.0, 2.0, 5.0, None]) for _ in range(c.int(0, 12)))
    ]
    helpers = [
        (
            f"p{i}",
            c.pick([*(r[1] for r in chores), "c99", None]),
            c.pick(["ann", "bo"]),
            c.pick([1, 2, 4, None]),
        )
        for i in range(c.int(0, 10))
    ]
    taken = sorted({c.pick(DAYS) for _ in range(c.int(1, 5))})
    kept = [
        (d.isoformat(), h, item, c.pick([1, 2, 5]))
        for d in taken
        for h in c.subset([h[0] for h in huts], 0, 3)
        for item in c.subset(["i1", "i2"], 1, 2)
    ]
    done = sorted(r[0] for r in chores) or ["2026-02-01"]
    slept_on = sorted(d for r in stays if (d := _day_of(r[2])) is not None)
    known = c.chance(0.6)  # the days the stays are of were measured
    off = {"excludes_rows_when": "off"} if ruled else {}
    tables = [
        _table(
            HUTS,
            [
                _col("hut_id", "string", "identifier"),
                _col("side", "string", "code"),
                _col("size", "bigint", "measure"),
                _col("built_on", "date", "time"),
            ],
            role="dimension",
            key_columns=["hut_id"],
            key_verified=True,
        ),
        _table(
            STAYS,
            [
                _col("stay_id", "string", "identifier"),
                _col("hut_id", "string", "identifier"),
                _col(
                    "slept_on",
                    clock if clock in ("date", "timestamp") else "string",
                    "time",
                    values=[] if clock in ("date", "timestamp") else [_written(DAYS[3], clock)],
                ),
                *([_col("asked_on", "date", "time")] if two_dates else []),
                _col("beds", "double", "measure"),
                _col("paid", "string", "code"),
                _col("state", "string", "code", **off),
                *([_col("first_id", "string", "identifier")] if second else []),
            ],
            key_columns=["stay_id"],
            key_verified=True,
            newest_date=slept_on[-1].isoformat() if slept_on and known else None,
            earliest_date=slept_on[0].isoformat() if slept_on and known else None,
        ),
        _table(
            CHORES,
            [
                _col("dt", "string", "time", partition_key=not one_table),
                _col("chore_id", "string", "identifier"),
                _col("hut_id", "string", "identifier"),
                _col("kind", "string", "code"),
                _col("cost", "double", "measure"),
            ],
            temporal_partition_keys=[] if one_table else ["dt"],
            latest_partition={} if one_table else {"dt": done[-1]},
            earliest_partition={} if one_table else {"dt": done[0]},
            newest_date=done[-1] if one_table else None,
            earliest_date=done[0] if one_table else None,
            key_columns=["chore_id"],
            key_verified=True,
        ),
        _table(
            HELPERS,
            [
                _col("helper_id", "string", "identifier"),
                _col("chore_id", "string", "identifier"),
                _col("helper", "string", "code"),
                _col("pails", "bigint", "measure"),
            ],
            key_columns=["helper_id"],
            key_verified=True,
        ),
        _table(
            KEPT,
            [
                _col("base_dt", "string", "time", partition_key=True),
                _col("hut_id", "string", "identifier"),
                _col("item_id", "string", "code"),
                _col("qty", "bigint", "measure"),
            ],
            role="snapshot",
            temporal_partition_keys=["base_dt"],
            latest_partition={"base_dt": taken[-1].isoformat()},
            earliest_partition={"base_dt": taken[0].isoformat()},
            key_columns=["base_dt", "hut_id", "item_id"],
            key_verified=True,
        ),
    ]
    joins = [
        _join(STAYS, HUTS, [("hut_id", "hut_id")], False),
        _join(CHORES, HUTS, [("hut_id", "hut_id")], False),
        _join(HELPERS, CHORES, [("chore_id", "chore_id")], False),
        _join(KEPT, HUTS, [("hut_id", "hut_id")], False),
    ]
    if second:
        first = _join(STAYS, HUTS, [("first_id", "hut_id")], False)
        joins.append(first.model_copy(update={"id": "the hut first given"}))
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=tables,
        joins=joins,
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
                time_column=ITS_DAY[table],
            )
            for table in (STAYS, CHORES)
        ],
    )
    rows: dict[str, list[tuple]] = {
        HUTS: huts,
        STAYS: stays,
        CHORES: chores,
        HELPERS: helpers,
        KEPT: kept,
    }
    return World(snapshot, rows, features)


def _maybe(c: Chooser, value: Any) -> Any:
    return None if c.chance(0.12) else value


def _day_of(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value).replace("-", ""), "%Y%m%d").date()


# ======================================================================================
# What is asked of a thing
# ======================================================================================


def _own(c: Chooser, table: str) -> Condition:
    """A condition on a column of the row itself."""
    if c.chance(0.6):
        op = c.pick(["=", "=", "!=", "in", "is null", "is not null"])
        value: Any = {"in": VALUES[table], "is null": "", "is not null": ""}.get(
            op, c.pick(VALUES[table])
        )
        return Condition(table=table, column=CODES[table], op=op, value=value)
    op = c.pick([">=", "<", ">"])
    return Condition(table=table, column=AMOUNTS[table], op=op, value=str(c.pick([1, 2, 3])))


def _enough(table: str, more_than: int) -> Condition:
    return Condition(table=table, column=AMOUNTS[table], op=">", value=str(more_than))


def _beside(c: Chooser, counted: str) -> Condition:
    """One of the row's own, or of its hut's."""
    if counted != HUTS and c.chance(0.4):
        return Condition(table=HUTS, column="side", op=c.pick(["=", "!="]), value="north")
    return _own(c, counted)


def _there(c: Chooser, table: str, feats: set[str]) -> RowsFigure:
    how = c.pick(["count", "count", "sum", "avg", "min", "max", "count_distinct", "median"])
    column = {"count": None, "count_distinct": CODES[table]}.get(how, AMOUNTS[table])
    feats.add(f"things.of.{how}")
    kept = [_own(c, table)] if c.chance(0.3) else []
    return RowsFigure(aggregation=how, column=column, filters=kept)


def _comes_to(
    c: Chooser, table: str, feats: set[str], by: ColumnRef | None = None
) -> RowsHaving | None:
    """What its rows come to: that there is any, one aggregate of a column, or a number made of
    figures. Whose the rows are is said of the last alone (`by`)."""
    how = c.pick(["one", "made", "share"] if by else ["any", "one", "one", "made", "share"])
    feats.add(f"things.{how}")
    if how == "any":
        return None
    op = c.pick([">=", ">=", ">", "<", "<=", "=", "!="])
    feats.add(f"things.op.{op}")
    limit = {"op": op, "value": float(c.pick([0, 1, 2, 3, 5])), "by": by}
    if how == "one" and by is None:
        kind = c.pick(["count", "count", "sum", "avg", "min", "max", "count_distinct"])
        column = {"count": None, "count_distinct": CODES[table]}.get(kind, AMOUNTS[table])
        return RowsHaving(aggregation=kind, column=column, **limit)
    if how == "one":
        return RowsHaving(aggregation="made", figures=[_there(c, table, feats)], **limit)
    if how == "share":
        part = RowsFigure(aggregation="count", filters=[_own(c, table)])
        whole = RowsFigure(aggregation="count")
        of = FigureFormula(op="/", left=FigureFormula(measure=0), right=FigureFormula(measure=1))
        hundred = FigureFormula(op="*", left=of, right=FigureFormula(number=100))
        limit["value"] = float(c.pick([0, 25, 50, 60, 100]))
        return RowsHaving(aggregation="made", figures=[part, whole], formula=hundred, **limit)
    figures = [_there(c, table, feats) for _ in range(2)]
    formula = FigureFormula(
        op=c.pick(["+", "-", "*", "/"]),
        left=FigureFormula(measure=0),
        right=FigureFormula(measure=1),
    )
    return RowsHaving(aggregation="made", figures=figures, formula=formula, **limit)


def _asks(
    c: Chooser, feats: set[str], table: str | None = None, *, by: ColumnRef | None = None, **said
) -> ConditionTree:
    """That the row's hut has, or has not, such rows in a table, or rows that come to so much."""
    table = table or c.pick([STAYS, STAYS, CHORES])
    present, within = c.chance(0.7), c.pick(["question", "ever"])
    if table == HELPERS or (table == STAYS and TWO_DATES in feats):
        within = "ever"  # of no date, or of two
    feats |= {f"things.rows.{table}", f"things.present.{present}"}
    rows = {
        "table": table,
        "subject": HUTS if by else c.pick([None, HUTS]),
        "filters": [_enough(table, c.pick([0, 1]))] if c.chance(0.25) else [],
        "present": present,
        "within": within,
        "having": _comes_to(c, table, feats, by),
        **said,
    }
    return ConditionTree(thing_rows=RowsIn(**rows))


def _tree(c: Chooser, leaves: list[Any], feats: set[str]) -> ConditionTree:
    kind = c.pick(["any_of", "any_of", "none_of", "all_of"])
    feats.add(f"things.tree.{kind}")
    if len(leaves) > 2 and c.chance(0.6):
        inner = ConditionTree(**{c.pick(["any_of", "none_of", "all_of"]): leaves[1:]})
        leaves = [leaves[0], inner]
        feats.add("things.tree.nested")
    return ConditionTree(**{kind: leaves})


def _unlike(conditions: list[Condition]) -> list[Condition]:
    """No two that ask one column to equal two values, which a question of both is refused for."""
    columns = [c.column for c in conditions if c.op == "="]
    return conditions[:1] if len(columns) != len(set(columns)) else conditions


type Asking = Callable[[], ConditionTree]


def _several(c: Chooser, counted: str, ask: Asking, feats: set[str]) -> ConditionTree:
    """What is asked of the hut among other conditions, or alone."""
    leaves: list[Any] = [ask() for _ in range(c.int(1, 2))]
    leaves += _unlike([_beside(c, counted) for _ in range(c.int(0, 2))])
    return _tree(c, leaves, feats) if len(leaves) > 1 or c.chance(0.3) else leaves[0]


def _classes(c: Chooser, counted: str, ask: Asking, feats: set[str]) -> Dimension:
    branches = [
        LabelBranch(when=ask() if c.chance(0.7) else _several(c, counted, ask, feats), label=label)
        for label in ("full", "good", "poor")[: c.int(1, 3)]
    ]
    otherwise = c.pick([None, "none of them"])
    feats.add(f"things.otherwise.{otherwise is not None}")
    labels = Labels(branches=branches, otherwise=otherwise)
    return Dimension(table=counted, label="class", labels=labels)


# ======================================================================================
# The questions
# ======================================================================================


def _figure(c: Chooser, table: str, label: str = "n", *, adds: bool = False) -> Measure:
    kinds = ["count", "count", "sum", "count_distinct"]
    how = c.pick(kinds if adds else [*kinds, "avg", "max", "median"])
    column = {"count": None, "count_distinct": "hut_id"}.get(how, AMOUNTS[table])
    return Measure(table=table, aggregation=how, column=column, label=label)


def _counted(c: Chooser) -> str:
    return c.pick([HUTS, STAYS, STAYS, CHORES])


def _period(c: Chooser, table: str, p: float) -> dict[str, Any]:
    if not c.chance(p):
        return {}
    start, end = c.pick(PERIODS)
    on = ColumnRef(table=table, column=ITS_DAY[table])
    return {"period": Period(start=start, end=end, column=on)}


def _by(c: Chooser, table: str, p: float) -> list[Dimension]:
    if not c.chance(p):
        return []
    own = Dimension(table=table, column=CODES[table], label="code")
    return [c.pick([own, Dimension(table=HUTS, column="side", label="side")])]


def _calendar(c: Chooser, table: str, feats: set[str], fill: float = 0.0) -> Dimension:
    grain = c.pick(["month", "month", "week", "day"])
    feats.add(f"things.by.{grain}")
    on = ITS_DAY[table]
    return Dimension(table=table, column=on, time_grain=grain, label=grain, fill=c.chance(fill))


def _asked_in(
    c: Chooser, counted: str, ask: Asking, feats: set[str], place: str | None = None
) -> dict[str, Any]:
    """A question of one figure or two that asks it among its conditions, of one figure alone, or
    in the classes of a breakdown."""
    place = place or c.pick(["filters", "own", "classes"])
    feats.add(f"things.in.{place}")
    figure = _figure(c, counted)
    if place == "filters":
        filters: list[Any] = [_several(c, counted, ask, feats)]
        if c.chance(0.3):
            filters.append(_enough(counted, 0))
        return {"measures": [figure], "filters": filters}
    if place == "own":
        only = _figure(c, counted, "of them")
        only = only.model_copy(update={"filters": [_several(c, counted, ask, feats)]})
        return {"measures": c.pick([[figure, only], [only, figure], [only]])}
    return {"measures": [figure], "dimensions": [_classes(c, counted, ask, feats)]}


def _either_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    counted = _counted(c)
    spec = _asked_in(c, counted, lambda: _asks(c, feats), feats, "filters")
    return spec | {"dimensions": _by(c, counted, 0.4)} | _period(c, counted, 0.4)


def _classes_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    counted = _counted(c)
    spec = _asked_in(c, counted, lambda: _asks(c, feats), feats, "classes")
    if c.chance(0.25):
        measures = [_figure(c, counted, adds=True), Measure(label="share", derive=_share())]
        spec |= {"measures": measures}
        feats.add("things.classes.share")
    beside = _by(c, counted, 0.3)
    if counted != HUTS and c.chance(0.3):
        beside = [_calendar(c, counted, feats)]
    dimensions = [*beside, *spec["dimensions"]]
    if c.chance(0.3):
        spec["filters"] = [_beside(c, counted)]
    return spec | {"dimensions": dimensions} | _period(c, counted, 0.4)


def _share() -> Derived:
    return Derived(op="share", of=0)


def _own_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    counted = _counted(c)

    def ask() -> ConditionTree:
        return _asks(c, feats)

    figures = []
    for n in range(c.int(1, 3)):
        figure = _figure(c, counted, f"n{n}", adds=True)
        if n == 0 or c.chance(0.5):
            own = {"filters": [_several(c, counted, ask, feats)]}
            figure = figure.model_copy(update=own)
        figures.append(figure)
    if len(figures) > 1:
        op = c.pick(["ratio", "difference", "sum"])
        figures.append(Measure(label="of", derive=Derived(op=op, of=0, other=1)))
        feats.add(f"things.own.{op}")
    dimensions = _by(c, counted, 0.4)
    if counted != HUTS and c.chance(0.3):
        dimensions.append(_calendar(c, counted, feats))
    return {"measures": figures, "dimensions": dimensions} | _period(c, counted, 0.4)


def _in_a_bucket(c: Chooser, table: str, feats: set[str]) -> dict[str, Any]:
    """One day, week or month of the rows there."""
    grain, after = c.pick(["month", "month", "week", "day"]), c.pick([0, 0, 0, 1, 2])
    feats |= {f"things.bucket.{grain}", f"things.after.{after}"}
    within = c.pick(["question", "question", "ever"])  # said of no bucket: every row is read
    return {"date": ITS_DAY[table], "grain": grain, "after": after, "within": within}


def _bucket_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    counted = _counted(c)
    built = (HUTS, "built_on")
    slept = [(STAYS, "slept_on"), *([(STAYS, "asked_on")] if TWO_DATES in feats else [])]
    theirs = {STAYS: slept, CHORES: [(CHORES, "dt")]}

    def ask() -> ConditionTree:
        table = c.pick([STAYS, STAYS, CHORES])
        of, on = c.pick([*theirs.get(counted, []), built])
        feats.add(f"things.of_day.{'its hut' if (of, on) == built else 'its own'}")
        whose = {"of": ColumnRef(table=of, column=on)}
        return _asks(c, feats, table, **_in_a_bucket(c, table, feats), **whose)

    spec = _asked_in(c, counted, ask, feats)
    if counted != HUTS and c.chance(0.3):
        spec["dimensions"] = [_calendar(c, counted, feats), *spec.get("dimensions", [])]
    return spec | _period(c, counted, 0.5)


def _anew_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """Which month is asked, the row says by the date the question reads it by."""
    counted = c.pick([STAYS, STAYS, CHORES])

    def ask() -> ConditionTree:
        table = c.pick([STAYS, STAYS, CHORES])
        return _asks(c, feats, table, **_in_a_bucket(c, table, feats))

    spec = _asked_in(c, counted, ask, feats)
    if c.chance(0.5):
        spec["dimensions"] = [_calendar(c, counted, feats), *spec.get("dimensions", [])]
    period = _period(c, counted, 0.6)
    if counted == STAYS and period and TWO_DATES in feats and c.chance(0.5):
        # Read by another of its dates: each stay is still as full as the month it was slept in.
        on = ColumnRef(table=STAYS, column="asked_on")
        period = {"period": period["period"].model_copy(update={"column": on})}
        if c.chance(0.6):  # else by two dates, of which neither says the month of another table
            spec["dimensions"] = [d for d in spec.get("dimensions", []) if d.time_grain is None]
        feats.add("things.anew.by_another_date")
    return spec | period


def _whose_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """By one of two relations; or by the row each belongs to: helpers, by their chore's hut."""
    two = "the hut first given" in {j.id for j in w.snapshot.joins}
    counted = c.pick([HUTS, HUTS, CHORES] if two else [HUTS, STAYS, CHORES])

    def ask() -> ConditionTree:
        if two:
            by = ColumnRef(table=STAYS, column=c.pick(["hut_id", "first_id"]))
            feats.add(f"things.whose.{by.column}")
            bucket = _in_a_bucket(c, STAYS, feats) if c.chance(0.3) else {}
            if bucket:
                bucket["of"] = ColumnRef(table=HUTS, column="built_on")
            return _asks(c, feats, STAYS, by=by, **bucket)
        feats.add("things.whose.belongs")
        return _asks(c, feats, HELPERS, by=ColumnRef(table=CHORES, column="hut_id"))

    if two and c.chance(0.1):
        # Of the rows a question counts, by which they are meant is not told: refused by both.
        counted = STAYS
        feats.add("things.whose.refused")
    spec = _asked_in(c, counted, ask, feats)
    return spec | _period(c, counted, 0.3)


def _each_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """Whose rows are asked of is not told by what is shown or counted: a stay by its own key is
    still in the class of its hut."""
    counted = c.pick([HUTS, STAYS, STAYS, CHORES, CHORES])

    def ask() -> ConditionTree:
        if counted == HUTS:
            return _asks(c, feats)
        if counted == STAYS or c.chance(0.4):
            return _maybe_monthly(c, feats)
        feats.add("things.each.its_own")
        return _asks(c, feats, HELPERS, subject=c.pick([None, CHORES]))

    spec = _asked_in(c, counted, ask, feats)
    how = c.pick(["shown", "counted"])
    feats.add(f"things.each.{how}")
    if how == "shown":
        row = Dimension(table=counted, column=KEYS[counted], label="row")
        spec["dimensions"] = [row, *spec.get("dimensions", [])]
    else:
        each = {"aggregation": "count_distinct", "column": KEYS[counted], "expression": None}
        spec["measures"] = [m.model_copy(update=each) for m in spec["measures"]]
    return spec | _period(c, counted, 0.3)


def _ranked_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    counted = _counted(c)
    how = c.pick(["first", "groups"])
    feats.add(f"things.ranked.{how}")
    asked = [_several(c, counted, lambda: _asks(c, feats), feats)]
    hut = Dimension(table=counted, column="hut_id", label="hut")
    spec: dict[str, Any] = {
        "measures": [_figure(c, counted, adds=True)],
        "dimensions": [hut],
        "filters": asked,
    }
    if how == "first":
        spec["top"] = Top(n=c.int(1, 3), lowest=c.chance(0.3))
    else:
        limit = MeasureCompare(measure=0, op=c.pick([">=", ">", "<"]), value=c.pick([1, 2]))
        spec["compare"] = [limit]
    return spec | _period(c, counted, 0.3)


def _maybe_monthly(c: Chooser, feats: set[str]) -> ConditionTree:
    """Of every day of the hut, or of one bucket of its days."""
    table = c.pick([STAYS, STAYS, CHORES])
    return _asks(c, feats, table, **(_in_a_bucket(c, table, feats) if c.chance(0.5) else {}))


def _along_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    counted = c.pick([STAYS, CHORES])
    place = c.pick(["filters", "own", "classes"])
    spec = _asked_in(c, counted, lambda: _maybe_monthly(c, feats), feats, place)
    calendar = _calendar(c, counted, feats, 0.5)
    if calendar.fill:
        feats.add("things.along.filled")
    figures = [_figure(c, counted, adds=True), *spec["measures"][1:]]
    if place == "own":
        kept = [m for m in spec["measures"] if m.filters]
        figures = [kept[0], _figure(c, counted, "n", adds=True)]
    along = c.pick([None, "previous", "running_total", "moving_average", "change_rate"])
    if along is not None:
        periods = 2 if along == "moving_average" else None
        figures.append(Measure(label="along", derive=Derived(op=along, of=0, periods=periods)))
        feats.add(f"things.along.{along}")
    dimensions = [calendar, *spec.get("dimensions", [])]
    spec |= {"measures": figures, "dimensions": dimensions}
    return spec | _period(c, counted, 0.8)


def _before_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    counted = c.pick([STAYS, STAYS, CHORES])
    spec = _asked_in(c, counted, lambda: _maybe_monthly(c, feats), feats)
    figure = spec["measures"][0]
    shift = c.pick(["previous", "year_ago"])
    feats.add(f"things.before.{shift}")
    measures = [figure, figure.model_copy(update={"label": "before", "period_shift": shift})]
    if c.chance(0.4):
        op = c.pick(["difference", "change_rate"])
        measures.append(Measure(label="by", derive=Derived(op=op, of=0, other=1)))
    spec |= {"measures": measures}
    if c.chance(0.3) and not spec.get("dimensions"):
        spec["dimensions"] = _by(c, counted, 1.0)
    return spec | _period(c, counted, 1.0)


def _overall_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    counted = _counted(c)
    place = c.pick(["classes", "classes", "filters", "own"])
    spec = _asked_in(c, counted, lambda: _asks(c, feats), feats, place)
    figure = spec["measures"][0]
    dimensions = [*spec.get("dimensions", []), *_by(c, counted, 0.0 if place == "own" else 0.5)]
    if not dimensions:
        dimensions = _by(c, counted, 1.0)
    within = [c.int(0, 1)] if len(dimensions) > 1 and c.chance(0.6) else []
    beside = figure.model_copy(update={"label": "all", "overall": Overall(within=within)})
    if c.chance(0.2):
        beside = beside.model_copy(update={"filters": [_beside(c, counted)]})
    feats.add(f"things.overall.{'within' if within else 'all'}")
    measures = [figure, beside]
    if c.chance(0.4):
        measures.append(Measure(label="of all", derive=Derived(op="ratio", of=0, other=1)))
    return spec | {"measures": measures, "dimensions": dimensions} | _period(c, counted, 0.4)


def _across_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """Each table's rows by the hut they are of themselves."""
    figures = [_figure(c, STAYS, "stays", adds=True), _figure(c, CHORES, "chores", adds=True)]
    if c.chance(0.5):
        figures.reverse()
    spec: dict[str, Any] = {"dimensions": [Dimension(table=HUTS, column="side", label="side")]}
    if c.chance(0.4):
        spec["dimensions"] = [_calendar(c, figures[0].table or STAYS, feats)]
    elif c.chance(0.2):
        spec["dimensions"] = []

    def ask() -> ConditionTree:
        return _maybe_monthly(c, feats)

    where = c.pick(["own", "own", "both"])
    feats.add(f"things.across.{where}")
    if where == "own":
        at = c.int(0, 1)
        kept = {"filters": [_several(c, figures[at].table or "", ask, feats)]}
        figures[at] = figures[at].model_copy(update=kept)
    else:
        leaves = [ask(), Condition(table=HUTS, column="side", op="=", value="south")]
        spec["filters"] = [_tree(c, leaves, feats)]
    if c.chance(0.5):
        start, end = c.pick(PERIODS)
        spec["period"] = Period(start=start, end=end)
    return {"measures": figures} | spec


def _gap_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """The rows a gap is between are those the question reads."""
    figure = Measure(
        table=STAYS,
        aggregation=c.pick(["avg", "max", "count"]),
        label="between",
        gap=Gap(by="asked_on", per="hut_id", unit="day"),
    )
    asked = [_several(c, STAYS, lambda: _asks(c, feats), feats)]
    place = c.pick(["filters", "own", "classes"])
    feats.add(f"things.gap.{place}")
    period = {}
    if c.chance(0.4):
        start, end = c.pick(PERIODS)
        on = ColumnRef(table=STAYS, column="asked_on")
        period = {"period": Period(start=start, end=end, column=on)}
    if place == "filters":
        return {"measures": [figure], "filters": asked} | period
    if place == "own":
        return {"measures": [figure.model_copy(update={"filters": asked})]} | period
    classes = _classes(c, STAYS, lambda: _asks(c, feats), feats)
    return {"measures": [figure], "dimensions": [classes]} | period


def _stepped_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    spec = _asked_in(c, STAYS, lambda: _asks(c, feats), feats)
    window = Window(
        column=ColumnRef(table=STAYS, column="asked_on"),
        anchor=ColumnRef(table=HUTS, column="built_on"),
        start_days=0,
        end_days=c.pick([7, 40]),
    )
    return spec | {"windows": [window]} | _period(c, STAYS, 0.4)


def _over_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """The average a hut of such huts came to; the most a class did."""
    counted = c.pick([STAYS, STAYS, CHORES])
    how = c.pick(["kept", "classes"])
    feats.add(f"things.over.{how}")

    def ask() -> ConditionTree:
        return _asks(c, feats)

    inner: dict[str, Any] = {"measures": [_figure(c, counted, adds=True)]}
    if how == "kept":
        inner["filters"] = [_several(c, counted, ask, feats)]
        inner["dimensions"] = [Dimension(table=counted, column="hut_id", label="hut")]
    else:
        inner["dimensions"] = [
            _classes(c, counted, ask, feats),
            *([Dimension(table=counted, column="hut_id", label="hut")] if c.chance(0.6) else []),
        ]
    again = Measure(
        table="over", aggregation=c.pick(["avg", "max", "count", "sum"]), column="m0", label="n"
    )
    by = [Dimension(table="over", column="d0", label="class")] if how == "classes" else []
    query = InnerQuery(**inner, **_period(c, counted, 0.4))
    return {"over": query, "measures": [again], "dimensions": by if c.chance(0.7) else []}


def _snapshot_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    if c.chance(0.5):
        feats.add("things.snapshot.counted")
        spec = _asked_in(c, KEPT, lambda: _asks(c, feats), feats)
        if c.chance(0.4):
            start = c.pick([date.fromisoformat(r[0]) for r in w.rows[KEPT]] or DAYS[:1])
            on = ColumnRef(table=KEPT, column="base_dt")
            spec["period"] = Period(start=start, end=start, column=on)
        return spec
    counted = _counted(c)
    how = c.pick(["newest", "states", "its day", "its month"])
    feats.add(f"things.snapshot.{how}")

    def ask() -> ConditionTree:
        limit = {"op": c.pick([">=", ">", "<", "="]), "value": float(c.pick([1, 2, 5]))}
        most = RowsHaving(aggregation=c.pick(["max", "min"]), column="qty", **limit)
        said: dict[str, Any] = {"having": most, "within": "ever"}
        if how == "newest":
            return _asks(c, feats, KEPT)
        if how != "states":
            of = c.pick([ColumnRef(table=HUTS, column="built_on")])
            grain = "day" if how == "its day" else "month"
            said = {"date": "base_dt", "grain": grain, "after": c.int(0, 1), "of": of}
            said |= {"within": "question"}
            if how == "its month" and c.chance(0.7):
                said |= {"having": most}  # else a state may be added up over its days: refused
        return _asks(c, feats, KEPT, **said)

    return _asked_in(c, counted, ask, feats) | _period(c, counted, 0.3)


def _left_case(c: Chooser, w: World, feats: set[str]) -> dict[str, Any]:
    """Where no plan is of it: a range of days, the conditions of another table's rows, a number
    chosen by it, every one of a list, and a question of an inner one's rows."""
    how = c.pick(LEFT_AT)
    feats.add(f"things.left.{how}")
    asks = _asks(c, feats, STAYS)
    count = Measure(table=CHORES, aggregation="count", label="n")
    if how == "days":
        of = ColumnRef(table=HUTS, column="built_on")
        days = {"date": "slept_on", "of": of, "start_days": 0, "end_days": 7}
        ranged = _asks(c, feats, STAYS, **days, within="question")
        return {"measures": [count], "filters": [ConditionTree(any_of=[ranged, _own(c, CHORES)])]}
    if how == "elsewhere":
        kept = ConditionTree(any_of=[asks, _own(c, STAYS)])
        there = RowsIn(table=STAYS, subject=HUTS, within="ever", kept=[kept])
        return {"measures": [count], "rows_in": [there]}
    if how == "case":
        half = Case(
            branches=[CaseBranch(when=asks, then=Expression(number=2.0))],
            otherwise=Expression(number=1.0),
        )
        cost = Expression(column=ColumnRef(table=CHORES, column="cost"))
        made = Expression(op="*", left=cost, right=Expression(case=half))
        return {"measures": [Measure(table=CHORES, aggregation="sum", expression=made, label="n")]}
    if how == "every":
        sides = Dimension(table=HUTS, column="hut_id", label="hut", fill=True)
        kept = ConditionTree(any_of=[asks, _own(c, CHORES)])
        only = count.model_copy(update={"filters": [kept]})
        return {"measures": [only], "dimensions": [sides]}
    inner = InnerQuery(
        measures=[count], dimensions=[Dimension(table=CHORES, column="hut_id", label="hut")]
    )
    again = Measure(table="over", aggregation="avg", column="m0", label="n", filters=[asks])
    return {"over": inner, "measures": [again]}


_CASES = {
    "either": _either_case,
    "classes": _classes_case,
    "own": _own_case,
    "bucket": _bucket_case,
    "anew": _anew_case,
    "whose": _whose_case,
    "each": _each_case,
    "ranked": _ranked_case,
    "along": _along_case,
    "before": _before_case,
    "overall": _overall_case,
    "across": _across_case,
    "gap": _gap_case,
    "stepped": _stepped_case,
    "over": _over_case,
    "snapshot": _snapshot_case,
    "left": _left_case,
}


# Of the cases that may read the stays by another date than the one they were slept on, how often
# the world has it.
_TWO_DATES = {"bucket": 0.4, "anew": 0.4, "gap": 1.0, "stepped": 1.0}


def things_question(c: Chooser, case: str) -> Example:
    two = c.chance(_TWO_DATES.get(case, 0.0))
    # A helper of a chore of another day is met by no partition of one: mostly asked of one table.
    second = case == "whose" and c.chance(0.6)
    one_table = case == "whose" and not second and c.chance(0.8)
    w = things_world(c, second=second, two_dates=two, one_table=one_table)
    feats = set(w.features) | {f"things.case.{case}"}
    spec = QuerySpec(answerable=True, **_CASES[case](c, w, feats))
    return Example(w, spec, feats)


def things_draws(n: int, seed: int = 0):
    """`n` draws of each case (THINGS_CASES), seeded apart from the other grammars'."""
    for place, case in enumerate(THINGS_CASES):
        for i in range(n):
            at = (seed * 1_000_003 + i) * len(THINGS_CASES) + place
            yield at, case, things_question(RandomChooser(at), case)


# ======================================================================================
# What a document's definitions ask of them, held
# ======================================================================================

TOLD_CASES = ("condition", "classes", "one_class", "figures")
SAID_DAYS = ("ever", "question", "anew")


def _held(id_: str, term: str, **parts: Any) -> HeldDefinition:
    said = {"id": f"doc:{id_ * 8}", "term": term, "words": term, "whole": True}
    return HeldDefinition(**said, **parts)


def told_question(c: Chooser, case: str) -> tuple[Example, dict[str, HeldDefinition]]:
    """A question by a definition of what each hut has elsewhere, and what is held."""
    w, days = things_world(c), c.pick(SAID_DAYS)
    feats = set(w.features) | {f"told.case.{case}", f"told.days.{days}"}

    def ask() -> ConditionTree:
        table = c.pick([STAYS, STAYS, CHORES])
        if days != "anew":
            return _asks(c, feats, table, within=days)
        return _asks(c, feats, table, **_in_a_bucket(c, table, feats) | {"within": "question"})

    counted = c.pick([STAYS, STAYS, CHORES] if days == "anew" else [HUTS, STAYS, STAYS, CHORES])
    figure = _figure(c, counted)
    spec: dict[str, Any] = {"measures": [figure], "dimensions": _by(c, counted, 0.3)}
    dated = c.pick(["period", "period", "calendar"])
    if c.chance(0.15 if days == "anew" else 0.4):
        dated = None  # one told anew is then of no month told
    if dated == "calendar" and counted != HUTS:
        spec["dimensions"] = [_calendar(c, counted, feats)]
    elif dated is not None:
        spec |= _period(c, counted, 1.0)
    said: dict[str, Any] = {}
    if days == "question" and (spec.get("period") or dated == "calendar") and c.chance(0.85):
        said["within"] = c.pick(["question", "ever"])
        feats.add(f"told.within.{said['within']}")
    if case == "classes" or case == "one_class":
        labels = _classes(c, HUTS, ask, feats).labels
        scale = _held("b", "mood", kind="classes", table=HUTS, labels=labels)
        each = each_class(scale, number_places(w.snapshot))
        held = {d.id: d for d in (scale, *each)}
        if case == "classes" or not each:
            by = Dimension(table=counted, label="mood", definition=scale.id, **said)
            spec["dimensions"] = [*spec["dimensions"], by]
            return Example(w, QuerySpec(answerable=True, **spec), feats), held
        of = c.pick(each).id
    elif case == "figures":
        kept = [_several(c, STAYS, ask, feats)]
        figures = [
            _figure(c, STAYS, "of them", adds=True).model_copy(update={"filters": kept}),
            _figure(c, STAYS, "all of them", adds=True),
            Measure(label="half full", derive=Derived(op="ratio", of=0, other=1)),
        ]
        d = _held("c", "half full", kind="measures", table=STAYS, measures=figures)
        spec["measures"] = [Measure(definition=d.id, label="half full")]
        spec["dimensions"] = [x for x in spec["dimensions"] if x.table in (STAYS, HUTS)]
        if "period" in spec:
            spec |= _period(c, STAYS, 1.0)
        return Example(w, QuerySpec(answerable=True, **spec), feats), {d.id: d}
    else:
        d = _held(
            "a", "lively", kind="condition", table=HUTS, condition=_several(c, HUTS, ask, feats)
        )
        held, of = {d.id: d}, d.id
    reference: Any = ConditionTree(definition=of, **said)
    how = c.pick(["alone", "none_of", "any_of", "own"])
    feats.add(f"told.in.{how}")
    if how in ("none_of", "any_of"):
        reference = ConditionTree(**{how: [reference, _beside(c, counted)][: c.int(1, 2)]})
    if how == "own":
        only = figure.model_copy(update={"filters": [reference], "label": "of them"})
        spec["measures"] = [figure, only]
    else:
        spec["filters"] = [reference]
    return Example(w, QuerySpec(answerable=True, **spec), feats), held


def told_draws(n: int, seed: int = 0):
    """`n` draws of each case of a definition held (TOLD_CASES), and what is held."""
    for place, case in enumerate(TOLD_CASES):
        for i in range(n):
            at = (seed * 1_000_003 + i) * len(TOLD_CASES) + place
            yield at, case, *told_question(RandomChooser(at), case)
