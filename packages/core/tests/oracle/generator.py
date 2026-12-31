"""A grammar of synthetic knowledge, rows and specs (query-compiler.md).

One grammar, two ways to draw from it: a seeded `random.Random` for the survey (fast,
reproducible) and Hypothesis `draw` for search and shrinking. Options are listed
simplest first, so Hypothesis shrinks toward the plain case.

The world: players (the subject, a dimension with a verified key), their purchases (an
event table whose day is a DATE, a TIMESTAMP, text iso or compact, or a text partition),
logins, a daily snapshot of players (its key with or without its day) and servers (a
composite key). Mixed in: rule columns (own and inherited through the player), orphan
child rows, NULL keys, nullable codes, a second date column.
"""

import random
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from itertools import product, zip_longest
from typing import Any, TypeVar, cast

from core.analysis.interpret import Filter
from core.knowledge.days import clock_column
from core.knowledge.model import (
    CodeSet,
    ColumnKnowledge,
    FamilyPartition,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    PartitionLag,
    RowIdentity,
    SameRows,
    SharedAxis,
    TableKnowledge,
    ValueDynamics,
)
from core.query.firewall import DataScope, visible
from core.query.plan.same_rows import reads
from core.query.spec import (
    CONDITION_DEPTH,
    CONDITION_NODES,
    Applied,
    Between,
    Case,
    CaseBranch,
    ColumnRef,
    ColumnsCompared,
    Condition,
    ConditionTree,
    DatePoint,
    Derived,
    Dimension,
    During,
    ElapsedTime,
    Expression,
    FigureFormula,
    Funnel,
    Gap,
    GivenColumn,
    GivenIn,
    InnerQuery,
    LabelBranch,
    Labels,
    Mapped,
    MappedNumber,
    Measure,
    MeasureCompare,
    Moment,
    NumbersCompared,
    OneRow,
    OrderKey,
    Overall,
    Period,
    QuerySpec,
    RecordSource,
    Rounded,
    RowOrder,
    RowsFigure,
    RowsHaving,
    RowsIn,
    Sort,
    Stated,
    Step,
    Top,
    TopPerGroup,
    TopShare,
    Unlisted,
    Window,
)
from oracle.interpreter import TODAY

T = TypeVar("T")


class Chooser:
    def pick(self, options: Sequence[T]) -> T:
        raise NotImplementedError

    def chance(self, p: float) -> bool:
        raise NotImplementedError

    def int(self, lo: int, hi: int) -> int:
        raise NotImplementedError

    def subset(self, options: Sequence[T], lo: int, hi: int) -> list[T]:
        n = self.int(lo, min(hi, len(options)))
        pool = list(options)
        out = []
        for _ in range(n):
            out.append(pool.pop(self.int(0, len(pool) - 1)))
        return out


class RandomChooser(Chooser):
    def __init__(self, seed: int):
        self.r = random.Random(seed)

    def pick(self, options):
        return options[self.r.randrange(len(options))]

    def chance(self, p):
        return self.r.random() < p

    def int(self, lo, hi):
        return self.r.randint(lo, hi)


class DrawChooser(Chooser):
    def __init__(self, draw):
        from hypothesis import strategies as st

        self.draw, self.st = draw, st

    def pick(self, options):
        return self.draw(self.st.sampled_from(list(options)))

    def chance(self, p):
        return self.draw(self.st.booleans())

    def int(self, lo, hi):
        return self.draw(self.st.integers(lo, hi))


# ======================================================================================
# The world
# ======================================================================================

DB = "o"
PLAYERS, PAY, LOGINS, DAILY, SERVERS = "o.players", "o.pay", "o.logins", "o.daily", "o.servers"
MEMBERS = "o.members"  # a daily snapshot with no parent: its own subject (D8 rows_in.own)

DAYS = [
    date(2026, 7, 1),
    date(2026, 7, 2),
    date(2026, 7, 5),  # a Sunday
    date(2026, 7, 6),  # a Monday
    date(2026, 6, 30),
    date(2026, 7, 15),
    date(2026, 7, 31),
    date(2026, 8, 1),
    date(2026, 6, 28),
    date(2026, 8, 3),
    date(2026, 5, 20),
    date(2025, 12, 31),
]
PERIODS = [
    (date(2026, 7, 1), date(2026, 7, 31)),
    (date(2026, 7, 1), date(2026, 8, 31)),
    (date(2026, 6, 29), date(2026, 7, 12)),  # two whole weeks
    (date(2026, 7, 2), date(2026, 7, 15)),  # cut buckets
    (date(2026, 6, 1), date(2026, 8, 31)),
    (date(2026, 7, 5), date(2026, 7, 5)),
    (date(2026, 1, 1), date(2026, 12, 31)),
    (date(2025, 12, 1), date(2026, 7, 31)),
    (date(2026, 8, 1), date(2026, 8, 31)),
]
PLAYER_IDS = ["p1", "p2", "p3", "p4", "p5"]


@dataclass
class World:
    snapshot: KnowledgeSnapshot
    rows: dict[str, list[tuple]]
    features: set[str] = field(default_factory=set)
    pay_time: str = "date"  # date | timestamp | iso | compact | partition
    pay_day_column: str = "paid_on"
    second_date: bool = False
    pay_rule: bool = False
    player_rule: bool = False
    snapshot_key_dropped: bool = False
    composite: bool = False


def _col(name, type_, role, **extra) -> ColumnKnowledge:
    return ColumnKnowledge(name=name, type=type_, role=role, **extra)


def _table(id_, columns, role="event", **extra) -> TableKnowledge:
    database, name = id_.split(".")
    return TableKnowledge(
        id=id_, source_id="s", database=database, name=name, role=role, columns=columns, **extra
    )


def _join(child, parent, pairs, inner_safe) -> JoinKnowledge:
    return JoinKnowledge(
        id=f"{child}->{parent}",
        child_table=child,
        parent_table=parent,
        pairs=list(pairs),
        cardinality="N:1",
        inner_safe=inner_safe,
    )


def _text_day(d: date, form: str) -> str:
    return d.strftime("%Y%m%d") if form == "compact" else d.isoformat()


def world(c: Chooser) -> World:
    pay_time = c.pick(["date", "iso", "compact", "partition", "timestamp"])
    second_date = c.chance(0.25)
    pay_rule = c.chance(0.35)
    player_rule = c.chance(0.35)
    key_dropped = c.chance(0.4)
    composite = c.chance(0.2)
    orphans = c.chance(0.4)
    null_keys = c.chance(0.35)
    features = {f"pay_time.{pay_time}"}
    for flag, name in [
        (second_date, "two_dates"),
        (pay_rule, "rule"),
        (player_rule, "inherited_rule"),
        (key_dropped, "snapshot_key_dropped"),
        (composite, "composite_key"),
        (orphans, "orphans"),
        (null_keys, "null_keys"),
    ]:
        if flag:
            features.add(name)

    # Players: the subject.
    n_players = c.int(0, 5)
    player_rows = []
    for pid in PLAYER_IDS[:n_players]:
        player_rows.append(
            (
                pid,
                c.pick(["KR", "JP", None]),
                c.pick(["N", "Y", None]) if player_rule else "N",
                c.pick(DAYS),
            )
        )
    players = _table(
        PLAYERS,
        [
            _col("player_id", "string", "identifier"),
            _col("country", "string", "code"),
            _col("test_yn", "string", "code", excludes_rows_when="Y" if player_rule else None),
            _col("signup_on", "date", "time"),
        ],
        role="dimension",
        key_columns=["player_id"],
        key_verified=True,
        # Known in every other world, drawing nothing more: a period on the day they signed up
        # is of the days this table's data holds too (D54, D6).
        newest_date=max(r[3] for r in player_rows).isoformat() if n_players % 2 else None,
        earliest_date=min(r[3] for r in player_rows).isoformat() if n_players % 2 else None,
    )
    if n_players % 2:
        features.add("players_covered")

    ids = (
        PLAYER_IDS[: max(n_players, 1)]
        + (["p9"] if orphans else [])
        + ([None] if null_keys else [])
    )

    # Purchases.
    time_type = {"date": "date", "timestamp": "timestamp"}.get(pay_time, "string")
    pay_columns = [
        _col("paid_on", time_type, "time", partition_key=pay_time == "partition"),
        _col("player_id", "string", "identifier"),
        _col("platform", "string", "code"),
        _col("status", "string", "code", excludes_rows_when="REFUND" if pay_rule else None),
        _col("amt", "double", "measure"),
    ]
    if second_date:
        pay_columns.append(_col("shipped_on", "date", "time"))
    if composite:
        pay_columns += [_col("server_id", "string", "code"), _col("region", "string", "code")]
    pay_rows = []
    for _ in range(c.int(0, 14)):
        d = c.pick(DAYS)
        if pay_time == "date":
            when: Any = d
        elif pay_time == "timestamp":
            when = datetime(d.year, d.month, d.day, c.pick([0, 9, 23]), c.pick([0, 30]))
        else:
            when = _text_day(d, "compact" if pay_time == "compact" else "iso")
        row = [
            when,
            c.pick(ids),
            c.pick(["aos", "ios", None]),
            c.pick(["PAID", "REFUND", None]) if pay_rule else c.pick(["PAID", None]),
            c.pick([1.0, 2.0, 5.0, 10.0, None]),
        ]
        if second_date:
            row.append(d + timedelta(days=c.pick([0, 1, 3, 20])))
        if composite:
            row += [c.pick(["s1", "s2"]), c.pick(["kr", "jp"])]
        pay_rows.append(tuple(row))
    pay_extra: dict[str, Any] = {}
    if pay_time == "partition":
        newest = max((day_of(r[0]) for r in pay_rows), default=DAYS[0])
        pay_extra = {
            "temporal_partition_keys": ["paid_on"],
            "latest_partition": {"paid_on": newest.isoformat()},
        }
        if pay_rows and len(pay_rows) % 2 == 0:
            # The first partition known (every other world, drawing nothing more).
            first = min(day_of(r[0]) for r in pay_rows)
            pay_extra["earliest_partition"] = {"paid_on": first.isoformat()}
            features.add("first_partition")
        # The second date's lag behind its partition, measured as the analysis does
        # (analysis/lag.py) over every partition: no generated row lies outside it.
        lags = [(r[5] - day_of(r[0])).days for r in pay_rows if second_date]
        if lags:
            days = sorted({day_of(r[0]).isoformat() for r in pay_rows})
            pay_extra["partition_lag"] = {
                "shipped_on": PartitionLag(
                    min_days=min(lags),
                    max_days=max(lags),
                    first=days[0],
                    last=days[-1],
                    rows=len(lags),
                )
            }
    pay = _table(PAY, pay_columns, **pay_extra)

    # Logins.
    login_rows = [(c.pick(DAYS), c.pick(ids)) for _ in range(c.int(0, 10))]
    logins = _table(
        LOGINS, [_col("login_on", "date", "time"), _col("player_id", "string", "identifier")]
    )

    # A daily snapshot of players.
    snap_days = sorted(c.subset(DAYS[:10], 1, 4))
    daily_rows = []
    for d in snap_days:
        for pid in c.subset(PLAYER_IDS[: max(n_players, 1)] + (["p9"] if orphans else []), 0, 4):
            daily_rows.append((d.isoformat(), pid, c.pick(["VIP", "STD", None]), c.pick([1, 2, 5])))
    daily = _table(
        DAILY,
        [
            _col("base_dt", "string", "time", partition_key=True),
            _col("player_id", "string", "identifier"),
            _col("grade", "string", "code"),
            _col("level", "bigint", "measure"),
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": snap_days[-1].isoformat()},
        earliest_partition=(
            {"base_dt": min(r[0] for r in daily_rows)}
            if daily_rows and len(daily_rows) % 2 == 0
            else {}
        ),
        key_columns=["player_id"] if key_dropped else ["base_dt", "player_id"],
        key_verified=True,
    )

    if daily.earliest_partition:
        features.add("first_partition")
    tables = [players, pay, logins, daily]
    joins = [
        _join(PAY, PLAYERS, [("player_id", "player_id")], not orphans and not null_keys),
        _join(LOGINS, PLAYERS, [("player_id", "player_id")], not orphans and not null_keys),
        _join(DAILY, PLAYERS, [("player_id", "player_id")], not orphans),
    ]
    rows = {
        PLAYERS: player_rows,
        PAY: pay_rows,
        LOGINS: login_rows,
        DAILY: daily_rows,
    }
    if composite:
        servers = _table(
            SERVERS,
            [
                _col("server_id", "string", "identifier"),
                _col("region", "string", "identifier"),
                _col("server_nm", "string", "attribute"),
            ],
            role="dimension",
            key_columns=["server_id", "region"],
            key_verified=True,
        )
        tables.append(servers)
        pairs = [("s1", "kr"), ("s1", "jp"), ("s2", "kr")]
        rows[SERVERS] = [(s, r, c.pick(["alpha", "beta"])) for s, r in c.subset(pairs, 1, 3)]
        joins.append(_join(PAY, SERVERS, [("server_id", "server_id"), ("region", "region")], False))

    metrics = [
        MetricKnowledge(
            id="o.pay.revenue",
            name="revenue",
            label="매출",
            table=PAY,
            aggregation="sum",
            target_column="amt",
            time_column="paid_on",
        ),
        MetricKnowledge(
            id="o.pay.payers",
            name="payers",
            label="결제자",
            table=PAY,
            aggregation="count_distinct",
            target_column="player_id",
            time_column="paid_on",
        ),
        MetricKnowledge(
            id="o.pay.paid",
            name="paid",
            label="결제 매출",
            table=PAY,
            aggregation="sum",
            target_column="amt",
            time_column="paid_on",
            filters=[Filter(column="platform", op="=", value="aos")],
        ),
        MetricKnowledge(
            id="o.logins.logins",
            name="logins",
            label="접속",
            table=LOGINS,
            aggregation="count",
            target_column=None,
            time_column="login_on",
        ),
        MetricKnowledge(
            id="o.logins.dau",
            name="dau",
            label="접속자",
            table=LOGINS,
            aggregation="count_distinct",
            target_column="player_id",
            time_column="login_on",
        ),
    ]
    if second_date:
        metrics.append(
            MetricKnowledge(
                id="o.pay.shipped",
                name="shipped",
                label="출고",
                table=PAY,
                aggregation="count",
                target_column=None,
                time_column="shipped_on",
            )
        )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=tables,
        joins=joins,
        code_domains=[],
        concepts=[],
        metrics=metrics,
    )
    w = World(
        snapshot,
        rows,
        features,
        pay_time=pay_time,
        second_date=second_date,
        pay_rule=pay_rule,
        player_rule=player_rule,
        snapshot_key_dropped=key_dropped,
        composite=composite,
    )
    return _with_members(c, w)


def day_of(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)
    if len(text) == 8:
        return date(int(text[:4]), int(text[4:6]), int(text[6:]))
    return date.fromisoformat(text[:10])


# ======================================================================================
# Specs
# ======================================================================================


@dataclass
class Example:
    world: World
    spec: QuerySpec
    features: set[str]


# These draws are separate from the older numbered grammar, as ranged_example is:
# adding ratio coverage must not change the meaning of a recorded survey seed.
RATIO = "o.ratio"
RATIO_SCOPES = (None, "all_rows", "defined_rows")
RATIO_NUMERATORS = ("sum", "count_gt", "count_eq", "count_in")
RATIO_DENOMINATORS = ("rows", "distinct_entity", "distinct_row")
RATIO_CASES = tuple(
    product(RATIO_SCOPES, RATIO_NUMERATORS, RATIO_DENOMINATORS, (False, True), (False, True))
)
RATIO_UNSUPPORTED = (
    "no_measured_value",
    "no_denominator",
    "non_count_denominator",
    "different_table",
    "different_time",
)


def ratio_example(
    c: Chooser,
    *,
    scope="random",
    numerator=None,
    denominator=None,
    identity=None,
    whole=None,
) -> Example:
    """A nullable measure divided by a population, with randomized rows and definitions.

    Every group includes a NULL-only entity, repeated entities and values on both sides
    of the drawn comparison. A row key and a per-row identity are different notions:
    the former counts physical rows; the latter substitutes a second identifier for a
    placeholder. The ratio may inherit divide_by or name it in the QuerySpec, and a
    comparison may be registered or local to the measure.
    """
    scope = c.pick(RATIO_SCOPES) if scope == "random" else scope
    numerator = numerator or c.pick(RATIO_NUMERATORS)
    denominator = denominator or c.pick(RATIO_DENOMINATORS)
    identity = c.chance(0.5) if identity is None else identity
    whole = c.chance(0.5) if whole is None else whole
    grouped, inherited, local_filter = c.chance(0.5), c.chance(0.5), c.chance(0.5)
    threshold = c.int(1, 9)
    marker = c.pick(["~", "-"])
    numeric_type = c.pick(["bigint", "double"])
    table = _table(
        RATIO,
        [
            _col("row_id", "string", "identifier"),
            _col("account_ref", "string", "identifier"),
            _col("alt_ref", "string", "identifier"),
            _col("amount", numeric_type, "measure"),
            _col("segment", "string", "code"),
        ],
        key_columns=["row_id"],
        key_verified=True,
        row_identities=(
            [RowIdentity(column="account_ref", marker=marker, instead="alt_ref")]
            if identity
            else []
        ),
    )
    rows = []
    for group in ("a", "b") if grouped else ("all",):
        values = [
            ("repeat", None, threshold),
            ("repeat", None, threshold + 2),
            ("other", None, threshold - 2),
            ("null_only", None, None),
            (None, None, None),
        ]
        if identity:
            # The replacement text can equal a plain identifier without naming the
            # same subject. A missing replacement does not become one shared entity.
            values += [
                (marker, "repeat", threshold + 1),
                (marker, "alt_null_only", None),
                (marker, None, threshold),
            ]
        for _ in range(c.int(0, 8)):
            values.append(
                (
                    c.pick(["repeat", "other", "extra", None, *([marker] if identity else [])]),
                    c.pick(["repeat", "extra", None]),
                    c.pick([None, 0, -threshold, threshold, c.int(-9, 20)]),
                )
            )
        for account, alternative, amount in values:
            rows.append((f"r{len(rows)}", account, alternative, amount, group))
    rows = c.subset(rows, len(rows), len(rows))
    below = MetricKnowledge(
        id=f"{RATIO}.population",
        name="population",
        label="all events" if whole else "population",
        # Its definition read as every row's (MetricKnowledge.denominator_scope).
        denominator_scope="all_rows" if whole else None,
        table=RATIO,
        aggregation="count" if denominator == "rows" else "count_distinct",
        target_column={
            "rows": None,
            "distinct_entity": "account_ref",
            "distinct_row": "row_id",
        }[denominator],
        time_column=None,
    )
    filters = []
    if numerator != "sum":
        op = {"count_gt": ">", "count_eq": "=", "count_in": "in"}[numerator]
        value = [str(threshold), str(threshold + 2)] if op == "in" else str(threshold)
        filters = [Filter(column="amount", op=op, value=value)]
    above = MetricKnowledge(
        id=f"{RATIO}.numerator",
        name="numerator",
        label="measured numerator",
        table=RATIO,
        aggregation="sum" if numerator == "sum" else "count",
        target_column="amount" if numerator == "sum" else None,
        time_column=None,
        filters=[] if local_filter else filters,
        divide_by=below.id if inherited else None,
    )
    measure = Measure(
        metric=above.id,
        label="ratio",
        divide_by=None if inherited else below.id,
        denominator_scope=scope,
        filters=(
            [Condition(table=RATIO, column=f.column, op=f.op, value=f.value) for f in filters]
            if local_filter
            else []
        ),
    )
    features = {
        "measure.divide_by",
        f"ratio.scope.{scope or 'automatic'}",
        f"ratio.numerator.{numerator}",
        f"ratio.denominator.{denominator}",
        "ratio.whole" if whole else "ratio.implicit",
        "ratio.inherited" if inherited else "ratio.spec_divide_by",
        "ratio.local_filter" if local_filter else "ratio.registered_filter",
        f"ratio.number.{numeric_type}",
        "ratio.nulls",
        "ratio.repeated_entities",
    }
    if identity:
        features.add("ratio.row_identity")
    if grouped:
        features.add("ratio.grouped")
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=[table],
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[above, below],
    )
    spec = QuerySpec(
        answerable=True,
        measures=[measure],
        dimensions=[Dimension(table=RATIO, column="segment", label="segment")] if grouped else [],
    )
    return Example(World(snapshot, {RATIO: rows}, features), spec, features)


def ratio_draws(n: int, seed: int = 0) -> Iterator[tuple[int, Example]]:
    """Balanced scope, numerator, population, identity and definition coverage.

    One complete pass covers every combination; each pass/seed draws fresh data,
    comparison thresholds, grouping and the location of the ratio/filter declarations.
    """
    for i in range(n):
        at = seed * 1_000_003 + i
        scope, numerator, denominator, identity, whole = RATIO_CASES[i % len(RATIO_CASES)]
        yield (
            at,
            ratio_example(
                RandomChooser(at),
                scope=scope,
                numerator=numerator,
                denominator=denominator,
                identity=identity,
                whole=whole,
            ),
        )


def ratio_of_a_sum_draws(n: int, seed: int = 0) -> Iterator[tuple[int, Example]]:
    """What was left over of what was carried: a ratio as ratio_draws draws it, divided by the sum
    of another number of each row, which now and then it does not hold either."""
    cases = [*product(RATIO_SCOPES, RATIO_NUMERATORS, (False, True))]
    for i in range(n):
        at, (scope, numerator, whole) = seed * 1_000_003 + i, cases[i % len(cases)]
        c = RandomChooser(at)
        ex = ratio_example(
            c, scope=scope, numerator=numerator, denominator="rows", identity=False, whole=whole
        )
        w, (above, below) = ex.world, ex.world.snapshot.metrics
        [table] = w.snapshot.tables
        carried = _col("carried", c.pick(["bigint", "double"]), "measure")
        table = table.model_copy(update={"columns": [*table.columns, carried]})
        below = below.model_copy(update={"aggregation": "sum", "target_column": "carried"})
        snapshot = w.snapshot.model_copy(update={"tables": [table], "metrics": [above, below]})
        rows = [(*r, c.pick([None, 0, 1, 2, 5, 40])) for r in w.rows[RATIO]]
        features = ex.features - {"ratio.denominator.rows"} | {"ratio.denominator.sum"}
        yield at, Example(World(snapshot, {RATIO: rows}, features), ex.spec, features)


def unsupported_ratio_example(c: Chooser, kind: str) -> Example:
    """Well-formed declarations whose explicit population is not supported."""
    if kind not in RATIO_UNSUPPORTED:
        raise ValueError(kind)
    ex = ratio_example(c, scope="defined_rows", numerator="sum", denominator="rows")
    above, below = ex.world.snapshot.metrics
    measure = ex.spec.measures[0]
    if kind == "no_measured_value":
        above = above.model_copy(update={"aggregation": "count", "target_column": None})
    elif kind == "no_denominator":
        above = above.model_copy(update={"divide_by": None})
        measure = measure.model_copy(update={"divide_by": None})
    elif kind == "non_count_denominator":
        below = below.model_copy(update={"aggregation": "max", "target_column": "amount"})
    elif kind == "different_table":
        table = ex.world.snapshot.tables[0].model_copy(
            update={"id": "o.other_ratio", "name": "other_ratio"}
        )
        ex.world.snapshot = ex.world.snapshot.model_copy(
            update={"tables": [*ex.world.snapshot.tables, table]}
        )
        ex.world.rows[table.id] = list(ex.world.rows[RATIO])
        below = below.model_copy(update={"table": table.id})
        # No cross-table breakdown: isolate the unsupported population.
        ex.spec = ex.spec.model_copy(update={"dimensions": []})
    else:
        table = ex.world.snapshot.tables[0]
        table = table.model_copy(
            update={
                "columns": [
                    *table.columns,
                    _col("first_on", "date", "time"),
                    _col("second_on", "date", "time"),
                ]
            }
        )
        ex.world.snapshot = ex.world.snapshot.model_copy(update={"tables": [table]})
        ex.world.rows[RATIO] = [(*row, c.pick(DAYS), c.pick(DAYS)) for row in ex.world.rows[RATIO]]
        above = above.model_copy(update={"time_column": "first_on"})
        below = below.model_copy(update={"time_column": "second_on"})
    ex.world.snapshot = ex.world.snapshot.model_copy(update={"metrics": [above, below]})
    ex.spec = ex.spec.model_copy(update={"measures": [measure]})
    ex.features.add(f"ratio.unsupported.{kind}")
    return ex


ROLE_KINDS = ("both", "filters", "mixed", "two_hops", "window")
ROUTES, LOCATIONS, REGIONS = "o.routes", "o.locations", "o.regions"
ORIGIN, DESTINATION, REGION = "routes.origin", "routes.destination", "locations.region"


def role_example(c: Chooser, kind: str | None = None) -> Example:
    """Two roles of the same parent, sometimes continuing through another shared join."""
    kind = kind or c.pick(ROLE_KINDS)
    if kind not in ROLE_KINDS:
        raise ValueError(kind)
    routes = _table(
        ROUTES,
        [
            _col("id", "string", "identifier"),
            _col("origin", "string", "identifier"),
            _col("destination", "string", "identifier"),
            _col("amount", "bigint", "measure"),
        ],
        key_columns=["id"],
        key_verified=True,
    )
    locations = _table(
        LOCATIONS,
        [
            _col("id", "string", "identifier"),
            _col("name", "string", "attribute"),
            # The source lists its codes: a condition on one is on a value there is.
            _col("region", "string", "identifier", value_labels={"r1": {"meaning": "one"}}),
            _col("opens_on", "date", "time"),
        ],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
    )
    regions = _table(
        REGIONS,
        [_col("id", "string", "identifier"), _col("name", "string", "attribute")],
        role="dimension",
        key_columns=["id"],
        key_verified=True,
    )
    joins = [
        _join(ROUTES, LOCATIONS, [(column, "id")], False).model_copy(
            update={"id": ident, "coverage": coverage, "parent_unique": True}
        )
        for column, ident, coverage in (
            ("origin", ORIGIN, 0.9993),
            ("destination", DESTINATION, 0.9991),
        )
    ]
    joins.append(
        _join(LOCATIONS, REGIONS, [("region", "id")], True).model_copy(update={"id": REGION})
    )
    routes_rows = [
        (f"r{i}", origin, destination, c.int(1, 20))
        for i, (origin, destination) in enumerate(
            [
                ("a", "b"),
                ("b", "a"),
                ("a", "a"),
                ("missing", "c"),
                (None, "a"),
                *[
                    (c.pick(["a", "b", "c", None]), c.pick(["a", "b", "c", "missing"]))
                    for _ in range(c.int(0, 10))
                ],
            ]
        )
    ]
    rows = {
        ROUTES: routes_rows,
        LOCATIONS: [
            ("a", "north", "r1", date(2026, 7, 1)),
            ("b", "south", "r2", date(2026, 7, 3)),
            ("c", "west", "r1", date(2026, 7, 5)),
        ],
        REGIONS: [("r1", "one"), ("r2", "two")],
    }
    fields: dict[str, Any] = {}
    if kind == "two_hops":
        target, origin_path, destination_path = REGIONS, [ORIGIN, REGION], [DESTINATION, REGION]
    else:
        target, origin_path, destination_path = LOCATIONS, [ORIGIN], [DESTINATION]
    if kind in ("both", "two_hops", "mixed"):
        fields["dimensions"] = [
            Dimension(table=target, column="name", label="origin", via=origin_path),
        ]
        if kind != "mixed":
            fields["dimensions"].append(
                Dimension(table=target, column="name", label="destination", via=destination_path)
            )
    if kind in ("filters", "mixed"):
        fields["filters"] = [
            Condition(table=LOCATIONS, column="name", op="=", value="south", via=[DESTINATION]),
        ]
        if kind == "filters":
            fields["filters"].append(
                Condition(table=LOCATIONS, column="name", op="=", value="north", via=[ORIGIN])
            )
    if kind == "window":
        fields["windows"] = [
            Window(
                column=ColumnRef(table=LOCATIONS, column="opens_on", via=[DESTINATION]),
                anchor=ColumnRef(table=LOCATIONS, column="opens_on", via=[ORIGIN]),
                start_days=0,
                end_days=4,
            )
        ]
    aggregation = c.pick(["sum", "count"])
    spec = QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table=ROUTES,
                aggregation=aggregation,
                column="amount" if aggregation == "sum" else None,
                label="routes",
            )
        ],
        **fields,
    )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=[routes, locations, regions],
        joins=joins,
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    features = {f"role.{kind}", "role.unequal_coverage", "role.orphans", "role.null_keys"}
    return Example(World(snapshot, rows, features), spec, features)


SAME_ROWS_KINDS = ("one", "unread", "changed", "found_since", "in_part")


def same_rows_example(c: Chooser, kind: str | None = None) -> Example:
    """Two roles of one parent (role_example) that take every row to one row of it, each
    reference of the question by either of them or by none named; at times the rows' own
    columns of the two too, the parent's name beside each. `kind`: told so by the
    knowledge ("one"), at times of the codes of one group of a dictionary; by nothing
    ("unread"); told of one of them that reads other columns now ("changed"); told before a
    third was found ("found_since"); told of two that meet the parent's rows of one condition,
    and it no dictionary ("in_part")."""
    kind = kind or c.pick(SAME_ROWS_KINDS)
    if kind not in SAME_ROWS_KINDS:
        raise ValueError(kind)
    ex = role_example(c)
    snapshot, rows = ex.world.snapshot, ex.world.rows
    # The second role by the location's own key as the first, or by its name.
    named = {ident: name for ident, name, *_ in rows[LOCATIONS]}
    by_name = c.chance(0.5)
    rows[ROUTES] = [
        (ident, origin, named.get(origin, origin) if by_name else origin, amount)
        for ident, origin, _, amount in rows[ROUTES]
    ]
    now, other = ("name", "id") if by_name else ("id", "name")
    joins = {j.id: j for j in snapshot.joins}
    joins[DESTINATION] = joins[DESTINATION].model_copy(update={"pairs": [("destination", now)]})
    grouped = kind == "one" and c.chance(0.3)
    if grouped or kind == "in_part":
        under = {"parent_conditions": [("region", "r1")]}
        joins |= {i: joins[i].model_copy(update=under) for i in (ORIGIN, DESTINATION)}
    told = [[ORIGIN], [DESTINATION]]
    read = [reads([joins[i] for i in path]) for path in told]
    if kind == "changed":
        former = joins[DESTINATION].model_copy(update={"pairs": [("destination", other)]})
        read[1] = reads([former])
    if kind == "found_since":
        joins["routes.since"] = joins[ORIGIN].model_copy(
            update={"id": "routes.since", "pairs": [("origin", "name")]}
        )
    fact = SameRows(
        table=ROUTES, other_table=LOCATIONS, paths=told, read=read, rows=len(rows[ROUTES]), met=0
    )
    # What their rows are called, shown beside each of their keys, and beside a column of
    # another table's that names one.
    names = {"names": {"id": "name"}} if c.chance(0.7) else {}
    shown = {
        ROUTES: {},
        LOCATIONS: names | ({"role": "dictionary"} if grouped else {}),
        REGIONS: names,
    }
    ex.world.snapshot = snapshot.model_copy(
        update={
            "tables": [t.model_copy(update=shown[t.id]) for t in snapshot.tables],
            "joins": c.subset(list(joins.values()), len(joins), len(joins)),
            "same_rows": [] if kind == "unread" else [fact],
        }
    )
    written: list[list[str]] = []

    def by_either(ref):
        onward = ref.via[1:]
        written.append(c.pick([[], [ORIGIN, *onward], [DESTINATION, *onward]]))
        return ref.model_copy(update={"via": written[-1]})

    windows = [
        w.model_copy(update={"column": by_either(w.column), "anchor": by_either(w.anchor)})
        for w in ex.spec.windows
    ]
    # Of one location now: two names of it would be no row's.
    filters = [
        f.model_copy(update={"op": "!=", "value": "west"} if at else {})
        for at, f in enumerate(ex.spec.filters)
    ]
    own = [
        Dimension(table=ROUTES, column=column, label=f"own {column}")
        for column in c.subset(["origin", "destination"], 0, 2)
    ]
    ex.spec = ex.spec.model_copy(
        update={
            "dimensions": [*own, *(by_either(d) for d in ex.spec.dimensions)],
            "filters": [by_either(f) for f in filters],
            "windows": windows,
        }
    )
    ex.features |= {f"same_rows.{kind}", f"same_rows.{'named' if all(written) else 'unnamed'}"}
    ex.features |= {f"same_rows.own.{d.column}" for d in own}
    return ex


def rostered_role_example(c: Chooser) -> Example:
    """Every one of the things a breakdown is by (definition table roster.every), reached by
    either of two relationships that are one (path.same_rows): each reference of the question,
    the breakdowns, those beside them and the conditions, by either of the two or by none
    named, over the rows or over what an inner query made of them. Places no route goes to and
    regions of no place are there to be shown."""
    ex = same_rows_example(c, "one")
    rows = ex.world.rows
    rows[LOCATIONS] = [
        *rows[LOCATIONS],
        *(
            (f"d{i}", f"lone {i}", c.pick(["r1", "r2", "r3", None]), date(2026, 7, 6 + i))
            for i in range(c.int(1, 3))
        ),
    ]
    rows[REGIONS] = [*rows[REGIONS], ("r3", "three"), ("r4", "four")]
    feats = {"roster.every", "same_rows.one"}
    written: list[list[str]] = []

    def by_either(ref):
        if ref.table == ROUTES:
            return ref
        onward = [REGION] if ref.table == REGIONS else []
        written.append(c.pick([[], [ORIGIN, *onward], [DESTINATION, *onward]]))
        return ref.model_copy(update={"via": written[-1]})

    def by(table: str, column: str) -> Dimension:
        return Dimension(table=table, column=column, label=f"{table.split('.')[1]} {column}")

    dims = [
        by_either(d)
        for d in c.pick(
            [
                # By what a column of the counted rows holds, its name beside it, most of all.
                *[[by(ROUTES, "origin")], [by(ROUTES, "destination")]] * 4,
                [by(LOCATIONS, "id")],
                [by(LOCATIONS, "name")],
                [by(LOCATIONS, "region")],
                [by(REGIONS, "name")],
                [by(LOCATIONS, "id"), by(LOCATIONS, "name")],
                [by(LOCATIONS, "name"), by(LOCATIONS, "opens_on")],
                [by(LOCATIONS, "name"), by(REGIONS, "name")],
                [by(ROUTES, "origin"), by(LOCATIONS, "name")],
                [by(ROUTES, "destination"), by(LOCATIONS, "name")],
                [by(ROUTES, "destination"), by(LOCATIONS, "region")],
                [by(ROUTES, "origin"), by(ROUTES, "destination")],
                # Of the counted rows themselves, or of what a column of theirs holds.
                [by(ROUTES, "id"), by(LOCATIONS, "name")],
                [by(ROUTES, "amount"), by(LOCATIONS, "name")],
            ]
        )
    ]
    filled = c.pick([{0}, {0}, set(range(len(dims)))])
    dims = [
        d.model_copy(update={"fill": i in filled and d.column != "opens_on"})
        for i, d in enumerate(dims)
    ]

    def place(column: str) -> str:
        return c.pick(["north", "south", "west"] if column == "name" else ["a", "b", "c"])

    met = {j.id: j.pairs[0][1] for j in ex.world.snapshot.joins}
    conditions = [
        Condition(table=LOCATIONS, column="region", op=c.pick(["=", "!="]), value="r1"),
        Condition(table=LOCATIONS, column="name", op=c.pick(["=", "!="]), value=place("name")),
        Condition(table=LOCATIONS, column="region", op="is not null"),
        Condition(table=REGIONS, column="name", op=c.pick(["=", "!="]), value="one"),
        Condition(table=ROUTES, column="origin", op="!=", value=place("id")),
        Condition(
            table=ROUTES, column="destination", op=c.pick(["=", "!="]),
            value=place(met[DESTINATION]),
        ),
        Condition(table=ROUTES, column="amount", op=">", value=str(c.int(1, 20))),
    ]  # fmt: skip
    # Two values of one place would be asked of no row (spec.contradiction).
    filters: list[Any] = [
        by_either(f.model_copy(update={"op": "!="}) if at and f.op == "=" else f)
        for at, f in enumerate(c.subset(conditions, 0, 2))
    ]
    over = c.chance(0.2)
    if len(filters) == 2 and not over and c.chance(0.3):
        filters = [ConditionTree(**{c.pick(["any_of", "all_of", "none_of"]): filters})]
        feats.add("roster.role.tree")
    aggregation = c.pick(["sum", "count", "avg"])
    measures = [
        Measure(
            table=ROUTES,
            aggregation=aggregation,
            column=None if aggregation == "count" else "amount",
            label="routes",
        )
    ]
    feats.add(f"roster.role.{'.'.join(f'{d.table}.{d.column}' for d in dims)}")
    feats.add(f"roster.role.{'named' if all(written) else 'unnamed'}")
    spec: dict[str, Any] = {}
    if over:
        # The figures of each amount first, then over them by the same things.
        feats.add("roster.role.over")
        spec["over"] = InnerQuery(
            measures=measures,
            dimensions=[
                *(d.model_copy(update={"fill": False}) for d in dims), by(ROUTES, "amount"),
            ],
            filters=filters,
        )  # fmt: skip
        dims = [
            Dimension(table="over", column=f"d{i}", label=d.label, fill=d.fill)
            for i, d in enumerate(dims)
        ]
        measures = [Measure(table="over", aggregation="count", label="n")]
        filters = []
    ex.spec = QuerySpec(
        answerable=True, measures=measures, dimensions=dims, filters=filters, **spec
    )
    ex.features = feats
    return ex


TIED_ROWS_KINDS = (
    "one", "named", "other_column", "unread", "unmet", "untold", "third", "two_named",
)  # fmt: skip
VISITS = "o.visits"
PLACE, SPOT, STOP = "visits.place", "visits.spot", "routes.stop"


def tied_rows_example(c: Chooser, kind: str | None = None) -> Example:
    """Rows elsewhere (rows_in) of a location that a table's rows name twice, by its own key
    (definition table rows_in.tie): the routes by their origin and their destination, and at
    times the visits too, each asked of the other's or of the locations'; of the rows counted,
    of a figure, as a breakdown, under an outer question or beside another table's figure.
    `kind`: every one of them read to reach one row ("one"); the question names one, by which
    rows that came since are of another location than by the other ("named"); the second is by
    the location's name, not its key ("other_column"). Refused: nothing read ("unread"), read
    with a row that found no location ("unmet"), asked by who may see a part of the data and is
    not told whether each did ("untold"), a third not read to be one with them ("third"), two
    named ("two_named")."""
    kind = kind or c.pick(TIED_ROWS_KINDS)
    if kind not in TIED_ROWS_KINDS:
        raise ValueError(kind)
    ex = role_example(c, "both")
    snapshot, rows = ex.world.snapshot, ex.world.rows
    rows[LOCATIONS] += [
        ("d", "east", "r2", date(2026, 7, 6)),
        ("e", "far", c.pick(["r1", None]), date(2026, 7, 8)),
    ]
    called = {ident: name for ident, name, *_ in rows[LOCATIONS]}
    second = called.get if kind == "other_column" else lambda place: place
    went = [c.pick("abcd") for _ in range(c.int(4, 12))]
    rows[ROUTES] = [
        (f"r{i}", place, second(place), c.int(1, 20), c.pick("abcde"))
        for i, place in enumerate(went)
    ]
    if kind == "unmet":
        lost = [("lost", "missing", c.pick(["missing", "gone", None]), 7, "a")]
        rows[ROUTES] += c.pick([lost, [("lost", None, "gone", 7, "b")]])
    met = sum(origin in called for _, origin, *_ in rows[ROUTES])
    visited = [c.pick("abce") for _ in range(c.int(2, 9))]
    rows[VISITS] = [(f"v{i}", place, place, c.int(1, 9)) for i, place in enumerate(visited)]
    joins = {j.id: j for j in snapshot.joins}
    if kind == "other_column":
        joins[DESTINATION] = joins[DESTINATION].model_copy(
            update={"pairs": [("destination", "name")]}
        )

    def beside(ident: str, table: str, column: str) -> JoinKnowledge:
        joined = _join(table, LOCATIONS, [(column, "id")], True)
        return joined.model_copy(update={"id": ident, "coverage": 1.0, "parent_unique": True})

    joins[PLACE] = beside(PLACE, VISITS, "place")
    twice = c.chance(0.5)
    if twice:
        joins[SPOT] = beside(SPOT, VISITS, "spot")
    if kind == "third":
        joins[STOP] = beside(STOP, ROUTES, "stop")

    def fact(table: str, first: str, other: str, held: int) -> SameRows:
        read = [reads([joins[i]]) for i in (first, other)]
        paths = [[first], [other]]
        return SameRows(
            table=table, other_table=LOCATIONS, paths=paths, read=read,
            rows=len(rows[table]), met=held,
        )  # fmt: skip

    facts = [] if kind == "unread" else [fact(ROUTES, ORIGIN, DESTINATION, met)]
    if twice:
        facts.append(fact(VISITS, PLACE, SPOT, len(rows[VISITS])))
    if kind == "named":
        # Rows since, whose two are of two locations, of none or of one there is not.
        there = ["a", "b", "c", "e", "missing", None]
        rows[ROUTES] += [
            (f"s{i}", c.pick(there), c.pick(there), c.int(1, 20), "a") for i in range(c.int(1, 5))
        ]
    role, another = c.subset([ORIGIN, DESTINATION], 2, 2)
    feats = {f"rows_in.tied.{kind}", *({"rows_in.tied.both_sides"} if twice else ())}
    # A reference names one of the two, or none where they are of one row.
    either = [[], [role]] if kind in ("one", "other_column", "unmet", "untold") else [[role]]

    def of_place(table: str, column: str, target: str, label: str) -> Dimension:
        way = c.pick({ROUTES: either, VISITS: [[], [PLACE]], LOCATIONS: [[]]}[table])
        onward = [REGION] if way and target == REGIONS else []
        return Dimension(table=target, column=column, label=label, via=[*way, *onward])

    def kept(way: str) -> Condition:
        return Condition(table=LOCATIONS, column="name", op="!=", value="west", via=[way])

    def breakdown(table: str) -> Dimension:
        column, target = c.pick([("name", LOCATIONS), ("region", LOCATIONS), ("name", REGIONS)])
        return of_place(table, column, target, "where")

    def elsewhere(table: str) -> RowsIn:
        number = {ROUTES: "amount", VISITS: "minutes"}[table]
        having = None
        if c.chance(0.5):
            how = c.pick(["count", "sum", "max", "count_distinct"])
            having = RowsHaving(
                aggregation=how,
                column=None if how == "count" else number,
                op=c.pick([">=", "<", "=", "!="]),
                value=c.int(1, 3) if how.startswith("count") else c.int(3, 20),
            )
        some = Condition(table=table, column=number, op=c.pick([">", "<="]), value=str(c.int(2, 8)))
        return RowsIn(
            table=table,
            present=c.chance(0.6),
            filters=[some] if c.chance(0.4) else [],
            having=having,
            subject=LOCATIONS if c.chance(0.3) else None,
            within=c.pick(["question", "ever"]),
        )

    # The routes alone name one of the two, and a figure of theirs beside another's.
    names = kind in ("named", "two_named")
    counted = ROUTES if names else c.pick([ROUTES, ROUTES, LOCATIONS, VISITS])
    number = {ROUTES: "amount", VISITS: "minutes"}
    other = VISITS if counted == ROUTES else ROUTES

    def figure(table: str) -> Measure:
        how = c.pick(["count", "sum"]) if table in number else "count"
        column = number[table] if how == "sum" else None
        return Measure(table=table, aggregation=how, column=column, label=f"of {table}")

    use = c.pick(["rows", "rows", "measure", "breakdown", "over", "two_tables"])
    if use == "two_tables" and (counted == LOCATIONS or kind == "two_named"):
        use = "rows"
    feats |= {f"rows_in.tied.{use}", f"rows_in.tied.of.{counted.split('.')[1]}"}
    asked = elsewhere(other)
    dims = [breakdown(counted)] if kind == "two_named" or c.chance(0.6) else []
    filters: list[Any] = []
    if counted == ROUTES and (names or c.chance(0.3)):
        filters = [kept(another if kind == "two_named" else role)]
    spec: dict[str, Any] = {"measures": [figure(counted)], "dimensions": dims, "filters": filters}
    if use == "rows":
        spec["rows_in"] = [asked]
    elif use == "measure":
        one = figure(counted).model_copy(update={"rows_in": [asked], "label": "of those"})
        spec["measures"].append(one)
    elif use == "breakdown":
        split = asked.model_copy(update={"present": True})
        spec["dimensions"] = [
            *dims, Dimension(table=counted, column="", label="with or without", rows_in=split),
        ]  # fmt: skip
    elif use == "over":
        by = {ROUTES: "amount", LOCATIONS: "region", VISITS: "minutes"}[counted]
        inner = [*dims, Dimension(table=counted, column=by, label="each")]
        spec = {
            "over": InnerQuery(
                measures=spec["measures"], dimensions=inner, filters=filters, rows_in=[asked]
            ),
            "measures": [Measure(table="over", aggregation="count", label="n")],
        }
    else:
        # The figures of the routes and of the visits, by the location both name, each of its
        # own rows elsewhere.
        both = [figure(t).model_copy(update={"rows_in": [r]}) for t, r in (
            (ROUTES, elsewhere(VISITS)), (VISITS, elsewhere(ROUTES)),
        )]  # fmt: skip
        if filters:
            both[0] = both[0].model_copy(update={"filters": filters})
        spec = {"measures": both, "dimensions": []}
        if kind in ("one", "other_column") and c.chance(0.5):
            spec["dimensions"] = [Dimension(table=LOCATIONS, column="name", label="where")]
    tables = [
        t if t.id != ROUTES else t.model_copy(
            update={"columns": [*t.columns, _col("stop", "string", "identifier")]}
        )
        for t in snapshot.tables
    ]  # fmt: skip
    visits = _table(
        VISITS,
        [
            _col("id", "string", "identifier"),
            _col("place", "string", "identifier"),
            _col("spot", "string", "identifier"),
            _col("minutes", "bigint", "measure"),
        ],
        key_columns=["id"],
        key_verified=True,
    )
    ex.world.snapshot = snapshot.model_copy(
        update={
            "tables": [*tables, visits],
            "joins": c.subset(list(joins.values()), len(joins), len(joins)),
            "same_rows": facts,
        }
    )
    if kind == "untold":
        theirs = frozenset(t.id for t in ex.world.snapshot.tables)
        ex.world.snapshot = visible(ex.world.snapshot, DataScope(tables=theirs))
    ex.spec = QuerySpec(answerable=True, **spec)
    ex.features = feats
    return ex


APART_KINDS = ("rows_in.range", "rows_in.having", "during", "between", "window", "funnel")
NUMBER = "player_no"


def apart_example(
    c: Chooser, kind: str | None = None, apart: bool | None = None, alike: bool = False
) -> Example:
    """Rows elsewhere, periods, dates picked among another table's rows or a funnel's steps
    (definition tables rows_in.tie, point.pick, funnel.subject), drawn as their own kind is, the
    players known by a number too:
    their column each table names them by is drawn, and one's number is never another's id.
    `apart`: of the tables a figure counts and reads elsewhere, one names them by each;
    else both by the number, which ties them as their key would. `alike`: the number is the id,
    and the analysis measured the tables' columns to hold the same values, which ties them too."""
    kind = kind or c.pick(APART_KINDS)
    apart = c.chance(0.5) if apart is None else apart
    if kind == "rows_in.range":
        ex = ranged_example(c)
    elif kind == "rows_in.having":
        ex = population_example(c)
    elif kind == "during":
        ex = during_example(c)
    elif kind == "funnel":
        ex = _two_table_funnel(c)
    else:
        ex = shaped_example(c, kind)
    w = ex.world
    told = ex.spec.model_dump_json()
    naming = [j.child_table for j in w.snapshot.joins if j.parent_table == PLAYERS]
    used = [t for t in naming if f'"{t}"' in told]
    changed = set(naming)
    if apart:
        changed = {c.pick(used)} if used else set()
    players = w.snapshot.table(PLAYERS)
    numbered = players.model_copy(
        update={"columns": [*players.columns, _col(NUMBER, "string", "identifier")]}
    )
    number = "{}" if alike else "no {}"
    w.rows[PLAYERS] = [(*r, number.format(r[0])) for r in w.rows[PLAYERS]]
    for t in changed:
        at = [column.name for column in w.snapshot.table(t).columns].index("player_id")
        w.rows[t] = [
            tuple(number.format(v) if i == at and v is not None else v for i, v in enumerate(r))
            for r in w.rows[t]
        ]
    joins = [
        j.model_copy(update={"pairs": [("player_id", NUMBER)]})
        if j.parent_table == PLAYERS and j.child_table in changed
        else j
        for j in w.snapshot.joins
    ]
    tables = [numbered if t.id == PLAYERS else t for t in w.snapshot.tables]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables, "joins": joins})
    if alike:
        pairs = [(a, b) for i, a in enumerate(naming) for b in naming[i + 1 :]]
        same = [_same_values(*(p if c.chance(0.5) else p[::-1])) for p in pairs]
        w.snapshot = w.snapshot.model_copy(update={"shared_domains": same})
    ex.features = {*ex.features, f"tie.{'apart' if apart else 'number'}.{kind}"}
    return ex


def _same_values(table: str, other: str) -> SharedAxis:
    """Two tables' columns of the player, measured to hold the same values."""
    return SharedAxis(
        id=f"{table} {other}",
        table=table,
        column="player_id",
        other_table=other,
        other_column="player_id",
        shared=9,
        overlap=1.0,
    )


def _two_table_funnel(c: Chooser) -> Example:
    """A funnel of one table's rows with a step of the other's of the same player."""
    w = world(c)
    feats = set(w.features) | {"funnel.two_tables"}
    table = c.pick([PAY, LOGINS])
    other = LOGINS if table == PAY else PAY
    asked = _funnel(c, w, feats, table)
    assert asked.funnel is not None
    steps = list(asked.funnel.steps)
    at = c.int(0, len(steps))
    steps.insert(at, Step(label="there", table=other, time=_time_column(w, other)))
    funnel = asked.funnel.model_copy(update={"steps": steps})
    return Example(w, asked.model_copy(update={"funnel": funnel}), feats)


def _cond(c: Chooser, table: str, column: str, kind: str) -> Condition:
    """A row condition on a column: its op drawn over the whole §2.3 table."""
    if kind == "number":
        op = c.pick([">", "=", "!=", ">=", "<", "<=", "between", "is null", "is not null"])
        if op == "between":
            return Condition(table=table, column=column, op=op, value=["2", "5"])
        return Condition(table=table, column=column, op=op, value=c.pick(["2", "5"]))
    values = {
        "platform": ["aos", "ios"],
        "status": ["PAID", "REFUND"],
        "country": ["KR", "JP"],
        "grade": ["VIP", "STD"],
        "test_yn": ["N", "Y"],
    }.get(column, ["a", "b"])
    op = c.pick(["=", "!=", "in", "not in", "like", "not like", "is null", "is not null"])
    if op in ("in", "not in"):
        return Condition(table=table, column=column, op=op, value=c.subset(values, 0, 2))
    if op in ("like", "not like"):
        return Condition(table=table, column=column, op=op, value=values[0][0] + "%")
    if op in ("is null", "is not null"):
        return Condition(table=table, column=column, op=op, value="")
    if c.chance(0.15):
        return Condition(table=table, column=column, op=op, value=list(values))
    return Condition(table=table, column=column, op=op, value=c.pick(values))


def _conditions_for(w: World, table: str) -> list[tuple[str, str, str]]:
    """(table, column, kind) a row of `table` can be conditioned on (own or parent)."""
    own = {
        PAY: [(PAY, "platform", "code"), (PAY, "status", "code"), (PAY, "amt", "number")],
        LOGINS: [],
        DAILY: [(DAILY, "grade", "code"), (DAILY, "level", "number")],
        MEMBERS: [(MEMBERS, "active", "number")],
    }[table]
    if table == MEMBERS:
        return own  # no parent to be conditioned by
    return [*own, (PLAYERS, "country", "code"), (PLAYERS, "test_yn", "code")]


def _time_column(w: World, table: str) -> str:
    return {PAY: "paid_on", LOGINS: "login_on", DAILY: "base_dt", MEMBERS: "base_dt"}[table]


def _measure(c: Chooser, w: World, table: str, feats: set[str], *, allow_rows_in=True) -> Measure:
    label = f"m{c.int(0, 999)}"
    if table == PAY and c.chance(0.4):
        options = ["o.pay.revenue", "o.pay.payers", "o.pay.paid"]
        if w.second_date:
            options.append("o.pay.shipped")
        metric = c.pick(options)
        feats.add("measure.metric")
        m = Measure(metric=metric, label=label)
    elif table == LOGINS and c.chance(0.4):
        m = Measure(metric=c.pick(["o.logins.logins", "o.logins.dau"]), label=label)
        feats.add("measure.metric")
    else:
        agg = c.pick(["sum", "count", "count_distinct", "avg", "min", "max"])
        column = {
            PAY: {
                "sum": "amt",
                "avg": "amt",
                "min": "amt",
                "max": "amt",
                "count_distinct": "player_id",
            },
            LOGINS: {"count_distinct": "player_id"},
            DAILY: {
                "sum": "level",
                "avg": "level",
                "min": "level",
                "max": "level",
                "count_distinct": "player_id",
            },
            MEMBERS: {"sum": "active", "max": "active", "count_distinct": "member_id"},
        }[table].get(agg)
        if column is None and agg != "count":
            agg, column = "count", None
        if agg == "count" and table == PAY and c.chance(0.3):
            column = "amt"
        m = Measure(table=table, aggregation=agg, column=column, label=label)
        feats.add(f"agg.{agg}")
    if c.chance(0.2):
        t, col, kind = c.pick(_conditions_for(w, table))
        m = m.model_copy(update={"filters": [_cond(c, t, col, kind)]})
        feats.add("measure.filters")
    if allow_rows_in and c.chance(0.12):
        m = m.model_copy(update={"rows_in": [_rows_in(c, w, table, feats)]})
        feats.add("measure.rows_in")
    return m


def _rows_in(c: Chooser, w: World, counted: str, feats: set[str]) -> RowsIn:
    if counted == MEMBERS:
        # Its own rows, of a later period or (asking nothing) none: no other table shares
        # its subject.
        dated = c.chance(0.85)
        feats.add("rows_in.own_subject")
        return RowsIn(
            table=MEMBERS,
            present=c.chance(0.7),
            **(
                {
                    "date": "base_dt",
                    "of": ColumnRef(table=MEMBERS, column="base_dt"),
                    "grain": c.pick(["month", "week", "day"]),
                }
                if dated
                else {}
            ),
        )
    other = c.pick([t for t in (PAY, LOGINS, DAILY)])
    ri = RowsIn(table=other, present=c.chance(0.6), within=c.pick(["question", "ever"]))
    if c.chance(0.3):
        t, col, kind = c.pick(_conditions_for(w, other))
        ri = ri.model_copy(update={"filters": [_cond(c, t, col, kind)]})
        feats.add("rows_in.filters")
    if other == counted and counted == LOGINS and c.chance(0.4):
        ri = RowsIn(
            table=LOGINS,
            date="login_on",
            of=ColumnRef(table=LOGINS, column="login_on"),
            grain=c.pick(["month", "week", "day"]),
            after=1,
            present=c.chance(0.7),
        )
        feats.add("rows_in.next_period")
    feats.add("rows_in.has" if ri.present else "rows_in.lacks")
    feats.add(f"rows_in.within.{ri.within}")
    if other == DAILY:
        feats.add("rows_in.snapshot")
    return ri


def _dimension(c: Chooser, w: World, table: str, feats: set[str], *, across: bool) -> Dimension:
    kinds = ["time", "parent", "own"]
    if across:
        kinds = ["time", "parent"]
    if table == LOGINS:
        kinds = [k for k in kinds if k != "own"]
    if table == MEMBERS:
        kinds = [k for k in kinds if k != "parent"]
    kind = c.pick([*kinds, "time"])
    if kind == "time":
        grain = c.pick(["month", "day", "week", "year"])
        column = _time_column(w, table)
        if table == PAY and w.second_date and c.chance(0.4):
            column = "shipped_on"
            feats.add("dimension.second_date")
        feats.add(f"grain.{grain}")
        return Dimension(table=table, column=column, label=f"t_{grain}", time_grain=grain)
    if kind == "parent":
        if c.chance(0.25):
            feats.add("dimension.parent_bucket")
            return Dimension(table=PLAYERS, column="signup_on", label="가입월", time_grain="month")
        if table == PAY and w.composite and c.chance(0.5):
            feats.add("dimension.composite")
            return Dimension(table=SERVERS, column="server_nm", label="서버")
        feats.add("dimension.parent")
        return Dimension(table=PLAYERS, column="country", label="국가")
    feats.add("dimension.own")
    column = {PAY: c.pick(["platform", "status"]), DAILY: "grade", MEMBERS: "active"}[table]
    return Dimension(table=table, column=column, label=column)


def _period(c: Chooser, w: World, table: str, feats: set[str]) -> Period:
    start, end = c.pick(PERIODS)
    p = Period(start=start, end=end)
    if c.chance(0.15):
        feats.add("period.column")
        choice = c.pick(["own", "second", "second", "not_time", "other_table"])
        if choice == "own" or (choice == "second" and not w.second_date):
            ref = ColumnRef(table=table, column=_time_column(w, table))
        elif choice == "second":
            ref = ColumnRef(table=PAY, column="shipped_on")
            feats.add("period.column.second_date")
        elif choice == "not_time":
            ref = ColumnRef(table=table, column="member_id" if table == MEMBERS else "player_id")
            feats.add("period.column.invalid")
        else:
            # Of the player each purchase or login belongs to (D54); a day's state has none.
            ref = ColumnRef(table=PLAYERS, column="signup_on")
            belongs = table in (PAY, LOGINS)
            feats.add("period.column.parent" if belongs else "period.column.invalid")
        p = p.model_copy(update={"column": ref})
    return p


def _derived(c: Chooser, n_base: int, n_dims: int, feats: set[str]) -> Measure:
    op = c.pick(
        [
            "share",
            "previous",
            "moving_average",
            "running_total",
            "change_rate",
            "difference",
            "ratio",
            "sum",
        ]
    )
    of = c.int(0, n_base - 1)
    d = Derived(op=op, of=of)
    if op in ("difference", "ratio", "sum") or (op == "change_rate" and c.chance(0.3)):
        if n_base < 2:
            op = "share"
            d = Derived(op="share", of=of)
        else:
            d = d.model_copy(update={"other": (of + 1) % n_base})
    if op == "share" and n_dims >= 2 and c.chance(0.5):
        d = d.model_copy(update={"within": c.int(0, n_dims - 1)})
        feats.add("share.within")
    if op == "moving_average":
        d = d.model_copy(update={"periods": c.pick([2, 3])})
    feats.add(f"derive.{d.op}")
    return Measure(label=f"d_{d.op}", derive=d)


def example(c: Chooser, w: World | None = None) -> Example:
    w = w or world(c)
    feats = set(w.features)
    shape = c.pick(
        ["single", "single", "single", "snapshot", "members", "across", "gap", "funnel", "lookback"]
    )
    feats.add(f"shape.{shape}")
    if shape == "lookback":
        return Example(w, _lookback(c, w, feats), feats)
    if shape == "funnel":
        return Example(w, _funnel(c, w, feats), feats)
    if shape == "gap":
        return Example(w, _gap(c, w, feats), feats)
    if shape == "across" and w.second_date and c.chance(0.4):
        return Example(w, _across_dates(c, w, feats), feats)
    if shape == "across":
        tables = [PAY, LOGINS] if c.chance(0.7) else [PAY, DAILY]
    elif shape == "snapshot":
        tables = [DAILY]
        feats.add("snapshot")
    elif shape == "members":
        tables = [MEMBERS]
        feats.add("snapshot")
    else:
        tables = [c.pick([PAY, PAY, LOGINS])]
    if DAILY in tables:
        feats.add("snapshot")
    measures = [_measure(c, w, tables[0], feats)]
    if len(tables) > 1:
        measures.append(_measure(c, w, tables[1], feats))
    elif c.chance(0.35):
        measures.append(_measure(c, w, tables[0], feats))
    dims: list[Dimension] = []
    for _ in range(c.pick([0, 1, 1, 1, 2])):
        d = _dimension(c, w, c.pick(tables), feats, across=len(tables) > 1)
        if all(
            (d.table, d.column, d.time_grain) != (x.table, x.column, x.time_grain) for x in dims
        ):
            dims.append(d)
    if c.chance(0.08):
        dims.append(
            Dimension(
                table=tables[0],
                column="member_id" if tables[0] == MEMBERS else "player_id",
                label="rows_in",
                rows_in=_rows_in(c, w, tables[0], feats),
            )
        )
        feats.add("dimension.rows_in")
    period = _period(c, w, tables[0], feats) if c.chance(0.65) else None
    if period is not None:
        feats.add("period")
    spec: dict[str, Any] = {}
    if c.chance(0.35):
        spec["filters"] = [
            _cond(c, t, col, kind) for t, col, kind in c.subset(_conditions_for(w, tables[0]), 1, 2)
        ]
        feats.update(f"filter.{f.op}" for f in spec["filters"])
        if any(f.op in ("in", "not in") and f.value == [] for f in spec["filters"]):
            feats.add("filter.empty_list")
    if c.chance(0.15):
        spec["rows_in"] = [_rows_in(c, w, tables[0], feats)]
        feats.add("rows_in")
    n_base = len(measures)
    if c.chance(0.4):
        measures.append(_derived(c, n_base, len(dims), feats))
        if c.chance(0.35):
            # A lookback figure beside a share, a rank or a running total (H3).
            extra = _derived(c, n_base, len(dims), feats)
            if extra.derive != measures[-1].derive:
                measures.append(extra)
    time_dims = [d for d in dims if d.time_grain and d.table in tables]
    if time_dims and len(dims) == 1 and c.chance(0.15):
        dims = [dims[0].model_copy(update={"fill": True})]
        feats.add("dimension.fill")
    if dims and c.chance(0.25):
        spec["top"] = Top(n=c.int(1, 3), lowest=c.chance(0.3))
        feats.add("top")
        if spec["top"].lowest:
            feats.add("top.lowest")
    if dims and c.chance(0.1):
        spec["offset"] = c.int(1, 2)
        feats.add("offset")
    if len(dims) >= 2 and c.chance(0.3):
        spec["top_per_group"] = TopPerGroup(dimension=c.int(0, len(dims) - 1), n=c.int(1, 2))
        feats.add("top_per_group")
    if dims and c.chance(0.08):
        spec["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<="]), value=2.0)]
        feats.add("compare")
    if dims and len(measures) > 1 and c.chance(0.15):
        # Ranked or shown by another figure than the first (definition table order.asked).
        asked = c.int(1, len(measures) - 1)
        if "top" in spec and c.chance(0.5):
            spec["top"] = spec["top"].model_copy(update={"measure": asked})
            feats.add("top.measure")
        else:
            spec["sort"] = Sort(measure=asked, lowest=c.chance(0.3))
            feats.add("sort")
    if dims and c.chance(0.15):
        first = None
        if "top" in spec and c.chance(0.6):
            first = OrderKey(measure=spec["top"].measure, lowest=spec["top"].lowest)
        elif "top_per_group" in spec and c.chance(0.6):
            first = OrderKey(measure=spec["top_per_group"].measure)
        spec["sort"] = _asked(c, len(measures), len(dims), feats, first)
    if dims:
        feats.add("dimensions")
        for d in dims:
            if d.time_grain and d.table in tables:
                feats.add("dimension.time")
    feats.add(f"measures.{len(measures)}")
    q = QuerySpec(answerable=True, measures=measures, dimensions=dims, period=period, **spec)
    return Example(w, q, feats)


def _asked(
    c: Chooser, measures: int, dimensions: int, feats: set[str], first: OrderKey | None = None
) -> Sort:
    """An order by several things (order.asked, D55): a figure or a dimension, then others;
    `first`: the figure a cut ranks by, whose ties the others then break."""

    def key() -> OrderKey:
        if dimensions and c.chance(0.5):
            return OrderKey(dimension=c.int(0, dimensions - 1), descending=c.chance(0.4))
        return OrderKey(measure=c.int(0, measures - 1), lowest=c.chance(0.4))

    head = first or key()
    then = [key() for _ in range(c.int(0 if head.dimension is not None else 1, 2))]
    feats.add("sort.keys")
    return Sort(**head.model_dump(), then=then)


def _lookback(c: Chooser, w: World, feats: set[str]) -> QuerySpec:
    """A period, a time bucket, a figure read back before the period (previous, moving
    average, change rate) beside what must NOT read back: a share, a rank, a per-group
    top (H3)."""
    table = c.pick([PAY, LOGINS, DAILY])
    if table == DAILY:
        feats.add("snapshot")
    feats.add("lookback")
    base = _measure(c, w, table, feats, allow_rows_in=False)
    grain = c.pick(["month", "week", "day"])
    feats.add(f"grain.{grain}")
    dims = [
        Dimension(table=table, column=_time_column(w, table), label=f"t_{grain}", time_grain=grain)
    ]
    feats.update({"dimension.time", "dimensions", "period"})
    other = c.pick(["none", "own", "parent"])
    if other == "own" and table != LOGINS:
        dims.append(_dimension(c, w, table, feats, across=False))
    elif other == "parent":
        dims.append(Dimension(table=PLAYERS, column="country", label="국가"))
        feats.add("dimension.parent")
    op = c.pick(["previous", "moving_average", "change_rate"])
    feats.add(f"derive.{op}")
    back = Measure(
        label=f"d_{op}",
        derive=Derived(op=op, of=0, periods=c.pick([2, 3]) if op == "moving_average" else None),
    )
    measures = [base, back]
    spec: dict[str, Any] = {}
    beside = c.pick(["share", "top", "top_per_group", "share"])
    if beside == "share":
        measures.insert(1, Measure(label="d_share", derive=Derived(op="share", of=0)))
        feats.add("derive.share")
    elif beside == "top":
        spec["top"] = Top(n=c.int(1, 2), lowest=c.chance(0.3))
        feats.add("top")
    elif len(dims) > 1:
        spec["top_per_group"] = TopPerGroup(dimension=1, n=1)
        feats.add("top_per_group")
    start, end = c.pick(PERIODS[:5])
    return QuerySpec(
        answerable=True,
        measures=measures,
        dimensions=dims,
        period=Period(start=start, end=end),
        **spec,
    )


def _across_dates(c: Chooser, w: World, feats: set[str]) -> QuerySpec:
    """Two tables' figures met on time, one of a table with two dates whose period names
    the second (H2: the period's date and the bucket's date must be the same)."""
    feats.update({"shape.across", "period", "period.column", "period.column.second_date"})
    pay = Measure(
        table=PAY,
        aggregation=c.pick(["count", "sum"]),
        column=None,
        label="출고",
    )
    if pay.aggregation == "sum":
        pay = pay.model_copy(update={"column": "amt"})
    other = Measure(metric=c.pick(["o.logins.logins", "o.logins.dau"]), label="접속")
    dims = []
    if c.chance(0.8):
        grain = c.pick(["month", "week", "day"])
        on = c.pick([(LOGINS, "login_on"), (PAY, "shipped_on"), (PAY, "paid_on")])
        dims.append(Dimension(table=on[0], column=on[1], label=f"t_{grain}", time_grain=grain))
        feats.update({"dimension.time", "dimensions", f"grain.{grain}"})
    start, end = c.pick(PERIODS[:5])
    return QuerySpec(
        answerable=True,
        measures=[pay, other],
        dimensions=dims,
        period=Period(start=start, end=end, column=ColumnRef(table=PAY, column="shipped_on")),
    )


def _gap(c: Chooser, w: World, feats: set[str], *, any_time: bool = False) -> QuerySpec:
    """`any_time`: a purchase's timestamp too (the typed draws)."""
    table = PAY if (any_time or w.pay_time != "timestamp") and c.chance(0.7) else LOGINS
    by = _time_column(w, table)
    m = Measure(
        table=table,
        aggregation=c.pick(["avg", "min", "max", "count"]),
        label="간격",
        gap=Gap(by=by, per="player_id", unit=c.pick(["day", "day", "hour"])),
    )
    feats.add("measure.gap")
    dims = []
    if c.chance(0.4):
        dims.append(_dimension(c, w, table, feats, across=False))
    spec: dict[str, Any] = {}
    if c.chance(0.4) and table == PAY:
        t, col, kind = c.pick(_conditions_for(w, table))
        spec["filters"] = [_cond(c, t, col, kind)]
        feats.add(f"filter.{spec['filters'][0].op}")
    if c.chance(0.15):
        spec["rows_in"] = [_rows_in(c, w, table, feats)]
        feats.add("rows_in")
    period = _period(c, w, table, feats) if c.chance(0.7) else None
    if period:
        feats.add("period")
    measures = [m]
    if c.chance(0.3):
        # A figure beside the gaps: the gaps' rows are its rows.
        beside = Measure(table=table, aggregation="count", label="건수")
        if table == PAY and c.chance(0.5):
            beside = Measure(table=PAY, aggregation="sum", column="amt", label="매출")
        if c.chance(0.4):
            t, col, kind = c.pick(_conditions_for(w, table))
            beside = beside.model_copy(update={"filters": [_cond(c, t, col, kind)]})
        measures.insert(c.pick([0, 1]), beside)
        feats.add("gap.beside")
    return QuerySpec(answerable=True, measures=measures, dimensions=dims, period=period, **spec)


def _funnel(c: Chooser, w: World, feats: set[str], table: str | None = None) -> QuerySpec:
    """`table`: the steps' table, drawn when not given."""
    table = table or (c.pick([PAY, LOGINS]) if w.pay_time != "partition" else LOGINS)
    feats.add("funnel")
    steps = []
    options: list[list[Condition]] = [[]]
    if table == PAY:
        options += [
            [Condition(table=PAY, column="platform", op="=", value="aos")],
            [Condition(table=PAY, column="platform", op="=", value="ios")],
            [Condition(table=PAY, column="amt", op=">=", value="5")],
        ]
    for n in range(c.int(2, 4)):
        steps.append(Step(label=f"s{n}", filters=c.pick(options)))
    labels = [tuple((f.column, f.value) for f in s.filters) for s in steps]
    if len(set(labels)) < len(labels):
        feats.add("funnel.repeated_step")
    period = None
    if c.chance(0.6):
        start, end = c.pick(PERIODS)
        period = Period(start=start, end=end)
        feats.add("period")
    return QuerySpec(
        answerable=True,
        funnel=Funnel(table=table, subject="player_id", time=_time_column(w, table), steps=steps),
        period=period,
    )


def examples():
    """The Hypothesis strategy of the same grammar."""
    from hypothesis import strategies as st

    @st.composite
    def draw_example(draw):
        return example(DrawChooser(draw))

    return draw_example()


def ranged_example(c: Chooser, w: World | None = None) -> Example:
    """A question over rows elsewhere within a range of days after the subject's date
    (definition table rows_in.range): on the question, a measure or a breakdown. Drawn apart from
    `example` so that the examples it numbers stay as they were."""
    w = w or world(c)
    feats = set(w.features) | {"rows_in.range"}
    counted = c.pick([PAY, LOGINS, PLAYERS])
    other = c.pick(
        [t for t in (PAY, LOGINS) if t != counted] if counted != PLAYERS else [PAY, LOGINS]
    )
    start = c.pick([0, 0, -3, 1])
    ri = RowsIn(
        table=other,
        date=_time_column(w, other),
        of=ColumnRef(table=PLAYERS, column="signup_on"),
        start_days=start,
        end_days=start + c.pick([1, 7, 30]),
        present=c.chance(0.6),
    )
    if c.chance(0.3):
        t, col, kind = c.pick(_conditions_for(w, other))
        if t == other:
            ri = ri.model_copy(update={"filters": [_cond(c, t, col, kind)]})
    if counted == PLAYERS:
        measure = Measure(table=PLAYERS, aggregation="count", label="대상")
    else:
        measure = _measure(c, w, counted, feats, allow_rows_in=False)
    use = c.pick(["rows", "measure", "breakdown"])
    spec: dict[str, Any] = {"measures": [measure]}
    if use == "rows":
        spec["rows_in"] = [ri]
    elif use == "measure":
        spec["measures"] = [measure, measure.model_copy(update={"rows_in": [ri], "label": "그중"})]
    else:
        spec["dimensions"] = [
            Dimension(
                table=counted,
                column="",
                label="유무",
                rows_in=ri.model_copy(update={"present": True}),
            )
        ]
    if counted != PLAYERS and c.chance(0.4):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    return Example(w, QuerySpec(answerable=True, **spec), feats)


def rostered_example(c: Chooser, w: World | None = None) -> Example:
    """A breakdown asked to show every one of the things it is by (definition table
    roster.every): a key of the counted rows, the table it names, a column of either, one or
    two of them, of one table's figures or two's, or over an inner query. Drawn apart from
    `example` so that the examples it numbers stay as they were."""
    w = w or world(c)
    feats = set(w.features) | {"roster.every"}
    tables = c.pick([[PAY], [PAY], [LOGINS], [DAILY], [PAY, LOGINS]])
    first = tables[0]
    key = Dimension(table=first, column="player_id", label="player")
    named = Dimension(table=PLAYERS, column="player_id", label="player")
    country = Dimension(table=PLAYERS, column="country", label="country")
    options = [[named], [country], [named, country]]
    if len(tables) == 1:
        options += [[key], [key], [key, country]]
    if first == PAY and len(tables) == 1:
        options.append([Dimension(table=PAY, column="platform", label="platform")])
        if w.composite:
            options.append([Dimension(table=SERVERS, column="server_nm", label="server")])
    dims = c.pick(options)
    filled = c.pick(["first", "last", "every"])
    at = {"first": {0}, "last": {len(dims) - 1}, "every": set(range(len(dims)))}[filled]
    dims = [d.model_copy(update={"fill": i in at}) for i, d in enumerate(dims)]
    feats.add(f"roster.{'.'.join(d.column for d in dims)}")
    filters: list[Any] = []
    for t, col, kind in c.subset(_conditions_for(w, first), 0, 2):
        filters.append(_cond(c, t, col, kind))
    if c.chance(0.15):
        keyed = c.pick([first, PLAYERS])
        filters.append(
            Condition(table=keyed, column="player_id", op=c.pick(["is not null", "is null"]))
        )
    period = _period(c, w, first, feats) if c.chance(0.6) else None
    if len(tables) == 1 and c.chance(0.3) and {d.table for d in dims} <= {first, PLAYERS}:
        # Each thing's days (or what it paid on each platform) counted once, then again.
        feats.add("roster.over")
        inner_of = [d.model_copy(update={"fill": False}) for d in dims]
        beside = Dimension(table=first, column=_time_column(w, first), label="when")
        if c.chance(0.4):
            # By the month of the counted rows, or the one each thing's own row says.
            signed = Dimension(table=PLAYERS, column="signup_on", label="when")
            beside = c.pick([beside, signed]).model_copy(update={"time_grain": "month"})
        inner = InnerQuery(
            measures=[_measure(c, w, first, feats, allow_rows_in=False)],
            dimensions=[*inner_of, beside],
            filters=filters,
            period=period,
        )
        outer = [
            Dimension(table="over", column=f"d{i}", label=d.label, fill=d.fill)
            for i, d in enumerate(dims)
        ]
        measures = [Measure(table="over", aggregation="count", label="n")]
        if c.chance(0.5):
            agg = c.pick(["max", "min", "count_distinct"])
            measures.append(Measure(table="over", column="m0", aggregation=agg, label="of"))
        kept: list[Any] = []
        if c.chance(0.3):
            kept.append(Condition(table="over", column="m0", op=">", value="1"))
        if beside.time_grain and c.chance(0.7):
            # Of the counted rows it says which are counted; of the things, which there are.
            month = c.pick(["2026-07-01", "2026-06-01"])
            kept.append(Condition(table="over", column=f"d{len(dims)}", op="=", value=month))
            feats.add(f"roster.over.{beside.table}")
        q = QuerySpec(
            answerable=True, over=inner, measures=measures, dimensions=outer, filters=kept
        )
        return Example(w, q, feats)
    if len(filters) == 2 and c.chance(0.4):
        filters = [ConditionTree(**{c.pick(["any_of", "all_of", "none_of"]): filters})]
        feats.add("roster.tree")
    measures = [_measure(c, w, t, feats) for t in tables]
    if len(tables) == 1 and c.chance(0.4):
        measures.append(_measure(c, w, first, feats))
    n_base = len(measures)
    if c.chance(0.3):
        op = c.pick(["share", "rank", "ratio" if n_base > 1 else "share"])
        how = {"other": 1} if op == "ratio" else {"lowest": c.chance(0.5)} if op == "rank" else {}
        measures.append(Measure(label=f"d_{op}", derive=Derived(op=op, of=0, **how)))
        feats.add(f"derive.{op}")
    spec: dict[str, Any] = {}
    if c.chance(0.15):
        spec["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<="]), value=1.0)]
        feats.add("compare")
    if c.chance(0.2):
        spec["top"] = Top(n=c.int(1, 3), lowest=c.chance(0.5))
        feats.add("top")
    if c.chance(0.1):
        spec["rows_in"] = [_rows_in(c, w, first, feats)]
        feats.add("roster.rows_in")
    q = QuerySpec(
        answerable=True,
        measures=measures,
        dimensions=dims,
        filters=filters,
        period=period,
        **spec,
    )
    return Example(w, q, feats)


def rostered_over_two_example(c: Chooser, w: World | None = None) -> Example:
    """Every one of the things a question over an inner query is by (definition table
    roster.every), where the inner figures are of two tables: each thing's payments and its
    logins counted once, then again by it, by what its own row says, or by both. Drawn apart
    from `rostered_example` so that the examples it numbers stay as they were."""
    w = w or world(c)
    feats = set(w.features) | {"roster.every", "roster.over", "roster.over.two"}
    first = c.pick([PAY, LOGINS])
    tables = [first, LOGINS if first == PAY else PAY]
    keyed = c.pick([PLAYERS, PLAYERS, first])
    inner_of = [
        Dimension(table=keyed, column="player_id", label="player"),
        Dimension(table=PLAYERS, column="country", label="country"),
    ]
    if c.chance(0.3):
        inner_of = inner_of[:1]
    filters: list[Any] = []
    for t, col, kind in c.subset(_conditions_for(w, LOGINS), 0, 2):  # of the player's own row
        filters.append(_cond(c, t, col, kind))
    if len(filters) == 2 and c.chance(0.3):
        filters = [ConditionTree(**{c.pick(["any_of", "all_of", "none_of"]): filters})]
        feats.add("roster.tree")
    period = _period(c, w, first, feats) if c.chance(0.6) else None
    inner = InnerQuery(
        measures=[_measure(c, w, t, feats, allow_rows_in=False) for t in tables],
        dimensions=inner_of,
        filters=filters,
        period=period,
    )
    shown = c.pick([[0], [len(inner_of) - 1], list(range(len(inner_of)))])
    filled = c.pick([[0], [len(shown) - 1], list(range(len(shown)))])
    outer = [
        Dimension(table="over", column=f"d{at}", label=inner_of[at].label, fill=i in filled)
        for i, at in enumerate(shown)
    ]
    feats.add(f"roster.over.two.{'.'.join(inner_of[at].column for at in shown)}")
    measures = [Measure(table="over", aggregation="count", label="n")]
    for i in c.subset([0, 1], 0, 2):
        agg = c.pick(["max", "min", "count_distinct"])
        measures.append(Measure(table="over", column=f"m{i}", aggregation=agg, label=f"of {i}"))
    kept: list[Any] = []
    if c.chance(0.3):
        kept.append(Condition(table="over", column=c.pick(["m0", "m1"]), op=">", value="1"))
    if c.chance(0.2):
        kept.append(Condition(table="over", column="d0", op=c.pick(["is not null", "is null"])))
    q = QuerySpec(answerable=True, over=inner, measures=measures, dimensions=outer, filters=kept)
    return Example(w, q, feats)


def rostered_blank_example(c: Chooser) -> Example:
    """Every one of the things a breakdown is by, the figures of those of no row left empty
    (definition table roster.every): any example of the three before, each breakdown asked for
    every one asking so too, or one of them."""
    ex = c.pick([rostered_example, rostered_over_two_example, rostered_role_example])(c)
    asked = [i for i, d in enumerate(ex.spec.dimensions) if d.fill]
    blank = asked if c.chance(0.5) else [c.pick(asked)]
    dims = [d.model_copy(update={"blank": i in blank}) for i, d in enumerate(ex.spec.dimensions)]
    spec = ex.spec.model_copy(update={"dimensions": dims})
    return Example(ex.world, spec, {*ex.features, "roster.blank"})


def rostered_unlisted_example(c: Chooser) -> Example:
    """Every one of the players a breakdown is by, but those of some countries, which it leaves
    unlisted (definition table roster.unlisted): any example of the first two that is by players,
    over the rows or over an inner query, some left empty too."""

    def of_players(ex: Example) -> bool:
        inner = ex.spec.over
        by = ex.spec.dimensions if inner is None else inner.dimensions
        shown = by if inner is None else [by[int(d.column[1:])] for d in ex.spec.dimensions]
        return {d.column for d in shown} <= {"player_id", "country"}

    ex = c.pick([rostered_example, rostered_over_two_example])(c)
    while not of_players(ex):
        ex = rostered_example(c)
    at = c.pick([i for i, d in enumerate(ex.spec.dimensions) if d.fill])
    left = Unlisted(column="country", values=c.subset(["KR", "JP"], 1, 2))
    blank = c.chance(0.3)
    dims = [
        d.model_copy(update={"unlisted": left if i == at else None, "blank": blank and d.fill})
        for i, d in enumerate(ex.spec.dimensions)
    ]
    spec = ex.spec.model_copy(update={"dimensions": dims})
    return Example(ex.world, spec, {*ex.features, "roster.unlisted"})


# What a subject's rows of each table can come to (definition table rows_in.having): an
# aggregation and its column (None: the rows counted).
HAVING_FIGURES = {
    PAY: [
        ("sum", "amt"),
        ("avg", "amt"),
        ("min", "amt"),
        ("max", "amt"),
        ("count", None),
        ("count", "amt"),
        ("count_distinct", "platform"),
    ],
    LOGINS: [("count", None), ("count_distinct", "login_on")],
    MEMBERS: [("sum", "active"), ("max", "active"), ("min", "active"), ("count", None)],
    DAILY: [
        ("sum", "level"),
        ("avg", "level"),
        ("min", "level"),
        ("max", "level"),
        ("count", None),
        ("count_distinct", "grade"),
    ],
}
HAVING_AGGREGATIONS = ("sum", "count", "count_distinct", "avg", "min", "max")


def _population(
    c: Chooser,
    w: World,
    feats: set[str],
    agg: str | None = None,
    days: str | None = None,
    other: str | None = None,
) -> RowsIn:
    """A rows_in picking a population (definition table rows_in.period, rows_in.having): another
    table's rows of a player (or `other`, a members' snapshot's own rows), read in days of
    their own, kept by a condition on what they come to. `agg`, `days`: the figure's
    aggregation and its period's days asked for."""
    tables = [
        t
        for t in (PAY, LOGINS, DAILY)
        if agg is None or any(a == agg for a, _ in HAVING_FIGURES[t])
    ]
    other = other or c.pick(tables)
    if other in (DAILY, MEMBERS):
        taken = sorted({day_of(r[0]) for r in w.rows[other]}) or DAYS[:1]
        start = end = c.pick(taken) if c.chance(0.85) else c.pick(DAYS)
        if days == "days" or (days is None and c.chance(0.25)):
            start, end = sorted(c.subset(DAYS[:10], 2, 2))
    else:
        start, end = c.pick(PERIODS)
        if days == "day":
            end = start
    period = None
    if days is not None or c.chance(0.85):
        period = Period(start=start, end=end)
        feats.add("rows_in.period")
    having = None
    if agg is not None or c.chance(0.85):
        options = [f for f in HAVING_FIGURES[other] if agg is None or f[0] == agg]
        aggregation, column = c.pick(options)
        having = RowsHaving(
            aggregation=aggregation,  # type: ignore[arg-type]
            column=column,
            op=c.pick([">=", ">", "<", "<=", "=", "!="]),
            value=float(c.pick([1, 2, 3, 5, 10])),
        )
        feats.add(f"rows_in.having.{aggregation}")
    filters = []
    own = [x for x in _conditions_for(w, other) if x[0] == other] if other != LOGINS else []
    if other == MEMBERS:
        feats.add("rows_in.population.own")
    if own and c.chance(0.4):
        t, col, kind = c.pick(own)
        filters = [_cond(c, t, col, kind)]
    return RowsIn(
        table=other, filters=filters, period=period, having=having, present=c.chance(0.75)
    )


def population_example(
    c: Chooser, w: World | None = None, agg: str | None = None, days: str | None = None
) -> Example:
    """A population picked first, then measured elsewhere (definition table rows_in.period,
    rows_in.having): one or two rows_in of their own days and figures, on the question, a
    measure or a breakdown, the figure counted over the question's period or none."""
    w = w or world(c)
    feats = set(w.features) | {"rows_in.population"}
    counted = c.pick([PAY, PAY, LOGINS, PLAYERS, MEMBERS])
    if (
        counted == MEMBERS
        and agg is not None
        and agg not in {a for a, _ in HAVING_FIGURES[MEMBERS]}
    ):
        counted = PAY
    # A members' snapshot is its own subject: its population is of its own rows (D8).
    own = MEMBERS if counted == MEMBERS else None
    picked = [_population(c, w, feats, agg, days, own)]
    if c.chance(0.35):
        picked.append(_population(c, w, feats, other=own))
        feats.add("rows_in.population.two")
    if counted == PLAYERS:
        measure = Measure(table=PLAYERS, aggregation="count", label="대상")
    else:
        measure = _measure(c, w, counted, feats, allow_rows_in=False)
    use = c.pick(["rows", "rows", "measure", "breakdown"])
    spec: dict[str, Any] = {"measures": [measure]}
    if use == "rows":
        spec["rows_in"] = picked
    elif use == "measure":
        spec["measures"] = [
            measure,
            measure.model_copy(update={"rows_in": picked, "label": "그중"}),
        ]
    else:
        spec["dimensions"] = [
            Dimension(
                table=counted,
                column="",
                label="대상",
                rows_in=picked[0].model_copy(update={"present": True}),
            )
        ]
    feats.add(f"rows_in.population.{use}")
    if counted != PLAYERS and c.chance(0.5):
        start, end = c.pick(PERIODS)
        spec["period"] = Period(start=start, end=end)
        feats.add("period")
    return Example(w, QuerySpec(answerable=True, **spec), feats)


def over_example(c: Chooser, w: World | None = None) -> Example:
    """A question over an inner one (definition table over.inner): each subject's figure first, then
    counted again, by another of its breakdowns or not, over a line or not."""
    w = w or world(c)
    feats = set(w.features) | {"over"}
    table = c.pick([PAY, LOGINS])
    if table == PAY:
        inner_measure = c.pick(
            [
                Measure(table=PAY, aggregation="sum", column="amt", label="합"),
                Measure(table=PAY, aggregation="count", label="건수"),
                Measure(table=PAY, aggregation="max", column="amt", label="최대"),
            ]
        )
    else:
        inner_measure = Measure(table=LOGINS, aggregation="count", label="건수")
    dims = [Dimension(table=table, column="player_id", label="대상")]
    if table == PAY and c.chance(0.5):
        dims.append(Dimension(table=PAY, column="platform", label="플랫폼"))
    inner = InnerQuery(measures=[inner_measure], dimensions=dims)
    if c.chance(0.5):
        inner = inner.model_copy(
            update={"period": Period(start=date(2026, 7, 1), end=date(2026, 7, 31))}
        )
    agg = c.pick(["avg", "count", "sum", "max", "min"])
    outer = Measure(
        table="over", aggregation=agg, column=None if agg == "count" else "m0", label="다시"
    )
    spec: dict[str, Any] = {"over": inner, "measures": [outer]}
    if c.chance(0.3):
        # A share of the inner rows: those whose figure is at least k, over all of them
        # (a ratio of two outer counts, the repeat buyers' shape).
        at_least = Condition(table="over", column="m0", op=">=", value=c.pick(["1", "2", "3"]))
        spec["measures"] = [
            Measure(table="over", aggregation="count", label="k 이상", filters=[at_least]),
            Measure(table="over", aggregation="count", label="전체"),
            Measure(label="비율", derive=Derived(op="ratio", of=0, other=1)),
        ]
    if len(dims) > 1 and c.chance(0.6):
        spec["dimensions"] = [Dimension(table="over", column="d1", label="플랫폼")]
    if c.chance(0.3):
        spec["filters"] = [
            Condition(table="over", column="m0", op=">", value=c.pick(["1", "2", "5"]))
        ]
    if spec.get("dimensions") and c.chance(0.3):
        spec["top"] = Top(n=1)
    if c.chance(0.25):
        # An outer column named by its inner position, its table left out or the inner
        # one's written beside it (definition table over.inner): the inner result's all the same.
        written = c.pick([None, table])
        feats.add("over.named")
        spec["measures"] = [m.model_copy(update={"table": written}) for m in spec["measures"]]
        if written is not None and spec.get("dimensions") and c.chance(0.5):
            spec["dimensions"] = [
                d.model_copy(update={"table": written}) for d in spec["dimensions"]
            ]
    asked = QuerySpec(answerable=True, **spec)
    if table == PAY and c.chance(0.15):
        asked = _first_day_trend(c, asked, feats)
    elif table == PAY and c.chance(0.15):
        asked = _share_over(c, asked, feats)
    return Example(w, asked, feats)


# Definition table over.top_share: ranked among all the inner rows, within an outer breakdown, two
# rankings each of its own conditions, or two inner figures of conditions of their own
# (over.population: the rows any of them counts), each ranked by itself.
TOP_SHARE_KINDS = ("all", "each", "own", "figures")
TOP_PERCENTS = [[50], [10, 50], [1, 3, 5, 10], [25, 100], [33.3], [0.5, 50], [100]]


def top_share_example(c: Chooser, w: World | None = None, kind: str | None = None) -> Example:
    """The top percents of an inner query's rows (definition table over.top_share): each player's
    figure first (by platform, by day), then of the top percents by it, the figure itself,
    their number or another inner figure, beside a figure of every row or not."""
    w = w or world(c)
    kind = kind or c.pick(TOP_SHARE_KINDS)
    feats = set(w.features) | {"over", f"top_share.{kind}"}
    table = PAY if kind == "figures" else c.pick([PAY, PAY, LOGINS])
    if kind == "figures":
        column = c.pick(["platform", "status"])
        values = {"platform": ["aos", "ios"], "status": ["PAID", "REFUND"]}[column]
        agg = c.pick(["sum", "count"])
        figures = [
            Measure(
                table=PAY,
                aggregation=agg,
                column="amt" if agg == "sum" else None,
                label=v,
                filters=[Condition(table=PAY, column=column, op="=", value=v)],
            )
            for v in values
        ]
    elif table == PAY:
        figures = [
            c.pick(
                [
                    Measure(table=PAY, aggregation="sum", column="amt", label="합"),
                    Measure(table=PAY, aggregation="count", label="건수"),
                    Measure(table=PAY, aggregation="max", column="amt", label="최대"),
                ]
            )
        ]
        if c.chance(0.4):
            beside = (
                Measure(table=PAY, aggregation="sum", column="amt", label="합 옆")
                if figures[0].aggregation == "count"
                else Measure(table=PAY, aggregation="count", label="건수 옆")
            )
            figures.append(beside)
    else:
        figures = [Measure(table=LOGINS, aggregation="count", label="건수")]
    dims = [Dimension(table=table, column="player_id", label="대상")]
    if table == PAY and (kind != "all" or c.chance(0.3)):
        dims.append(Dimension(table=PAY, column="platform", label="플랫폼"))
    if c.chance(0.3):
        time = _time_column(w, table)
        dims.append(Dimension(table=table, column=time, label="일", time_grain="day"))
        feats.add("top_share.days")
    inner = InnerQuery(measures=figures, dimensions=dims)
    # A calendar of the rows' own buckets beside figures of conditions of their own is not
    # planned (derived: the groups would be the question's rows'): with a period.
    dated = kind == "figures" and "top_share.days" in feats
    if dated or c.chance(0.6):
        start, end = c.pick(PERIODS)
        inner = inner.model_copy(update={"period": Period(start=start, end=end)})
    outer_dims: list[Dimension] = []
    if kind == "each" and len(dims) > 1:
        last = dims[-1]
        outer = Dimension(table="over", column=f"d{len(dims) - 1}", label="기준")
        if last.time_grain and c.chance(0.4):
            # The inner day bucketed by a day again: the day itself.
            outer = outer.model_copy(update={"time_grain": last.time_grain})
            feats.add("top_share.day_again")
        outer_dims = [outer]

    def top(label: str, agg: str, column: str | None, filters=()) -> Measure:
        return Measure(
            table="over",
            aggregation=agg,
            column=column,
            label=label,
            filters=list(filters),
            ranked_by="m0",
        )

    measures = [top("상위 합", c.pick(["sum", "avg", "max", "min"]), "m0")]
    if c.chance(0.5):
        measures.append(top("상위 수", c.pick(["count", "count_distinct"]), "d0"))
    if len(figures) > 1 and c.chance(0.6):
        # Another inner figure of the top rows: which of a tie is in reads it.
        measures.append(top("상위 옆", "sum", "m1"))
        feats.add("top_share.beside")
    if kind == "figures":
        measures = [top("첫 상위", "sum", "m0"), top("둘째 상위", "sum", "m1")]
        measures[1] = measures[1].model_copy(update={"ranked_by": "m1"})
        if c.chance(0.5):
            measures.append(
                top("둘째 상위 수", "count", "d0").model_copy(update={"ranked_by": "m1"})
            )
    if kind == "own" and table == PAY and len(dims) > 1:
        platforms = [Condition(table="over", column="d1", op="=", value=v) for v in ("aos", "ios")]
        measures = [
            top("aos 상위", "sum", "m0", [platforms[0]]),
            top("ios 상위", "sum", "m0", [platforms[1]]),
            top("ios 상위 수", "count", "d0", [platforms[1]]),
        ]
    if c.chance(0.3):
        measures.append(Measure(table="over", aggregation="sum", column="m0", label="전체"))
        if c.chance(0.5):
            last = len(measures) - 1
            measures.append(Measure(label="비율", derive=Derived(op="ratio", of=0, other=last)))
    spec = QuerySpec(
        answerable=True,
        over=inner,
        top_share=TopShare(percents=c.pick(TOP_PERCENTS)),
        measures=measures,
        dimensions=outer_dims,
    )
    if c.chance(0.15):
        spec = spec.model_copy(update={"top": Top(n=1)})
    if c.chance(0.3):
        # A sense of time stated: read on the inner figures (D20, settle.by_sense).
        spec = spec.model_copy(update={"time_sense": "period"})
        feats.add("top_share.sense")
    return Example(w, spec, feats)


def _share_over(c: Chooser, spec: QuerySpec, feats: set[str]) -> QuerySpec:
    """A share over an inner query (definition table D20): each subject's figure by
    platform first, then the outer rows per platform, or the distinct subjects among them,
    as a share of all (within no breakdown) or of their platform's."""
    first = Measure(table=PAY, aggregation="count", label="건수")
    inner = InnerQuery(
        measures=[first],
        dimensions=[
            Dimension(table=PAY, column="player_id", label="대상"),
            Dimension(table=PAY, column="platform", label="플랫폼"),
        ],
        period=spec.over.period if spec.over is not None else None,
    )
    counted = c.pick(
        [
            Measure(table="over", aggregation="count", label="행"),
            # One row each per platform (D20): their distinct subjects add up across it.
            Measure(table="over", aggregation="count_distinct", column="d0", label="대상 수"),
        ]
    )
    dims = [Dimension(table="over", column="d1", label="플랫폼")]
    within = None
    if c.chance(0.5):
        dims.append(Dimension(table="over", column="m0", label="건수"))
        within = 0
    feats.add("over.share")
    return spec.model_copy(
        update={
            "over": inner,
            "dimensions": dims,
            "measures": [
                counted,
                Measure(label="비중", derive=Derived(op="share", of=0, within=within)),
            ],
            "filters": [],
            "top": None,
            "offset": 0,
        }
    )


def _first_day_trend(c: Chooser, spec: QuerySpec, feats: set[str]) -> QuerySpec:
    """New subjects by their first day, added up (definition table D20): the inner
    query's first day of each subject, bucketed by the outer one, counted and their running
    total."""
    inner = spec.over
    assert inner is not None
    first = Measure(table=PAY, aggregation="min", column="paid_on", label="첫날")
    inner = inner.model_copy(
        update={
            "measures": [first],
            "dimensions": [Dimension(table=PAY, column="player_id", label="대상")],
        }
    )
    grain = c.pick(["day", "week", "month"])
    feats.add("over.first_day_trend")
    return spec.model_copy(
        update={
            "over": inner,
            "dimensions": [Dimension(table="over", column="m0", label="첫날", time_grain=grain)],
            "measures": [
                Measure(table="over", aggregation="count", label="새 대상"),
                Measure(label="누적", derive=Derived(op="running_total", of=0)),
            ],
            "filters": [],
            "top": None,
            "offset": 0,
        }
    )


def first_value_over_example(c: Chooser, w: World | None = None) -> Example:
    """Each subject's first (last) value of a text column, then the subjects counted by
    that value (definition table agg.first_last under over.inner): "players by the platform of their
    first payment". Drawn apart, so the numbered examples stay as they were."""
    w = w or world(c)
    feats = set(w.features) | {"over", "shape.first_last_over"}
    picked = Measure(
        table=PAY,
        aggregation=c.pick(["first", "last"]),
        column="platform",
        by="paid_on",
        label="첫 플랫폼",
    )
    inner = InnerQuery(
        measures=[picked], dimensions=[Dimension(table=PAY, column="player_id", label="대상")]
    )
    counted = Measure(table="over", aggregation="count", label="대상 수")
    spec = QuerySpec(
        answerable=True,
        over=inner,
        measures=[counted],
        dimensions=[Dimension(table="over", column="m0", label="첫 플랫폼")],
    )
    return Example(w, spec, feats)


# A first or last value on a day that several have a row of (definition table agg.first_last,
# D49), the daily table's own: each one's (by the player, or their row's), one picked by a
# condition, each one's then added over an inner query, a group nothing measured says is of
# several, and those both refuse: everyone's, a day's or a month's, a grade's or a country's of
# fewer values than there are players, and such a group's under an inner query.
LAST_ROW_KINDS = ("each", "picked", "inner", "unsaid", "shared", "inner_shared")


def last_row_example(c: Chooser, kind: str, w: World | None = None) -> Example:
    """A first or last level of the daily table, by its day. Drawn apart, so the numbered
    examples stay as they were."""
    w = w or world(c)
    feats = set(w.features) | {"shape.first_last", f"last_row.{kind}"}
    # The players' ids listed, and the values fewer of them share; `unsaid`: neither.
    listed = {
        (DAILY, "player_id"): PLAYER_IDS,
        (DAILY, "grade"): ["VIP", "STD"],
        (PLAYERS, "player_id"): PLAYER_IDS,
        (PLAYERS, "country"): ["KR", "JP"],
    }
    tables = []
    for t in w.snapshot.tables:
        columns = [
            x.model_copy(update={"values": list(listed[t.id, x.name])})
            if kind != "unsaid" and (t.id, x.name) in listed
            else x
            for x in t.columns
        ]
        keyed = {"key_columns": ["base_dt", "player_id"]} if t.id == DAILY else {}
        tables.append(t.model_copy(update={"columns": columns, **keyed}))
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    figure = Measure(
        table=DAILY,
        aggregation=c.pick(["first", "last"]),
        column=c.pick(["level", "grade"]) if kind not in ("inner", "inner_shared") else "level",
        by="base_dt",
        label="마지막",
    )
    who = c.pick(
        [
            Dimension(table=DAILY, column="player_id", label="대상"),
            Dimension(table=PLAYERS, column="player_id", label="대상"),
        ]
    )
    grade = Dimension(table=DAILY, column="grade", label="등급")
    country = Dimension(table=PLAYERS, column="country", label="국가")
    days = Dimension(table=DAILY, column="base_dt", label="날", time_grain="day")
    several = c.pick([[], [grade], [country], [days], [grade, country]])
    dims = {"each": [who, *c.pick([[], [grade], [country]])], "inner": [who]}.get(kind, several)
    if kind == "unsaid":
        dims = [c.pick([grade, country])]
    if kind == "picked":
        dims = c.pick([[], [grade]])
    period = Period(start=date(2026, 7, 1), end=date(2026, 7, 31)) if c.chance(0.6) else None
    one = Condition(table=DAILY, column="player_id", op="=", value=c.pick(PLAYER_IDS))
    if kind in ("inner", "inner_shared"):
        spec = QuerySpec(
            answerable=True,
            over=InnerQuery(measures=[figure], dimensions=dims, period=period),
            measures=[
                Measure(table="over", aggregation="sum", column="m0", label="합"),
                Measure(table="over", aggregation="count", label="건수"),
            ],
        )
        return Example(w, spec, feats | {"over"})
    # A text figure is never an order key; a count ranks the rows (D11).
    beside = Measure(table=DAILY, aggregation="count", label="건수")
    own = kind == "picked" and c.chance(0.5)
    spec = QuerySpec(
        answerable=True,
        measures=[beside, figure.model_copy(update={"filters": [one]}) if own else figure],
        dimensions=dims,
        filters=[one] if kind == "picked" and not own else [],
        period=period,
    )
    return Example(w, spec, feats)


# The values joined in one text (definition table agg.list): each group's own (in the
# value's order, or a column's), the first n subjects of an inner query joined in their
# ranking's order, and those both refuse or leave unplanned (no column; a fraction's text;
# a comparison with a number).
LIST_KINDS = ("plain", "ordered", "over_top", "no_column", "fraction", "compared")


def list_example(c: Chooser, kind: str, w: World | None = None) -> Example:
    """A question whose figure is its rows' values joined in one text, separator-said:
    "the platforms of each player's payments, comma-separated", "the top 3 players' ids as
    one string". Drawn apart, so the numbered examples stay as they were."""
    w = w or world(c)
    feats = set(w.features) | {f"agg.list.{kind}"}
    separator = c.pick([", ", ", ", "; ", "|"])
    if kind == "over_top":
        inner = InnerQuery(
            measures=[
                c.pick(
                    [
                        Measure(table=PAY, aggregation="sum", column="amt", label="금액"),
                        Measure(table=PAY, aggregation="count", label="건수"),
                    ]
                )
            ],
            dimensions=[
                Dimension(table=PAY, column="player_id", label="대상"),
                *(
                    [Dimension(table=PAY, column="platform", label="플랫폼")]
                    if c.chance(0.3)
                    else []
                ),
            ],
            top=Top(n=c.pick([1, 2, 3]), lowest=c.chance(0.3)) if c.chance(0.8) else None,
        )
        joined = Measure(
            table="over",
            aggregation="list",
            column="d0",
            by="m0" if c.chance(0.8) else None,
            descending=c.chance(0.7),
            separator=separator,
            label="대상들",
        )
        by_platform = len(inner.dimensions) > 1 and c.chance(0.5)
        spec = QuerySpec(
            answerable=True,
            over=inner,
            measures=[joined],
            dimensions=[Dimension(table="over", column="d1", label="플랫폼")]
            if by_platform
            else [],
        )
        return Example(w, spec, feats)
    column = {"no_column": None, "fraction": "amt"}.get(kind, c.pick(["platform", "player_id"]))
    joined = Measure(
        table=PAY,
        aggregation="list",
        column=column,
        by=c.pick([_time_column(w, PAY), "amt"]) if kind == "ordered" else None,
        descending=kind == "ordered" and c.chance(0.5),
        separator=separator,
        label="값들",
        filters=[_cond(c, PAY, "platform", "code")] if c.chance(0.3) else [],
    )
    # A text figure is never an order key; a count ranks the rows (D11).
    spec_: dict[str, Any] = {
        "measures": [Measure(table=PAY, aggregation="count", label="건수"), joined]
    }
    if c.chance(0.7):
        spec_["dimensions"] = [
            Dimension(table=PAY, column=c.pick(["player_id", "platform"]), label="대상")
        ]
    if c.chance(0.3):
        spec_["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if kind == "compared":
        spec_["compare"] = [MeasureCompare(measure=1, op=">", value=1)]
    return Example(w, QuerySpec(answerable=True, **spec_), feats)


# A figure shown in so many decimal places (definition table measure.decimals): the main
# grammar's figures each rounded or not; a top n and an order by a figure rounded (ranked by
# its value before); shares and places read as percentages, two places more, and so the
# average of ones and zeros; a series cut to its newest buckets; an outer figure over an
# inner query; and those both refuse: an inner figure's places, a text's, a day's or a
# time's, a label's.
DECIMALS_KINDS = (
    *("drawn", "ranked", "share", "flags", "series", "over", "inner", "text", "labels"),
)


def decimals_example(c: Chooser, kind: str, w: World | None = None) -> Example:
    """A question asking its figures rounded: "rounded to 2 decimal places", "소수 셋째
    자리까지". Drawn apart, so the numbered examples stay as they were."""
    if kind == "drawn":
        ex = example(c, w)
        measures = [
            m.model_copy(update={"decimals": c.pick([0, 1, 2, 3])}) if c.chance(0.6) else m
            for m in ex.spec.measures
        ]
        spec = ex.spec.model_copy(update={"measures": measures})
        return Example(ex.world, spec, ex.features | {"measure.decimals.drawn"})
    # The platform's values are measured where they are read as numbers.
    w = w or (expression_world(c) if kind == "flags" else world(c))
    feats = set(w.features) | {f"measure.decimals.{kind}"}
    places = c.pick([0, 1, 2, 3])
    average = Measure(table=PAY, aggregation="avg", column="amt", label="평균", decimals=places)
    count = Measure(table=PAY, aggregation="count", label="건수")
    who = Dimension(table=PAY, column=c.pick(["player_id", "platform"]), label="대상")
    period = Period(start=date(2026, 7, 1), end=date(2026, 7, 31)) if c.chance(0.3) else None
    if kind == "ranked":
        # Amounts of one size, each a little more by a binary fraction (its sums exact, its
        # averages one rounding of their quotient): groups whose values differ, rounded
        # alike, are cut and ordered by the values.
        rows = [
            (*r[:4], 5.0 + c.int(1, 9) / 1024 if r[4] is not None else None, *r[5:])
            for r in w.rows[PAY]
        ]
        w = replace(w, rows={**w.rows, PAY: rows})
        ranked = 0 if c.chance(0.8) else 1
        spec = QuerySpec(
            answerable=True,
            measures=[average.model_copy(update={"decimals": c.pick([0, 1, 2])}), count],
            dimensions=[Dimension(table=PAY, column="player_id", label="대상")],
            period=period,
            top=Top(n=c.int(1, 2), lowest=c.chance(0.3), measure=ranked) if c.chance(0.9) else None,
            sort=_asked(c, 2, 1, feats)
            if c.chance(0.4)
            else Sort(measure=c.pick([0, 1]), lowest=c.chance(0.5))
            if c.chance(0.4)
            else None,
        )
        return Example(w, spec, feats)
    if kind == "share":
        payers = Measure(
            table=PAY, aggregation="count_distinct", column="player_id", label="결제자"
        )
        on = Condition(table=PAY, column="platform", op="=", value=c.pick(["aos", "ios"]))
        some = payers.model_copy(update={"label": "그 플랫폼 결제자", "filters": [on]})
        total = Measure(table=PAY, aggregation="sum", column="amt", label="금액")
        made = c.pick(
            [
                Derived(op="share", of=2),
                Derived(op="percent_rank", of=c.pick([0, 2]), lowest=c.chance(0.5)),
                Derived(op="cume_dist", of=c.pick([0, 2]), lowest=c.chance(0.5)),
                Derived(op="ratio", of=1, other=0),  # some of the payers among them: a share
                Derived(op="ratio", of=2, other=0),  # an amount per payer: a number
            ]
        )
        figure = Measure(label="몫", derive=made, decimals=places)
        spec = QuerySpec(
            answerable=True,
            measures=[
                payers,
                some,
                total.model_copy(update={"decimals": c.pick([None, 1])}),
                figure,
            ],
            dimensions=[who],
            period=period,
        )
        return Example(w, spec, feats)
    if kind == "flags":
        # A row's 1 or 0, by a condition or by its value: their average is a share. Others
        # of each (a half, a 2, no number, a hundredfold) are averages like any other.
        most = Expression(number=c.pick([1, 1, 1, 1, 2, 0.5]))
        rest = c.pick([Expression(number=0), Expression(number=0), Expression(number=1), None])
        if c.chance(0.6):
            on = Condition(table=PAY, column="platform", op="=", value=c.pick(["aos", "ios"]))
            branches = [CaseBranch(when=on, then=most)]
            if c.chance(0.3):
                paid = Condition(table=PAY, column="amt", op=">", value=c.pick(["1", "5"]))
                branches.append(CaseBranch(when=paid, then=Expression(number=c.pick([0, 1]))))
            number = Expression(case=Case(branches=branches, otherwise=rest))
        else:
            values = [MappedNumber(value="aos", number=most.number)]
            if c.chance(0.5):
                values.append(MappedNumber(value="ios", number=0))
            otherwise = None if rest is None else rest.number
            number = Expression(
                mapped=Mapped(table=PAY, column="platform", numbers=values, otherwise=otherwise)
            )
        if c.chance(0.2):
            number = Expression(op="*", left=number, right=Expression(number=100))
        flagged = Measure(
            table=PAY,
            aggregation=c.pick(["avg", "avg", "avg", "sum", "max"]),
            expression=number,
            label="몫",
            decimals=places,
        )
        spec = QuerySpec(
            answerable=True,
            measures=[count, flagged],
            dimensions=[who] if c.chance(0.8) else [],
            period=period,
        )
        return Example(w, spec, feats)
    if kind == "series":
        grain = c.pick(["day", "month", "week"])
        spec = QuerySpec(
            answerable=True,
            measures=[average, count.model_copy(update={"decimals": c.pick([None, 1])})],
            dimensions=[
                Dimension(table=PAY, column=_time_column(w, PAY), label="t", time_grain=grain)
            ],
            period=Period(start=date(2026, 6, 1), end=date(2026, 8, 31)),
        )
        return Example(w, spec, feats)
    inner = InnerQuery(
        measures=[
            Measure(
                table=PAY,
                aggregation=c.pick(["sum", "avg"]),
                column="amt",
                label="금액",
                decimals=places if kind == "inner" else None,
            )
        ],
        dimensions=[Dimension(table=PAY, column="player_id", label="대상")],
    )
    if kind in ("over", "inner"):
        outer = Measure(
            table="over",
            aggregation=c.pick(["avg", "max", "sum", "median"]),
            column="m0",
            label="대상별",
            decimals=places if kind == "over" else None,
        )
        return Example(w, QuerySpec(answerable=True, over=inner, measures=[outer]), feats)
    if kind == "text":
        text = c.pick(
            [
                Measure(table=PAY, aggregation="list", column="platform", label="값들"),
                Measure(table=PAY, aggregation="max", column="platform", label="가장 큰 값"),
                Measure(
                    table=PAY, aggregation="first", column="platform", by="paid_on", label="첫"
                ),
                Measure(table=PAY, aggregation="max", column="paid_on", label="마지막 날"),
            ]
        )
        spec = QuerySpec(
            answerable=True,
            measures=[count, text.model_copy(update={"decimals": places})],
            dimensions=[who] if c.chance(0.7) else [],
            period=period,
        )
        return Example(w, spec, feats)
    labelled = Measure(label="상태", labels=_labels(c, lambda: _figure(c, 1)), decimals=places)
    spec = QuerySpec(answerable=True, measures=[count, labelled], dimensions=[who], period=period)
    return Example(w, spec, feats)


CODES = "o.codes"
# The column a set is of, the table counted, and the codes its values are.
CODE_SET_ON = [
    (PAY, "platform", PAY, ["aos", "ios"]),
    (DAILY, "grade", DAILY, ["VIP", "STD"]),
    (PLAYERS, "country", PAY, ["KR", "JP"]),
]


def code_set_example(c: Chooser, w: World | None = None) -> Example:
    """A question kept to the rows whose code is (is not) in a set a dictionary lists, on
    the row's own day (definition table cond.code_set): a member for part of the period, another
    from mid-period, a dictionary row its rule leaves out, an older partition saying
    otherwise. Drawn apart, so the numbered examples stay as they were."""
    w = w or world(c)
    feats = set(w.features) | {"cond.code_set"}
    table, column, counted, codes = c.pick(CODE_SET_ON)
    newest, older = "2026-07-31", "2026-07-30"
    rule = c.chance(0.5)
    rows = []
    for code in codes:
        start, end = c.pick(
            [
                ("0001-01-01", "9999-12-31"),
                ("0001-01-01", "2026-07-05"),
                ("2026-07-06", "9999-12-31"),
                ("2026-07-15", "2026-07-31"),
            ]
        )
        use = c.pick(["Y", "Y", "N"]) if rule else "Y"
        rows.append(("G1", code, use, start, end, newest))
        rows.append(("G1", code, "Y", "0001-01-01", "9999-12-31", older))
    rows.append(("G2", codes[0], "Y", "0001-01-01", "9999-12-31", newest))
    dictionary = _table(
        CODES,
        [
            _col("grp", "string", "code"),
            _col("cd", "string", "code"),
            _col("use_yn", "string", "code", excludes_rows_when="N" if rule else None),
            _col("valid_from", "string", "time"),
            _col("valid_to", "string", "time"),
            _col("dt", "string", "time", partition_key=True),
        ],
        role="dimension",
        temporal_partition_keys=["dt"],
        latest_partition={"dt": newest},
    )
    code_set = CodeSet(
        id=f"{CODES}#grp=G1",
        name="묶음",
        table=CODES,
        code_column="cd",
        key=[("grp", "G1")],
        valid=("valid_from", "valid_to"),
        codes=sorted(codes),
        columns=[f"{table}.{column}"],
    )
    snapshot = w.snapshot.model_copy(
        update={"tables": [*w.snapshot.tables, dictionary], "code_sets": [code_set]}
    )
    world_ = World(**{**w.__dict__, "snapshot": snapshot, "rows": {**w.rows, CODES: rows}})
    condition = Condition(
        table=table, column=column, op=c.pick(["in", "not in"]), code_set=code_set.id
    )
    if counted == DAILY:
        measure = Measure(table=DAILY, aggregation="count", label="행")
    else:
        measure = _measure(c, world_, counted, feats, allow_rows_in=False)
    spec: dict[str, Any] = {"measures": [measure], "filters": [condition]}
    if c.chance(0.5):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if c.chance(0.4):
        spec["dimensions"] = [Dimension(table=table, column=column, label="코드")]
    return Example(world_, QuerySpec(answerable=True, **spec), feats)


PAID = "o.kept"


def identity_example(c: Chooser, w: World | None = None) -> Example:
    """A question over rows of several groups, some of which leave one reference as its
    placeholder and say who the row is in another (definition table id.per_group): counted,
    broken down, counted over each subject, by segment or not. Drawn apart, so the numbered
    examples stay as they were."""
    w = w or world(c)
    feats = set(w.features) | {"id.per_group"}
    marker = c.pick(["-", "~"])
    keyed = c.subset(["g1", "g2", "g3"], 1, 2)
    rows = []
    for _ in range(c.int(0, 16)):
        game = c.pick(["g1", "g2", "g3"])
        other = c.pick(["m1", "m2", "p1", None])  # another reference's value can equal this one's
        player = marker if game in keyed else c.pick(["p1", "p2", "p3", None])
        rows.append((c.pick(DAYS[:6]), game, player, other, c.pick([1.0, 5.0, None])))
    paid = _table(
        PAID,
        [
            _col("paid_on", "date", "time"),
            _col("segment", "string", "code"),
            _col("account_ref", "string", "identifier"),
            _col("alt_ref", "string", "identifier"),
            _col("amt", "double", "measure"),
        ],
        row_identities=[RowIdentity(column="account_ref", marker=marker, instead="alt_ref")],
    )
    snapshot = w.snapshot.model_copy(update={"tables": [*w.snapshot.tables, paid]})
    world_ = World(**{**w.__dict__, "snapshot": snapshot, "rows": {**w.rows, PAID: rows}})
    count = Measure(
        table=PAID, column="account_ref", aggregation="count_distinct", label="subjects"
    )
    by_game = [Dimension(table=PAID, column="segment", label="segment")] if c.chance(0.5) else []
    kind = c.pick(["count", "breakdown", "over"])
    if kind == "count":
        spec = QuerySpec(answerable=True, measures=[count], dimensions=by_game)
    elif kind == "breakdown":
        rows_ = Measure(table=PAID, aggregation="count", label="rows")
        who = Dimension(table=PAID, column="account_ref", label="who")
        spec = QuerySpec(answerable=True, measures=[rows_], dimensions=[who])
    else:
        inner = InnerQuery(
            measures=[Measure(table=PAID, aggregation="count", label="n")],
            dimensions=[Dimension(table=PAID, column="account_ref", label="who"), *by_game],
        )
        spec = QuerySpec(
            answerable=True,
            over=inner,
            measures=[Measure(table="over", aggregation="count", label="subjects")],
        )
    return Example(world_, spec, feats)


SHAPES = ("bins", "first_last", "between", "window", "shift")


def _moved(c: Chooser) -> dict[str, Any]:
    """How the period a figure is counted over is moved from the question's (D26), and whether to
    the day it opens with (D79)."""
    opened = c.chance(0.3)
    by = c.pick(["previous", "year_ago", *([None] if opened else [])])
    return {**({"period_shift": by} if by else {}), **({"opening": True} if opened else {})}


def shaped_example(c: Chooser, kind: str, w: World | None = None) -> Example:
    """A question of one of the other figure shapes (definition table dim.bins, agg.first_last,
    between, window, shift.period), drawn apart from `example` so that the examples it
    numbers stay as they were."""
    w = w or world(c)
    feats = set(w.features) | {f"shape.{kind}"}
    spec: dict[str, Any] = {}
    counted = c.pick([PAY, LOGINS]) if kind in ("window", "between", "shift") else PAY
    base = _measure(c, w, counted, feats, allow_rows_in=False)
    if kind == "bins":
        edges = c.pick([[2.0, 5.0], [1.0, 10.0], [5.0]])
        spec["measures"] = [Measure(table=PAY, aggregation="count", label="건수"), base]
        spec["dimensions"] = [Dimension(table=PAY, column="amt", label="금액대", bins=edges)]
        if c.chance(0.3):
            spec["dimensions"].append(Dimension(table=PAY, column="platform", label="플랫폼"))
    elif kind == "first_last":
        # A text figure is never an order key; a count ranks the rows (D11).
        spec["measures"] = [
            Measure(table=PAY, aggregation="count", label="건수"),
            Measure(
                table=PAY,
                aggregation=c.pick(["first", "last"]),
                column=c.pick(["platform", "amt"]),
                by=_time_column(w, PAY),
                label="처음",
            ),
        ]
        if c.chance(0.7):
            spec["dimensions"] = [
                Dimension(table=PAY, column=c.pick(["player_id", "platform"]), label="대상")
            ]
    elif kind == "between":
        other = LOGINS if counted == PAY else PAY
        end = DatePoint(
            table=other,
            column=_time_column(w, other),
            pick=c.pick(["earliest", "latest", None]),
            filters=[_cond(c, PAY, "platform", "code")] if other == PAY and c.chance(0.4) else [],
        )
        start = c.pick(
            [
                DatePoint(table=PLAYERS, column="signup_on"),
                DatePoint(table=counted, column=_time_column(w, counted)),
            ]
        )
        if c.chance(0.5):
            start, end = end, start
        unit = c.pick(["day", "day", "hour", "minute"])
        spec["measures"] = [
            Measure(
                table=counted,
                aggregation=c.pick(["avg", "min", "max", "count", "sum"]),
                label="사이",
                between=Between(start=start, end=end, unit=unit),
            )
        ]
    elif kind == "window":
        window = Window(
            column=ColumnRef(table=counted, column=_time_column(w, counted)),
            anchor=ColumnRef(table=PLAYERS, column="signup_on"),
            start_days=c.pick([0, -7]),
            end_days=c.pick([1, 7, 30]),
        )
        if c.chance(0.4):
            other = LOGINS if counted == PAY else PAY
            window = window.model_copy(
                update={
                    "anchor": ColumnRef(table=other, column=_time_column(w, other)),
                    "anchor_pick": c.pick(["earliest", "latest", None]),
                    "anchor_filters": [_cond(c, PAY, "platform", "code")]
                    if other == PAY and c.chance(0.4)
                    else [],
                }
            )
        if c.chance(0.5):
            spec["windows"] = [window]
            spec["measures"] = [base]
        else:
            spec["measures"] = [base, base.model_copy(update={"window": window, "label": "그중"})]
    else:
        moved = base.model_copy(update={**_moved(c), "label": "전"})
        spec["measures"] = [base, moved] if c.chance(0.8) else [moved]
        if c.chance(0.3):
            other = LOGINS if counted == PAY else PAY
            spec["measures"].append(Measure(table=other, aggregation="count", label="다른"))
        if len(spec["measures"]) > 1 and c.chance(0.4):
            spec["measures"].append(
                Measure(label="증감", derive=Derived(op="change_rate", of=0, other=1))
            )
        start, end = c.pick(PERIODS[:5])
        spec["period"] = Period(start=start, end=end)
    if kind != "shift" and c.chance(0.4):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if kind in ("window", "between", "shift") and c.chance(0.4):
        spec["dimensions"] = [Dimension(table=PLAYERS, column="country", label="국가")]
    return Example(w, QuerySpec(answerable=True, **spec), feats)


# ======================================================================================
# A number computed on each row (definition table measure.expression, D33)
# ======================================================================================

# The kinds drawn: a weighted sum of the purchase's own numbers, one with a mapped column, a
# per-subject figure (by the player, its highest), one reading the player's number N:1, one
# with a quotient, one mapping a value no column holds (refused by both), and the different
# values of one column, its own or the player's (D82).
EXPRESSION_KINDS = ("sum", "mapped", "per_subject", "parent", "quotient", "unheld", "distinct")


def expression_world(c: Chooser) -> World:
    """`world`, its purchases holding a count, a price of cents and a tier besides the
    amount, the tier's and platform's values measured, the players a score of tenths."""
    w = world(c)
    pay, players = w.snapshot.table(PAY), w.snapshot.table(PLAYERS)
    pay_columns = [
        c2.model_copy(update={"values": ["aos", "ios"]}) if c2.name == "platform" else c2
        for c2 in pay.columns
    ] + [
        _col("qty", "bigint", "measure"),
        _col("price", "decimal(10,2)", "measure"),
        _col("tier", "string", "code", values=["gold", "silver", "bronze"]),
    ]
    w.rows[PAY] = [
        (
            *r,
            c.pick([0, 1, 3, None]),
            c.pick([Decimal("1.25"), Decimal("0.10"), Decimal("-2.50"), Decimal("0"), None]),
            c.pick(["gold", "silver", "bronze", None]),
        )
        for r in w.rows[PAY]
    ]
    w.rows[PLAYERS] = [
        (*r, c.pick([Decimal("0.5"), Decimal("2.0"), Decimal("0"), None])) for r in w.rows[PLAYERS]
    ]
    tables = [
        pay.model_copy(update={"columns": pay_columns})
        if t.id == PAY
        else players.model_copy(
            update={"columns": [*players.columns, _col("score", "decimal(6,1)", "measure")]}
        )
        if t.id == PLAYERS
        else t
        for t in w.snapshot.tables
    ]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    w.features.add("expression")
    return w


def _number(c: Chooser) -> Expression:
    return Expression(number=c.pick([2, 0.5, 1.25, 10, 0.1, -3]))


def _own_number(c: Chooser) -> Expression:
    return Expression(column=ColumnRef(table=PAY, column=c.pick(["amt", "qty", "price"])))


def _tier(c: Chooser, *, unheld: bool = False) -> Expression:
    numbers = [MappedNumber(value="gold", number=3), MappedNumber(value="silver", number=1.5)]
    if unheld:
        numbers.append(MappedNumber(value="platinum", number=5))
    column, values = c.pick([("tier", numbers), ("platform", None)])
    if values is None:
        values = [MappedNumber(value="aos", number=c.pick([1, 0.25]))]
        if unheld:
            values.append(MappedNumber(value="web", number=2))
    return Expression(
        mapped=Mapped(table=PAY, column=column, numbers=values, otherwise=c.pick([0, None, 0.5]))
    )


def _combined(c: Chooser, left: Expression, right: Expression, ops: str = "+-*") -> Expression:
    return Expression(op=c.pick(list(ops)), left=left, right=right)


def expression_example(c: Chooser, kind: str | None = None) -> Example:
    """A measure over a number computed on each purchase (D33), aggregated, broken down,
    compared, sorted as any figure is."""
    w = expression_world(c)
    kind = kind or c.pick(EXPRESSION_KINDS)
    feats = set(w.features) | {f"expression.{kind}"}
    term = _combined(c, _own_number(c), _number(c), "*")
    if kind == "sum":
        e = _combined(c, term, _combined(c, _own_number(c), _number(c), "*+-"))
    elif kind in ("mapped", "unheld"):
        e = _combined(c, _combined(c, _tier(c, unheld=kind == "unheld"), _number(c), "*"), term)
    elif kind == "parent":
        score = Expression(column=ColumnRef(table=PLAYERS, column="score"))
        e = _combined(c, _combined(c, score, _number(c), "*+"), term)
    elif kind == "quotient":
        divisor = c.pick([_own_number(c), _number(c), Expression(number=0)])
        e = _combined(c, Expression(op="/", left=_own_number(c), right=divisor), term, "+*")
    else:  # per_subject: each player's highest, by the player's key
        e = _combined(c, _tier(c), term)
    aggregation = "max" if kind == "per_subject" else c.pick(["sum", "avg", "min", "max"])
    if kind == "distinct":
        # The values of one column as they are: of the row, or of the player it is of.
        of = c.pick([(PLAYERS, "player_id"), (PLAYERS, "country"), (PLAYERS, "score")] * 2)
        of = c.pick([of, of, of, (PAY, "platform"), (PAY, "player_id"), (PAY, "amt")])
        e, aggregation = Expression(column=ColumnRef(table=of[0], column=of[1])), "count_distinct"
    measure = Measure(table=PAY, aggregation=aggregation, label="점수", expression=e)
    spec: dict[str, Any] = {"measures": [measure]}
    if kind == "distinct" and c.chance(0.1):  # refused: they do not add up
        spec["measures"].append(Measure(label="비중", derive=Derived(op="share", of=0)))
    if kind == "per_subject" or c.chance(0.5):
        by = (
            (PAY, "player_id")
            if kind == "per_subject"
            else c.pick([(PAY, "platform"), (PLAYERS, "country"), (PAY, "player_id")])
        )
        spec["dimensions"] = [Dimension(table=by[0], column=by[1], label="기준")]
    if c.chance(0.3):
        t, col, k = c.pick(_conditions_for(w, PAY))
        spec["filters"] = [_cond(c, t, col, k)]
    if c.chance(0.3):
        spec["measures"].append(Measure(table=PAY, aggregation="count", label="건수"))
    if c.chance(0.4):
        spec["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<=", "!="]), value=2.5)]
    if c.chance(0.4):
        spec["sort"] = Sort(measure=0, lowest=c.chance(0.5))
    if c.chance(0.2):
        spec["top"] = Top(n=c.int(1, 3), lowest=c.chance(0.3))
    if c.chance(0.3):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    return Example(w, QuerySpec(answerable=True, **spec), feats)


# ======================================================================================
# A number of a row brought to a multiple of a unit (definition table expression.rounded, D53)
# ======================================================================================

# The kinds drawn: a number of exact numbers, one of a DOUBLE, one of a quotient, two rounded
# apart and made one, one rounded of one rounded, a parent's, by conditions, the rows kept by
# one, and an inner query's figure rounded for each of its groups.
ROUNDED_KINDS = (
    "exact",
    "double",
    "quotient",
    "apart",
    "nested",
    "parent",
    "case",
    "rows",
    "over",
)
_UNITS = (1, 1, 1, 10, 100, 0.1, 0.01, 0.5, 2.5, 5, 15, 0.25)
# A tenth, a fifth and a hundredth part of these end on a unit, on half of one, and just off it.
_ROUNDED_AMOUNTS = (0, 570, 1290, -1290, 285, 15, 7.5, -7.5, 14.99, 0.285, -0.045, 1005, 33.3)


def _rounded(c: Chooser, e: Expression) -> Expression:
    way = c.pick(["down", "up", "nearest"])
    return Expression(rounded=Rounded(of=e, way=way, unit=c.pick(_UNITS)))


def rounded_world(c: Chooser) -> World:
    """`expression_world`, its purchases holding a rate and a DOUBLE amount besides."""
    w = expression_world(c)
    pay = w.snapshot.table(PAY)
    more = [_col("rate", "decimal(4,3)", "measure"), _col("paid", "double", "measure")]
    w.rows[PAY] = [
        (
            *r,
            c.pick([Decimal("0.1"), Decimal("0.035"), Decimal("0.05"), Decimal("-0.1"), None]),
            c.pick([*map(float, _ROUNDED_AMOUNTS), 1e27, None]),
        )
        for r in w.rows[PAY]
    ]
    held = pay.model_copy(update={"columns": [*pay.columns, *more]})
    tables = [held if t.id == PAY else t for t in w.snapshot.tables]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    w.features.add("rounded")
    return w


def rounded_example(c: Chooser, kind: str | None = None) -> Example:
    """A number of each purchase brought to a multiple of a unit (D53), aggregated, broken down,
    compared and ordered as any figure is."""
    w = rounded_world(c)
    kind = kind or c.pick(ROUNDED_KINDS)
    feats = set(w.features) | {f"rounded.{kind}"}

    def own(*columns: str) -> Expression:
        return Expression(column=ColumnRef(table=PAY, column=c.pick(columns)))

    part = Expression(number=c.pick([0.1, 1.1, 0.05, 0.285, 1.005, 3]))
    exact_one = _combined(c, own("price", "qty", "rate"), c.pick([part, own("rate", "qty")]), "*+")
    double_one = _combined(c, own("paid", "amt"), c.pick([part, own("rate")]), "*")
    if kind == "exact":
        e = _rounded(c, exact_one)
    elif kind in ("double", "rows", "over"):
        e = _rounded(c, double_one)
    elif kind == "quotient":
        divisor = c.pick([own("qty", "price"), Expression(number=c.pick([3, 7, 60]))])
        e = _rounded(c, Expression(op="/", left=own("paid", "price"), right=divisor))
    elif kind == "apart":
        e = _combined(c, _rounded(c, double_one), _rounded(c, exact_one), "+-*")
        e = _combined(c, e, _number(c), "*+") if c.chance(0.3) else e
    elif kind == "nested":
        e = _rounded(c, _combined(c, _rounded(c, double_one), part, "*"))
    elif kind == "parent":
        score = Expression(column=ColumnRef(table=PLAYERS, column="score"))
        e = _rounded(c, _combined(c, score, double_one, "*+"))
    else:  # case: rounded one way where a condition holds, else another, or the choice rounded
        when = _cond(c, PAY, "platform", "text")
        chosen = Case(
            branches=[CaseBranch(when=when, then=_rounded(c, double_one))],
            otherwise=c.pick([None, exact_one, Expression(number=1)]),
        )
        e = Expression(case=chosen)
        e = _rounded(c, e) if c.chance(0.5) else e
    aggregation = c.pick(["sum", "sum", "avg", "min", "max"])
    figure = Measure(table=PAY, aggregation=aggregation, label="금액", expression=e)
    count = Measure(table=PAY, aggregation="count", label="건수")
    by = c.pick([(PAY, "platform"), (PLAYERS, "country"), (PAY, "player_id")])
    spec: dict[str, Any] = {"measures": [figure]}
    if c.chance(0.6):
        spec["dimensions"] = [Dimension(table=by[0], column=by[1], label="기준")]
    if kind == "rows":
        limit = NumbersCompared(
            expression=e, op=c.pick([">", ">=", "<", "<=", "="]), value=c.pick([0, 1, 57, 30, 2.5])
        )
        spec |= {"measures": [count], "filters": [ConditionTree(compared=limit)]}
    if kind == "over":
        total = Measure(table=PAY, aggregation=c.pick(["sum", "avg"]), column="paid", label="합")
        each = Dimension(table=PAY, column="player_id", label="대상")
        spec = {
            "over": InnerQuery(measures=[total], dimensions=[each]),
            "measures": [
                Measure(
                    table="over",
                    aggregation=c.pick(["sum", "avg", "max"]),
                    label="금액",
                    expression=_rounded(
                        c,
                        _combined(
                            c, Expression(column=ColumnRef(table="over", column="m0")), part, "*"
                        ),
                    ),
                )
            ],
        }
    elif c.chance(0.3):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if spec.get("dimensions") and c.chance(0.4):
        spec["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<=", "!="]), value=57)]
    if spec.get("dimensions") and c.chance(0.4):
        spec["sort"] = Sort(measure=0, lowest=c.chance(0.5))
    return Example(w, QuerySpec(answerable=True, **spec), feats)


# ======================================================================================
# A function of a number of a row (definition table expression.applied, D73)
# ======================================================================================

# The kinds drawn: a logarithm, a power and e to a number, a number without its sign, one of
# another, one of a parent's number, by conditions, the rows kept by one, and one of an inner
# query's figure for each of its groups.
APPLIED_KINDS = ("log", "power", "exp", "abs", "nested", "parent", "case", "rows", "over")
_LOGARITHMS = ("ln", "log10", "log2")


def _applied(c: Chooser, name: str, of: Expression, by: Expression | None = None) -> Expression:
    if name == "power" and by is None:
        by = Expression(number=c.pick([2, 3, 0.5, 0.3, -1, -2, -0.5, 0, 1, 40]))
    return Expression(applied=Applied(name=cast(Any, name), of=of, by=by))


def applied_example(c: Chooser, kind: str | None = None) -> Example:
    """A function of a number of each purchase (D73), its amounts above 0, at it, below it and
    missing, aggregated, broken down, compared and ordered as any figure is."""
    w = rounded_world(c)
    kind = kind or c.pick(APPLIED_KINDS)
    feats = (set(w.features) - {"rounded"}) | {"applied", f"applied.{kind}"}

    def own(*columns: str) -> Expression:
        return Expression(column=ColumnRef(table=PAY, column=c.pick(columns)))

    of = own("paid", "amt", "price", "qty", "rate")
    if c.chance(0.5):
        of = _combined(c, of, c.pick([own("qty", "rate"), _number(c)]), "+-*/")
    log = _applied(c, c.pick(_LOGARITHMS), of)
    if kind in ("log", "rows", "over"):
        e = log
    elif kind == "power":
        e = _applied(c, "power", of, c.pick([None, None, own("qty", "price", "rate")]))
    elif kind == "exp":
        e = _applied(c, "exp", _combined(c, of, Expression(number=c.pick([-0.01, 0.5, 1])), "*"))
    elif kind == "abs":
        e = _applied(c, "abs", of)
        e = _applied(c, c.pick(_LOGARITHMS), e) if c.chance(0.5) else e
    elif kind == "nested":
        inner = c.pick([log, _applied(c, "power", of), Expression(sqrt=of), _rounded(c, of)])
        inner = _combined(c, inner, _number(c), "*+") if c.chance(0.5) else inner
        e = c.pick(
            [
                _applied(c, c.pick(_LOGARITHMS), inner),
                _applied(c, "power", inner, c.pick([None, _applied(c, "abs", log)])),
                _applied(c, "exp", _combined(c, inner, Expression(number=0.01), "*")),
                Expression(sqrt=_applied(c, "exp", inner)),
                _rounded(c, _applied(c, "ln", _applied(c, "abs", inner))),
            ]
        )
    elif kind == "parent":
        score = Expression(column=ColumnRef(table=PLAYERS, column="score"))
        e = _applied(c, c.pick([*_LOGARITHMS, "power"]), _combined(c, score, of, "*+"))
    else:  # case: put through where a condition on it holds, or the choice put through
        above = NumbersCompared(expression=log, op=c.pick([">", "<="]), value=c.pick([0, 1, 2]))
        chosen = Case(
            branches=[CaseBranch(when=ConditionTree(compared=above), then=log)],
            otherwise=c.pick([None, of, Expression(number=1)]),
        )
        e = Expression(case=chosen)
        e = _applied(c, c.pick([*_LOGARITHMS, "abs"]), e) if c.chance(0.5) else e
    aggregation = c.pick(["sum", "avg", "avg", "min", "max"])
    figure = Measure(table=PAY, aggregation=aggregation, label="값", expression=e)
    count = Measure(table=PAY, aggregation="count", label="건수")
    by = c.pick([(PAY, "platform"), (PLAYERS, "country"), (PAY, "player_id")])
    spec: dict[str, Any] = {"measures": [figure]}
    if c.chance(0.6):
        spec["dimensions"] = [Dimension(table=by[0], column=by[1], label="기준")]
    if kind == "rows":
        limit = NumbersCompared(expression=e, op=c.pick([">", ">=", "<", "<=", "!="]), value=0.75)
        spec |= {"measures": [count], "filters": [ConditionTree(compared=limit)]}
    if kind == "over":
        total = Measure(table=PAY, aggregation=c.pick(["sum", "avg"]), column="paid", label="합")
        each = Dimension(table=PAY, column="player_id", label="대상")
        made = Expression(column=ColumnRef(table="over", column="m0"))
        spec = {
            "over": InnerQuery(measures=[total], dimensions=[each]),
            "measures": [
                Measure(
                    table="over",
                    aggregation=c.pick(["sum", "avg", "max"]),
                    label="값",
                    expression=_applied(c, c.pick([*_LOGARITHMS, "abs", "power"]), made),
                )
            ],
        }
    elif c.chance(0.3):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if spec.get("dimensions") and c.chance(0.4):
        spec["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<=", "!="]), value=1.75)]
    if spec.get("dimensions") and c.chance(0.4):
        spec["sort"] = Sort(measure=0, lowest=c.chance(0.5))
    return Example(w, QuerySpec(answerable=True, **spec), feats)


# ======================================================================================
# How far apart a figure's values lie (definition table agg.spread, D52)
# ======================================================================================

# The kinds drawn: the main grammar's figures as spreads of their columns; values far from 0 and
# close together, whose squares' average less their average's square is rounding alone; a number
# computed on each row; one made into a figure with others (a share of the average, so many of it
# over the average); beside the same of every row; unknown where a value is missing; along a
# calendar and read back in it; of the time between two dates; of an inner query's figures, or
# one of those; beside another table's figure; and one of a text or a day, refused by both.
SPREAD_KINDS = (
    *("drawn", "near", "row", "made", "whole", "unknown", "bucket", "between", "over", "tables"),
    "refused",
)
_SPREAD_AGGS = ("var_pop", "var_samp", "stddev_pop", "stddev_samp")


def spread_world(c: Chooser) -> World:
    """`expression_world`, its purchases holding besides two numbers of a million and a few
    thousandths, a DOUBLE and a DECIMAL."""
    w = expression_world(c)
    pay = w.snapshot.table(PAY)
    more = [_col("heat", "double", "measure"), _col("load", "decimal(14,3)", "measure")]
    w.rows[PAY] = [
        (
            *r,
            c.pick([1_000_000 + c.int(-9, 9) / 256, 1_000_000 + c.int(-9, 9) / 256, None]),
            c.pick([Decimal(1_000_000_000 + c.int(-90, 90)) / 1000, None]),
        )
        for r in w.rows[PAY]
    ]
    held = pay.model_copy(update={"columns": [*pay.columns, *more]})
    tables = [held if t.id == PAY else t for t in w.snapshot.tables]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    w.features.add("spread")
    return w


def _spread(c: Chooser, column: str | None = None, label: str = "퍼짐") -> Measure:
    column = column or c.pick(["amt", "qty", "price"])
    return Measure(table=PAY, aggregation=c.pick(_SPREAD_AGGS), column=column, label=label)


def spread_example(c: Chooser, kind: str | None = None) -> Example:
    """A variance or a standard deviation (D52) of purchases, broken down, compared, ordered and
    made into others as any figure is."""
    kind = kind or c.pick(SPREAD_KINDS)
    if kind == "drawn":
        ex = example(c)
        measures = [
            m.model_copy(update={"aggregation": c.pick(_SPREAD_AGGS)})
            if m.aggregation in ("sum", "avg", "min", "max") and m.column and c.chance(0.8)
            else m
            for m in ex.spec.measures
        ]
        spec = ex.spec.model_copy(update={"measures": measures})
        return Example(ex.world, spec, ex.features | {"agg.spread.drawn"})
    w = spread_world(c)
    feats = set(w.features) | {f"agg.spread.{kind}"}
    figure = _spread(c)
    choices = [
        Dimension(table=PAY, column="platform", label="플랫폼"),
        Dimension(table=PAY, column="player_id", label="대상"),
        Dimension(table=PLAYERS, column="country", label="국가"),
    ]
    dims = c.subset(choices, 0, 2)
    spec_: dict[str, Any] = {}
    measures = [figure]
    if kind == "near":
        measures = [_spread(c, c.pick(["heat", "load"])) for _ in range(c.int(1, 2))]
        measures = [m.model_copy(update={"label": f"퍼짐{i}"}) for i, m in enumerate(measures)]
        if len(measures) > 1 and measures[0] == measures[1].model_copy(update={"label": "퍼짐0"}):
            measures.pop()
    elif kind == "row":
        term = _combined(c, _own_number(c), _number(c), "*")
        score = Expression(column=ColumnRef(table=PLAYERS, column="score"))
        by = c.pick([_own_number(c), _tier(c), score])
        e = _combined(c, term, by, "+-*/")
        measures = [figure.model_copy(update={"column": None, "expression": e})]
    elif kind == "made":
        average = Measure(table=PAY, aggregation="avg", column=figure.column, label="평균")
        beside = c.pick([average, _spread(c, label="다른 퍼짐"), _spread(c, "heat", "먼 퍼짐")])
        measures = [figure, beside, _computed(c, [0, 1])]
        if c.chance(0.4):
            op = c.pick(["ratio", "difference", "change_rate"])
            measures[2] = Measure(label="둘로", derive=Derived(op=op, of=0, other=1))
    elif kind == "whole":
        dims = c.subset(choices, 1, 2)
        keeps = [c.int(0, 1)] if len(dims) > 1 and c.chance(0.5) else []
        measures.append(
            figure.model_copy(update={"label": "전체", "overall": Overall(within=keeps)})
        )
    elif kind == "unknown":
        measures.insert(0, figure.model_copy(update={"label": "다", "when_missing": "unknown"}))
    elif kind == "bucket":
        time = _time_column(w, PAY)
        grain = c.pick(["day", "week", "month"])
        when = Dimension(table=PAY, column=time, label="때", time_grain=grain, fill=c.chance(0.4))
        dims = [when] if when.fill else [when, *dims[:1]]
        start, end = c.pick(PERIODS[:4])
        spec_["period"] = Period(start=start, end=end)
        op = c.pick(["previous", "change_rate", "moving_average", None])
        if op is not None:
            periods = {"periods": 2} if op == "moving_average" else {}
            measures.append(Measure(label="이어서", derive=Derived(op=op, of=0, **periods)))
    elif kind == "between":
        between = Between(
            start=DatePoint(table=PLAYERS, column="signup_on"),
            end=DatePoint(table=PAY, column=_time_column(w, PAY)),
            unit="day",
        )
        measures = [figure.model_copy(update={"column": None, "between": between})]
    elif kind == "over":
        inner_agg, outer_agg = c.pick(_SPREAD_AGGS), c.pick(["max", "avg", "count", "sum"])
        if c.chance(0.6):
            inner_agg, outer_agg = c.pick(["sum", "avg", "count"]), c.pick(_SPREAD_AGGS)
        column = None if inner_agg == "count" else c.pick(["amt", "qty"])
        inner = InnerQuery(
            measures=[Measure(table=PAY, aggregation=inner_agg, column=column, label="안")],
            dimensions=[choices[1], *([choices[0]] if c.chance(0.4) else [])],
        )
        outer = Measure(table="over", aggregation=outer_agg, column="m0", label="밖")
        by = [Dimension(table="over", column="d1", label="기준")]
        dims = by if len(inner.dimensions) > 1 and c.chance(0.6) else []
        return Example(
            w, QuerySpec(answerable=True, over=inner, measures=[outer], dimensions=dims), feats
        )
    elif kind == "tables":
        measures.append(Measure(table=LOGINS, aggregation="count", label="접속"))
        dims = [Dimension(table=PLAYERS, column=c.pick(["player_id", "country"]), label="대상")]
    elif kind == "refused":
        measures = [
            figure.model_copy(update={"column": c.pick(["platform", _time_column(w, PAY)])})
        ]
    if kind != "bucket" and c.chance(0.3):
        spec_["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if kind != "refused" and c.chance(0.3):
        t, col, k = c.pick(_conditions_for(w, PAY))
        condition = _cond(c, t, col, k)
        if c.chance(0.5) and measures[0].table == PAY:
            measures[0] = measures[0].model_copy(update={"filters": [condition]})
        else:
            spec_["filters"] = [condition]
    if dims and kind not in ("bucket", "tables") and c.chance(0.4):
        spec_["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<=", "!="]), value=0.5)]
    if dims and kind != "bucket" and c.chance(0.4):
        spec_["sort"] = Sort(measure=0, lowest=c.chance(0.5))
    return Example(
        w, QuerySpec(answerable=True, measures=measures, dimensions=dims, **spec_), feats
    )


# ======================================================================================
# What a subject's rows elsewhere come to, made of figures (definition table rows_in.made, D56)
# ======================================================================================

# The kinds drawn: one figure, of a column or a number computed on each row, of all the rows or of
# those a condition keeps; how far apart their values lie; so many of a hundred, against a limit
# they often are; several figures made into one; of rows whose subject the row each belongs to
# says (the lines of a head, by its player); of a daily snapshot's rows, of one day or several; and
# each refusal, by both.
MADE_KINDS = ("one", "spread", "share", "several", "beyond", "days", "refused")
_MADE_AGGS = ("sum", "avg", "min", "max", "count", "count_distinct")


def _rows_figure(c: Chooser, w: World, aggregation: str | None = None) -> RowsFigure:
    """A figure of a player's purchases: of a column or of a number of each, of those a condition
    keeps or of all."""
    aggregation = aggregation or c.pick(_MADE_AGGS)
    said: dict[str, Any] = {"aggregation": aggregation}
    if aggregation == "count_distinct":
        said["column"] = c.pick(["platform", "tier", "qty"])
    elif aggregation == "count":
        said["column"] = c.pick([None, None, "amt", "tier"])
    elif c.chance(0.4):
        said["expression"] = _row_number(c)
    else:
        said["column"] = c.pick(["amt", "qty", "price", "heat", "load"])
    if c.chance(0.4):
        kept = c.pick([_leaf(c, w), _tree(c, w, c.pick(["any_of", "none_of"]), 0), _compared(c)])
        said["filters"] = [kept, *([_leaf(c, w)] if c.chance(0.2) else [])]
    return RowsFigure(**said)


def _comes_to(
    c: Chooser, figures: list[RowsFigure], formula: FigureFormula | None = None, **more: Any
) -> RowsHaving:
    if formula is None and (len(figures) > 1 or c.chance(0.2)):
        formula = _figures_formula(c, list(range(len(figures))))
    if formula is not None and set(formula.reads()) == {0} and formula.measure == 0:
        formula = None
    limit = {"value": float(c.pick([0, 1, 2, 3, 5, 10, 2.5])), **more}
    op = c.pick([">=", ">", "<", "<=", "=", "!="])
    return RowsHaving(aggregation="made", figures=figures, formula=formula, op=op, **limit)


def _picked_by(c: Chooser, w: World, rows: RowsIn, counted: str, feats: set[str]) -> Example:
    """A question that keeps its rows, one of its figures or one of its groups by `rows`."""
    used = c.pick(["rows", "rows", "measure", "breakdown"])
    of = {
        PLAYERS: (["count", "count_distinct"], "player_id"),
        PAY: (["count", "sum", "avg"], "amt"),
        LOGINS: (["count", "count_distinct"], "player_id"),
        HEADS: (["count", "count_distinct"], "player_id"),
        LINES: (["count", "sum"], "qty"),
    }[counted]
    aggregation = c.pick(of[0])
    column = None if aggregation == "count" else of[1]
    measure = Measure(table=counted, aggregation=aggregation, column=column, label="대상")
    spec: dict[str, Any] = {"measures": [measure]}
    if used == "rows":
        spec["rows_in"] = [rows]
    elif used == "measure":
        spec["measures"].append(measure.model_copy(update={"rows_in": [rows], "label": "그중"}))
    else:
        by = rows.model_copy(update={"present": True})
        spec["dimensions"] = [Dimension(table=counted, column="", label="구분", rows_in=by)]
    if counted in (PAY, LOGINS) and c.chance(0.5):
        start, end = c.pick(PERIODS)
        spec["period"] = Period(start=start, end=end)
    return Example(w, QuerySpec(answerable=True, **spec), feats | {f"rows_in.made.{used}"})


def _lines_come_to(c: Chooser, feats: set[str]) -> Example:
    """The lines of the heads each player has, by the player their head names."""
    cut = c.pick(["", "", "", "dimension", "snapshot"])
    dated = not cut and c.chance(0.4)
    w = lines_world(c, cut=cut, dated=dated, loaded=bool(cut) and c.chance(0.4))

    def figure() -> RowsFigure:
        aggregation = c.pick(_MADE_AGGS)
        column: str | None = {"count": None, "count_distinct": "goods"}.get(aggregation, "qty")
        said: dict[str, Any] = {"aggregation": aggregation, "column": column}
        if column == "qty" and c.chance(0.4):
            qty = Expression(column=ColumnRef(table=LINES, column="qty"))
            said |= {"column": None, "expression": _combined(c, qty, _number(c), "*+-")}
        return RowsFigure(**said, filters=[_line_condition(c)] if c.chance(0.4) else [])

    by = c.pick(
        [ColumnRef(table=HEADS, column="player_id"), ColumnRef(table=PLAYERS, column="player_id")]
    )
    rows = RowsIn(
        table=LINES,
        subject=PLAYERS,
        within=c.pick(["question", "ever"]),
        filters=[Condition(table=LINES, column="goods", op="=", value="a")]
        if c.chance(0.3)
        else [],
        having=_comes_to(c, [figure() for _ in range(c.pick([1, 1, 2]))], by=by),
        present=c.chance(0.75),
    )
    if rows.within == "question" and (dated or w.snapshot.table(LINES).temporal_partition_keys):
        start, end = c.pick(PERIODS)
        rows = rows.model_copy(update={"period": Period(start=start, end=end)})
    return _picked_by(c, w, rows, c.pick([PLAYERS, PLAYERS, HEADS, LINES]), feats | w.features)


def _made_refused(c: Chooser, w: World, feats: set[str]) -> Example:
    """What is no number of a subject's rows: each reason in turn."""
    count, asks = RowsFigure(aggregation="count"), {"op": ">", "value": 1}
    why = c.pick(["no_key", "no_way", "of_text", "of_nothing", "elsewhere", "states"])
    of: dict[str, Any] = {"figures": [count]}
    table, more = PAY, {}
    if why == "no_key":
        of["by"] = ColumnRef(table=PLAYERS, column=c.pick(["country", "test_yn"]))
    elif why == "no_way":
        of["by"] = ColumnRef(table=LOGINS, column="player_id")
    elif why == "of_text":
        aggregation = c.pick(["sum", "avg", "min", "var_pop", "stddev_samp"])
        of["figures"] = [RowsFigure(aggregation=aggregation, column="platform")]
    elif why == "of_nothing":
        of["figures"] = [RowsFigure(aggregation=c.pick(["sum", "max", "count_distinct"]))]
    elif why == "elsewhere":
        other = _cond(c, DAILY, "grade", "code")
        of["figures"] = [count.model_copy(update={"filters": [other]}), count]
        of["formula"] = _figures_formula(c, [0, 1])
    else:
        table, taken = DAILY, sorted(c.subset(DAYS[:6], 2, 2))
        more["period"] = Period(start=taken[0], end=taken[1])
        adds = c.pick(["sum", "avg", "var_pop"])
        of["figures"] = [RowsFigure(aggregation=adds, column="level"), count]
        of["formula"] = _figures_formula(c, [0, 1])
    rows = RowsIn(
        table=table,
        subject=PLAYERS,
        within="question" if more else "ever",
        having=RowsHaving(aggregation="made", **of, **asks),
        **more,
    )
    return _picked_by(c, w, rows, PLAYERS, feats | {f"rows_in.made.refused.{why}"})


def made_example(c: Chooser, kind: str | None = None) -> Example:
    """A question of the players whose rows elsewhere come to so much (D56), what they come to
    made of figures no one aggregate of a column says."""
    kind = kind or c.pick(MADE_KINDS)
    feats = {f"rows_in.made.{kind}"}
    if kind == "beyond":
        return _lines_come_to(c, feats)
    w = spread_world(c)
    feats |= w.features
    if kind == "refused":
        return _made_refused(c, w, feats)
    if kind == "share":
        kept = c.pick([_leaf(c, w), _tree(c, w, "any_of", 0)])
        of = c.pick([{"aggregation": "count"}, {"aggregation": "sum", "column": "qty"}])
        figures = [RowsFigure(**of, filters=[kept]), RowsFigure(**of)]
        part = FigureFormula(op="/", left=FigureFormula(measure=0), right=FigureFormula(measure=1))
        hundred = FigureFormula(op="*", left=part, right=FigureFormula(number=100))
        having = _comes_to(c, figures, hundred, value=c.pick([0, 20, 25, 50, 60, 75, 100]))
    elif kind == "days":
        aggregation = c.pick([*_MADE_AGGS, "stddev_pop"])
        column = {"count": None, "count_distinct": "grade"}.get(aggregation, "level")
        kept = [_cond(c, DAILY, "grade", "code")] if c.chance(0.3) else []
        having = _comes_to(c, [RowsFigure(aggregation=aggregation, column=column, filters=kept)])
    elif kind == "spread":
        figures = [_rows_figure(c, w, c.pick(_SPREAD_AGGS))]
        figures += [_rows_figure(c, w, "avg")] if c.chance(0.3) else []
        having = _comes_to(c, figures, value=c.pick([0, 0.001, 0.5, 1, 2.5]))
    else:
        n = 1 if kind == "one" else c.int(2, 3)
        having = _comes_to(c, [_rows_figure(c, w) for _ in range(n)])
    table = DAILY if kind == "days" else PAY
    own = [x for x in _conditions_for(w, table) if x[0] == table]
    rows = RowsIn(
        table=table,
        subject=PLAYERS,
        within=c.pick(["question", "ever"]),
        filters=[_cond(c, *c.pick(own))] if c.chance(0.3) else [],
        having=having,
        present=c.chance(0.75),
    )
    if rows.within == "question" and c.chance(0.6):
        start, end = c.pick(PERIODS)
        if kind == "days" and c.chance(0.7):
            start = end = c.pick(sorted({day_of(r[0]) for r in w.rows[DAILY]}) or DAYS[:1])
        rows = rows.model_copy(update={"period": Period(start=start, end=end)})
    return _picked_by(c, w, rows, c.pick([PLAYERS, PLAYERS, PAY, LOGINS]), feats)


# ======================================================================================
# The time from one moment of a row to another (definition table expression.elapsed, D48)
# ======================================================================================

# The kinds drawn: between two times in any unit, between two days however written (a time, a
# date, a text, a parent's), each end chosen among several, to the day the question is asked of,
# in whole months or years of days far apart, months that end on other days among them,
# within a number of the row, a share of the rows no longer than so much, the question's rows
# kept by it, over an inner query's days; and each refusal, by both.
ELAPSED_KINDS = (
    "times",
    "days",
    "chosen",
    "today",
    "months",
    "number",
    "share",
    "rows",
    "over",
    "refused",
)
# Seconds apart that tell a whole unit from the one under it.
_APART = (
    0,
    1,
    59,
    60,
    61,
    119,
    120,
    600,
    3599,
    3600,
    3601,
    43_200,
    86_399,
    86_400,
    86_401,
    200_000,
)
_TIMES = ("ordered_at", "sent_at", "fixed_at")
# Days that tell a whole month, or year, from the one under it.
_FAR = (
    date(2024, 2, 29),
    date(2025, 2, 28),
    date(2025, 6, 30),
    date(2026, 1, 30),
    date(2026, 1, 31),
    date(2026, 2, 28),
    date(2026, 3, 31),
    date(2026, 4, 30),
    date(2026, 6, 30),
    date(2026, 7, 1),
)


def elapsed_world(c: Chooser, far: bool = False) -> World:
    """`expression_world`, its purchases holding three times of one order (ordered, sent,
    fixed: seconds to days apart, either way, the last two often none), a day due and a day
    billed as text. `far`: those days, and the orders, are months and years apart."""
    w = expression_world(c)
    form = c.pick(["iso", "compact", "iso_time"])
    write = {
        "iso": lambda d: d.isoformat(),
        "compact": lambda d: d.strftime("%Y%m%d"),
        "iso_time": lambda d: f"{d.isoformat()} {c.pick(['00:00:00', '09:30:00', '23:59:59'])}",
    }[form]

    def near(of: datetime) -> datetime | None:
        apart = timedelta(seconds=c.pick(_APART) * c.pick([1, 1, -1]))
        return c.pick([of + apart, of + apart, of + apart, None])

    rows = []
    for r in w.rows[PAY]:
        d = c.pick(_FAR if far else DAYS[:6])
        ordered = datetime(d.year, d.month, d.day, c.pick([0, 12, 23]), c.pick([0, 59]))
        due = c.pick([d, d + timedelta(days=1), d - timedelta(days=2), None])
        billed = c.pick([write(d), write(d + timedelta(days=c.pick([1, 3, -1]))), None])
        if far:
            due, billed = c.pick([*_FAR, None]), c.pick([*map(write, _FAR), None])
        rows.append((*r, ordered, near(ordered), near(ordered), due, billed))
    w.rows[PAY] = rows
    # How the text writes days is known where its values were sampled, else read either way.
    values = [write(DAYS[0])] if form == "iso_time" or c.chance(0.7) else []
    pay = w.snapshot.table(PAY)
    columns = [
        *pay.columns,
        *(_col(name, "timestamp", "time") for name in _TIMES),
        _col("due_on", "date", "time"),
        _col("billed", "string", "time", values=values),
    ]
    tables = [
        t.model_copy(update={"columns": columns}) if t.id == PAY else t for t in w.snapshot.tables
    ]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    w.features.add("elapsed")
    return w


def _when(column: str, table: str = PAY) -> Moment:
    return Moment(column=ColumnRef(table=table, column=column))


def _a_day(c: Chooser) -> Moment:
    """A moment of the row whose day is told: a time's, a date's, a text's, its player's."""
    return c.pick(
        [*(_when(n) for n in (*_TIMES, "due_on", "billed", "paid_on")), _when("signup_on", PLAYERS)]
    )


def _chosen_moment(c: Chooser, one: Callable[[], Moment], depth: int = 2) -> Moment:
    """One of two or three moments, one of them itself chosen among some at times."""
    kind = c.pick(["first_of", "latest_of", "earliest_of"])
    each = [
        _chosen_moment(c, one, depth - 1) if depth > 1 and c.chance(0.25) else one()
        for _ in range(c.int(2, 3))
    ]
    return Moment.model_validate({kind: each})


def _elapsed_time(c: Chooser, kind: str) -> ElapsedTime:
    """A time between two moments of a purchase, the two never one."""
    timed = lambda: _when(c.pick(_TIMES))  # noqa: E731
    if kind == "today":
        ends = [c.pick([Moment(today=True), Moment(day=c.pick(DAYS))]), _a_day(c)]
        if c.chance(0.3):
            open_still = Moment(first_of=[_a_day(c), Moment(today=True)])
            ends[0] = open_still
        unit = "day"
    elif kind == "months":
        ends, unit = [_a_day(c), _a_day(c)], c.pick(["month", "month", "year"])
        if c.chance(0.3):
            ends[0] = c.pick([Moment(today=True), Moment(day=c.pick(_FAR))])
        if c.chance(0.3):
            ends[1] = _chosen_moment(c, lambda: _a_day(c))
    elif kind == "days" or (kind == "chosen" and c.chance(0.4)):
        ends, unit = [_a_day(c), _a_day(c)], "day"
        if kind == "chosen":
            ends[c.int(0, 1)] = _chosen_moment(c, lambda: _a_day(c))
    else:
        ends, unit = [timed(), timed()], c.pick(["second", "minute", "hour", "day"])
        if kind == "chosen":
            ends[c.int(0, 1)] = _chosen_moment(c, timed)
    if ends[0] == ends[1]:
        ends[1] = _when("ordered_at" if ends[0] != _when("ordered_at") else "sent_at")
    start, end = ends if c.chance(0.5) else reversed(ends)
    return ElapsedTime(start=start, end=end, unit=unit, whole=c.chance(0.4))


# A length told from the one beside it, in each unit.
_LENGTHS = {
    "second": (0, 59, 60, 3600),
    "minute": (0, 1, 1.5, 10, 60),
    "hour": (0, 0.5, 1, 12),
    "day": (0, 1, 2),
    "month": (0, 1, 2, 12),
    "year": (0, 1, 2),
}


def _so_long(c: Chooser, e: ElapsedTime) -> ConditionTree:
    op = c.pick(["<=", "<", ">", ">=", "=", "!="])
    value = c.pick(_LENGTHS[e.unit]) * c.pick([1, 1, -1])
    return ConditionTree(
        compared=NumbersCompared(expression=Expression(elapsed=e), op=op, value=value)
    )


def elapsed_example(c: Chooser, kind: str | None = None) -> Example:
    """A question whose number of each purchase, or whose purchases, are of the time from one
    of its moments to another (D48)."""
    kind = kind or c.pick(ELAPSED_KINDS)
    w = elapsed_world(c, far=kind == "months")
    feats = set(w.features) | {f"elapsed.{kind}"}
    figure = lambda e, how=("sum", "avg", "min", "max"): Measure(  # noqa: E731
        table=PAY, aggregation=c.pick(list(how)), label="걸린 시간", expression=e
    )
    counted = Measure(table=PAY, aggregation="count", label="건수")
    if kind == "over":
        inner = InnerQuery(
            measures=[
                Measure(table=PAY, aggregation="min", column="ordered_at", label="처음"),
                Measure(table=PAY, aggregation="max", column="sent_at", label="마지막"),
                Measure(table=PAY, aggregation="max", column="due_on", label="기한"),
            ],
            dimensions=[
                Dimension(table=PAY, column="player_id", label="대상"),
                Dimension(table=PLAYERS, column="signup_on", label="가입일"),
            ],
        )
        ends = c.pick([("m0", "m1"), ("m1", "m0"), ("m0", "m2"), ("d1", "m0"), ("m2", "d1")])
        unit = c.pick(["hour", "minute", "day"]) if set(ends) == {"m0", "m1"} else "day"
        start, end = (_when(x, "over") for x in ends)
        between = ElapsedTime(start=start, end=end, unit=unit, whole=c.chance(0.4))
        again = figure(Expression(elapsed=between)).model_copy(update={"table": "over"})
        over: dict[str, Any] = {"over": inner, "measures": [again]}
        if c.chance(0.4):
            over["filters"] = [_so_long(c, between)]
        return Example(w, QuerySpec(answerable=True, **over), feats)
    spec: dict[str, Any] = {}
    if kind == "refused":
        amount, player = _when("amt"), _when("signup_on", PLAYERS)
        dated = c.pick([_when("due_on"), player, Moment(today=True), Moment(day=DAYS[0])])
        twice = c.pick([_when("sent_at"), Moment(first_of=[_when("sent_at"), _when("fixed_at")])])
        start, end, unit = c.pick(
            [
                (_when("ordered_at"), amount, "day"),
                (Moment(first_of=[_when("sent_at"), amount]), _when("ordered_at"), "hour"),
                (dated, _when("ordered_at"), c.pick(["hour", "minute", "second"])),
                (twice, twice.model_copy(), c.pick(["day", "minute"])),
                (Moment(today=True), Moment(day=TODAY), "day"),
            ]
        )
        spec["measures"] = [
            figure(Expression(elapsed=ElapsedTime(start=start, end=end, unit=unit)))
        ]
        return Example(w, QuerySpec(answerable=True, **spec), feats)
    drawn = {"number": "times", "share": "times", "rows": c.pick(["times", "days", "today"])}
    between = _elapsed_time(c, drawn.get(kind, kind))
    e = Expression(elapsed=between)
    if kind == "number":
        # Its number with others: over an hour's seconds, times the count, less another time.
        other = Expression(elapsed=_elapsed_time(c, "times"))
        e = c.pick(
            [
                Expression(op="/", left=e, right=Expression(number=c.pick([60, 3600, 24]))),
                _combined(c, e, _own_number(c), "*+-"),
                _combined(c, e, other, "+-"),
                Expression(op="/", left=_own_number(c), right=e),
            ]
        )
        spec["measures"] = [figure(e)]
    elif kind == "share":
        chosen = Case(
            branches=[CaseBranch(when=_so_long(c, between), then=Expression(number=1))],
            otherwise=c.pick([Expression(number=0), Expression(number=0), None, e]),
        )
        spec["measures"] = [figure(Expression(case=chosen), ("avg", "sum"))]
    elif kind == "rows":
        length = _so_long(c, between)
        kept = [ConditionTree(none_of=[length]) if c.chance(0.3) else length]
        if c.chance(0.3):  # one figure's own rows, beside every row's
            alone = Measure(table=PAY, aggregation="count", label="곁", filters=kept)
            spec["measures"] = [counted, alone]
        else:
            spec["filters"] = kept
            spec["measures"] = [counted, *([figure(e)] if c.chance(0.4) else [])]
    else:
        spec["measures"] = [figure(e)]
        if kind == "months" and c.chance(0.4):
            spec["filters"] = [_so_long(c, between)]
    if kind != "rows" and c.chance(0.3):
        spec["measures"].append(counted)
    if c.chance(0.5):
        by = c.pick([(PAY, "platform"), (PLAYERS, "country"), (PAY, "player_id")])
        spec["dimensions"] = [Dimension(table=by[0], column=by[1], label="기준")]
    if c.chance(0.25) and "filters" not in spec:
        t, column, k = c.pick(_conditions_for(w, PAY))
        spec["filters"] = [_cond(c, t, column, k)]
    if c.chance(0.3):
        spec["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<=", "!="]), value=1)]
    if c.chance(0.3):
        spec["sort"] = Sort(measure=0, lowest=c.chance(0.5))
    if c.chance(0.3):
        dated = ColumnRef(table=PAY, column=c.pick(["ordered_at", "due_on"]))
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 3), column=dated)
    return Example(w, QuerySpec(answerable=True, **spec), feats)


# ======================================================================================
# Conditions as a tree, a case, and labels (definition table cond.tree, expression.case,
# dim.labels, measure.labels: D36-D39)
# ======================================================================================

# The kinds drawn: an alternative across columns, a complement, numbers of the row compared
# (the question's and a figure's own), a figure's own tree, a case in a number of the row,
# rows broken down by labels, groups labelled by their figures; then each refusal.
CONDITION_KINDS = (
    "any_of",
    "none_of",
    "compared",
    "own",
    "case",
    "row_labels",
    "group_labels",
    "columns",
)
CONDITION_REFUSED = (
    "too_deep",
    "too_many",
    "grain",
    "row_on_group",
    "figure_on_row",
    "as_figure",
    "labels_fields",
    "entries_alternative",
    "columns_unlike",
)


def _leaf(c: Chooser, w: World) -> Condition:
    """A condition on a purchase's own column or its player's, of values its rows hold."""
    pick = c.int(0, 5)
    if pick == 0:
        return Condition(
            table=PAY, column="tier", op=c.pick(["=", "!=", "in"]), value=c.pick(["gold", "silver"])
        )
    if pick == 1:
        return _cond(c, PAY, "qty", "number")
    t, column, k = c.pick(_conditions_for(w, PAY))
    found = _cond(c, t, column, k)
    while found.value == []:  # an empty list asks nothing (refused as such elsewhere)
        found = _cond(c, t, column, k)
    return found


def _row_number(c: Chooser) -> Expression:
    """A number of the row: its own, or its player's, with a number, or a quotient."""
    own = _own_number(c)
    if c.chance(0.25):
        own = Expression(column=ColumnRef(table=PLAYERS, column="score"))
    if c.chance(0.2):
        return Expression(op="/", left=own, right=c.pick([_own_number(c), _number(c)]))
    return _combined(c, own, _number(c), "*+-") if c.chance(0.6) else own


def _compared(c: Chooser) -> ConditionTree:
    op = c.pick(["=", "!=", ">", ">=", "<", "<="])
    if c.chance(0.3):
        return ConditionTree(
            compared=NumbersCompared(expression=_row_number(c), op=op, other=_row_number(c))
        )
    value = c.pick([0, 1, 1.25, 2.5, -1, 3])
    return ConditionTree(compared=NumbersCompared(expression=_row_number(c), op=op, value=value))


# Two columns of a purchase's row of one kind (cond.columns, D36b): its country shipped to
# and its player's (an N:1 join), its budget and its amount or count, its days.
_LIKE_COLUMNS = (
    ((PAY, "ship_to"), (PLAYERS, "country")),
    ((PAY, "budget"), (PAY, "amt")),
    ((PAY, "qty"), (PAY, "budget")),
    ((PAY, "paid_on"), (PLAYERS, "signup_on")),
)
# And of two kinds: a text with a number, a number with a day (refused by both).
_UNLIKE_COLUMNS = (
    ((PAY, "ship_to"), (PAY, "amt")),
    ((PAY, "budget"), (PLAYERS, "signup_on")),
    ((PLAYERS, "country"), (PAY, "qty")),
)


def columns_world(c: Chooser) -> World:
    """`expression_world`, its purchases holding the country each is shipped to (a player's
    country or another) and a budget beside the amount."""
    w = expression_world(c)
    pay = w.snapshot.table(PAY)
    columns = [
        *pay.columns,
        _col("ship_to", "string", "code", values=["KR", "JP", "US"]),
        _col("budget", "decimal(10,2)", "measure"),
    ]
    w.rows[PAY] = [
        (
            *r,
            c.pick(["KR", "JP", "US", None]),
            c.pick([Decimal("0"), Decimal("1.00"), Decimal("3.00"), Decimal("12.50"), None]),
        )
        for r in w.rows[PAY]
    ]
    tables = [
        pay.model_copy(update={"columns": columns}) if t.id == PAY else t for t in w.snapshot.tables
    ]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    return w


def _two_columns(c: Chooser, pairs=_LIKE_COLUMNS) -> ConditionTree:
    (a, b) = c.pick(list(pairs))
    if c.chance(0.5):
        a, b = b, a
    return ConditionTree(
        columns=ColumnsCompared(
            column=ColumnRef(table=a[0], column=a[1]),
            op=c.pick(["=", "!=", ">", ">=", "<", "<="]),
            other=ColumnRef(table=b[0], column=b[1]),
        )
    )


def _tree(c: Chooser, w: World, kind: str, depth: int = 1, compared: float = 0.3) -> ConditionTree:
    """A group of 2-3 conditions, some groups of their own (to `depth` more)."""
    items: list[Condition | ConditionTree] = []
    for _ in range(c.int(2, 3)):
        if depth > 0 and c.chance(0.3):
            items.append(_tree(c, w, c.pick(["all_of", "any_of", "none_of"]), depth - 1, compared))
        elif c.chance(compared):
            items.append(_compared(c))
        else:
            items.append(_leaf(c, w))
    return ConditionTree.model_validate({kind: items})


def _across(c: Chooser, w: World) -> ConditionTree:
    """An alternative of conditions on two columns (one of them maybe the player's)."""
    first = _leaf(c, w)
    second = _leaf(c, w)
    while (second.table, second.column) == (first.table, first.column):
        second = _leaf(c, w)
    return ConditionTree(any_of=[first, second, *([_compared(c)] if c.chance(0.3) else [])])


def _case(c: Chooser, w: World) -> Expression:
    branches = [
        CaseBranch(
            when=c.pick([_leaf(c, w), _tree(c, w, c.pick(["any_of", "none_of"]), 0), _compared(c)]),
            then=c.pick([_number(c), _own_number(c), Expression(number=c.pick([0, 1, 2]))]),
        )
        for _ in range(c.int(1, 3))
    ]
    otherwise = c.pick([None, _number(c), Expression(number=0)])
    case = Expression(case=Case(branches=branches, otherwise=otherwise))
    return _combined(c, case, _own_number(c), "*+") if c.chance(0.3) else case


def _figure(c: Chooser, n: int) -> ConditionTree:
    i = c.int(0, n - 1)
    op = c.pick(["=", "!=", ">", ">=", "<", "<="])
    if n > 1 and c.chance(0.3):
        other = c.pick([j for j in range(n) if j != i])
        return ConditionTree(figure=MeasureCompare(measure=i, op=op, other=other))
    return ConditionTree(figure=MeasureCompare(measure=i, op=op, value=c.pick([0, 1, 2, 2.5, 10])))


def _figures_tree(c: Chooser, n: int) -> ConditionTree:
    if c.chance(0.4):
        return _figure(c, n)
    kind = c.pick(["all_of", "any_of", "none_of"])
    return ConditionTree.model_validate({kind: [_figure(c, n) for _ in range(c.int(2, 3))]})


def _labels(c: Chooser, when) -> Labels:
    words = ["높음", "보통", "HIGH RISK", "mid", "x"]
    branches = [LabelBranch(when=when(), label=words[i]) for i in range(c.int(1, 3))]
    return Labels(branches=branches, otherwise=c.pick([None, "NORMAL", "그 밖"]))


def _nested(c: Chooser, w: World, depth: int) -> ConditionTree:
    tree: Condition | ConditionTree = _leaf(c, w)
    for i in range(depth):
        tree = ConditionTree.model_validate(
            {("any_of" if i % 2 else "none_of"): [tree, _leaf(c, w)]}
        )
    assert isinstance(tree, ConditionTree)
    return tree


def condition_example(c: Chooser, kind: str | None = None) -> Example:
    """A question of purchases whose conditions are a tree (D36), whose number of the row is
    a case (D37), broken down by labels (D38) or labelled by its figures (D39); or one of
    their refusals (refused by both)."""
    kind = kind or c.pick([*CONDITION_KINDS, *CONDITION_REFUSED])
    if kind == "entries_alternative":
        return _entries_alternative(c)
    w = columns_world(c) if kind in ("columns", "columns_unlike") else expression_world(c)
    feats = set(w.features) | {f"condition.{kind}"}
    agg = c.pick(["count", "sum", "count_distinct", "max"])
    column = {"sum": "amt", "max": "price", "count_distinct": "player_id"}.get(agg)
    measures: list[Measure] = [Measure(table=PAY, aggregation=agg, column=column, label="n")]
    filters: list[Condition | ConditionTree] = []
    dimensions: list[Dimension] = []
    by = c.pick([(PAY, "platform"), (PLAYERS, "country"), (PAY, "tier"), (PAY, "player_id")])
    extra: dict[str, Any] = {}
    if kind == "any_of":
        filters.append(_across(c, w))
    elif kind == "none_of":
        filters.append(_tree(c, w, "none_of", depth=c.int(0, 2), compared=0.15))
    elif kind == "compared":
        filters.append(_compared(c) if c.chance(0.6) else _tree(c, w, "any_of", 1, 0.6))
    elif kind == "own":
        own = c.pick(
            [_across(c, w), _tree(c, w, "none_of", 1), _compared(c), _tree(c, w, "all_of")]
        )
        measures.append(
            Measure(
                table=PAY,
                aggregation=c.pick(["count", "sum"]),
                column=None,
                label="곁",
                filters=[own],
            )
        )
        if measures[1].aggregation == "sum":
            measures[1] = measures[1].model_copy(update={"column": "amt"})
    elif kind == "case":
        measures = [
            Measure(
                table=PAY,
                aggregation=c.pick(["sum", "avg", "min", "max"]),
                label="점수",
                expression=_case(c, w),
            )
        ]
    elif kind == "row_labels":
        when = lambda: c.pick([_leaf(c, w), _across(c, w), _compared(c), _tree(c, w, "none_of", 0)])  # noqa: E731
        dimensions.append(Dimension(table=PAY, label="구분", labels=_labels(c, when)))
    elif kind == "group_labels":
        measures.append(Measure(table=PAY, aggregation="sum", column="qty", label="합"))
        n = len(measures)
        measures.append(Measure(label="상태", labels=_labels(c, lambda: _figures_tree(c, n))))
        if c.chance(0.4):
            extra["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<=", "!="]), value=1)]
        if c.chance(0.5):  # the groups in the order of their labels (D55)
            by_label = OrderKey(measure=n, lowest=c.chance(0.4))
            extra["sort"] = _asked(c, n, 0, feats, by_label)
            if c.chance(0.3):
                extra["top"] = Top(n=c.int(1, 3), measure=c.int(0, n - 1))
    elif kind == "columns":
        place = c.int(0, 3)
        if place == 0:
            filters.append(_two_columns(c))
        elif place == 1:
            tree_kind = c.pick(["any_of", "none_of", "all_of"])
            items = [_two_columns(c), _leaf(c, w), *([_compared(c)] if c.chance(0.3) else [])]
            filters.append(ConditionTree.model_validate({tree_kind: items}))
        elif place == 2:
            measures.append(
                Measure(table=PAY, aggregation="count", label="곁", filters=[_two_columns(c)])
            )
        else:
            branch = CaseBranch(when=_two_columns(c), then=_own_number(c))
            otherwise = c.pick([None, Expression(number=0)])
            measures = [
                Measure(
                    table=PAY,
                    aggregation=c.pick(["sum", "max"]),
                    label="점수",
                    expression=Expression(case=Case(branches=[branch], otherwise=otherwise)),
                )
            ]
    elif kind == "columns_unlike":
        filters.append(_two_columns(c, _UNLIKE_COLUMNS))
    elif kind == "too_deep":
        filters.append(_nested(c, w, CONDITION_DEPTH + 1))
    elif kind == "too_many":
        filters.append(ConditionTree(any_of=[_leaf(c, w) for _ in range(CONDITION_NODES)]))
    elif kind == "grain":
        filters.append(ConditionTree(any_of=[_figure(c, 1), _leaf(c, w)]))
    elif kind == "row_on_group":
        when = lambda: c.pick([_leaf(c, w), _compared(c)])  # noqa: E731
        measures.append(Measure(label="상태", labels=_labels(c, when)))
    elif kind == "figure_on_row":
        dimensions.append(
            Dimension(table=PAY, label="구분", labels=_labels(c, lambda: _figure(c, 1)))
        )
    elif kind == "as_figure":
        measures.append(Measure(label="상태", labels=_labels(c, lambda: _figure(c, 1))))
        if c.chance(0.5):
            extra["top"] = Top(n=1, measure=1)
        else:
            extra["compare"] = [MeasureCompare(measure=1, op=">", value=1)]
    elif kind == "labels_fields":
        if c.chance(0.5):
            measures.append(
                Measure(
                    table=PAY,
                    aggregation="count",
                    label="상태",
                    labels=_labels(c, lambda: _figure(c, 1)),
                )
            )
        else:
            dimensions.append(
                Dimension(
                    table=PAY,
                    column="platform",
                    label="구분",
                    labels=_labels(c, lambda: _leaf(c, w)),
                )
            )
    else:
        raise ValueError(kind)
    grouped = kind in ("group_labels", "row_on_group", "as_figure", "labels_fields")
    if grouped or (kind != "row_labels" and c.chance(0.5)) or c.chance(0.25):
        dimensions.append(Dimension(table=by[0], column=by[1], label="기준"))
    if kind != "any_of" and c.chance(0.3):
        filters.append(_leaf(c, w))
    if kind in ("any_of", "none_of", "compared", "own") and c.chance(0.3):
        # An all_of written at the top: the same list once more.
        filters = [ConditionTree(all_of=filters)] if len(filters) > 1 else filters
    if c.chance(0.3):
        extra["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if "sort" not in extra and c.chance(0.3):
        extra["sort"] = Sort(measure=0, lowest=c.chance(0.5))
    elif "sort" not in extra and dimensions and c.chance(0.3):
        extra["sort"] = _asked(c, len(measures), len(dimensions), feats)
    spec = QuerySpec(
        answerable=True, measures=measures, filters=filters, dimensions=dimensions, **extra
    )
    return Example(w, spec, feats)


def _entries_alternative(c: Chooser) -> Example:
    """Entries (a value held day after day, the day it is entered) beside another condition
    in an alternative or a complement: no row's entries are read there (refused by both)."""
    w = _entered_members(world(c))
    entries = Condition(table=MEMBERS, column="active", op="=", value="1", reading="entries")
    other = Condition(table=MEMBERS, column="member_id", op="=", value=c.pick(["m1", "m2"]))
    tree = ConditionTree.model_validate({c.pick(["any_of", "none_of"]): [entries, other]})
    start, end = c.pick([p for p in MEMBER_PERIODS if p[0] == p[1]])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=MEMBERS, aggregation="count", label="든 수")],
        filters=[tree],
        period=Period(start=start, end=end),
    )
    return Example(w, spec, set(w.features) | {"condition.entries_alternative"})


# ======================================================================================
# Typed draws: each field read as each type it can take (oracle/coverage.py)
# ======================================================================================

TYPED_AGGS = ("min", "max", "count", "count_distinct", "first", "last", "median", "sum", "avg")
_AGG_TYPES = {
    "sum": ("number",),
    "avg": ("number",),
    "median": ("number",),
    "min": ("number", "text", "date", "timestamp", "text_date"),
    "max": ("number", "text", "date", "timestamp", "text_date"),
}
_ORDERED = ("number", "text", "date", "timestamp", "text_date")
_OPS = {
    "eq": ["=", "!=", "in", "not in"],
    "cmp": [">", ">=", "<", "<=", "between"],
    "like": ["like", "not like"],
    "null": ["is null", "is not null"],
}
_FAMILY_TYPES = {
    "eq": ("number", "text", "date", "timestamp", "text_date", "boolean"),
    "cmp": ("number", "date", "timestamp", "text_date"),
    "like": ("text",),
    "null": ("number", "text", "date", "timestamp", "text_date", "boolean"),
}


def typed_world(c: Chooser, form: str | None = None) -> World:
    """`world`, then a boolean of each purchase (drawn after it, so that the world of a
    seed is the same up to there); the purchases' day written as `form` when given."""
    w = world(c)
    form = form or c.pick(["date", "timestamp", "timestamp", "iso", "compact"])
    if w.pay_time != "partition" and form != w.pay_time:
        # The purchases' day written another way (a timestamp of the same day's hours).
        rows = []
        for r in w.rows[PAY]:
            d = day_of(r[0])
            if form == "date":
                when: Any = d
            elif form == "timestamp":
                when = datetime(d.year, d.month, d.day, c.pick([0, 9, 23]), c.pick([0, 30]))
            else:
                when = _text_day(d, form)
            rows.append((when, *r[1:]))
        w.rows[PAY] = rows
        w.features.discard(f"pay_time.{w.pay_time}")
        w.features.add(f"pay_time.{form}")
        w.pay_time = form
        kind = {"date": "date", "timestamp": "timestamp"}.get(form, "string")
        paid = _col("paid_on", kind, "time")
    else:
        paid = None
    gift = _col("gift", "boolean", "attribute")
    # The subject's columns of each type too: what a breakdown across tables reaches.
    held = [
        _col("vip", "boolean", "attribute"),
        _col("age", "bigint", "attribute"),
        _col("seen_at", "timestamp", "attribute"),
        _col("joined_txt", "string", "time"),
    ]

    def retyped(t: TableKnowledge) -> TableKnowledge:
        if t.id == PLAYERS:
            return t.model_copy(update={"columns": [*t.columns, *held]})
        if t.id != PAY:
            return t
        columns = [paid if paid is not None and x.name == "paid_on" else x for x in t.columns]
        return t.model_copy(update={"columns": [*columns, gift]})

    w.rows[PAY] = [(*r, c.pick([True, False, None])) for r in w.rows[PAY]]
    w.rows[PLAYERS] = [
        (
            *r,
            c.pick([True, False, None]),
            c.pick([20, 35, None]),
            c.pick([datetime(2026, 7, 5, 9, 0), datetime(2026, 7, 31, 23, 30), None]),
            c.pick(["2026-07-01", "2026-07-05", None]),
        )
        for r in w.rows[PLAYERS]
    ]
    tables = [retyped(t) for t in w.snapshot.tables]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    w.features.add("boolean")
    return w


def _kind(w: World, table: str, column: str) -> str:
    from oracle.coverage import kind_of

    return kind_of(w.snapshot, table, column) or "text"


def _columns(w: World, table: str, *, parents: bool) -> list[tuple[str, str, str]]:
    """(table, column, type) of `table`'s own columns, and its parents' when asked."""
    tables = [table] + ([PLAYERS] if parents and table != PLAYERS else [])
    if parents and table == PAY and w.composite:
        tables.append(SERVERS)
    return [
        (t, col.name, _kind(w, t, col.name)) for t in tables for col in w.snapshot.table(t).columns
    ]


def _by_type(c: Chooser, cols: list[tuple[str, str, str]]) -> tuple[str, str, str]:
    """A type first, then a column of it: each type as often as the others, however many
    columns of it a table has."""
    kind = c.pick(sorted({x[2] for x in cols}))
    return c.pick([x for x in cols if x[2] == kind])


def _typed_value(c: Chooser, w: World, table: str, column: str, kind: str) -> str:
    if kind == "number":
        return c.pick(["1", "2", "5"])
    if kind == "boolean":
        return c.pick(["true", "false"])
    if kind in ("date", "text_date"):
        return c.pick(["2026-07-01", "2026-07-05", "2026-07-31"])
    if kind == "timestamp":
        return c.pick(["2026-07-05 09:00:00", "2026-07-01 00:00:00"])
    values = {
        "platform": ["aos", "ios"],
        "status": ["PAID", "REFUND"],
        "country": ["KR", "JP"],
        "grade": ["VIP", "STD"],
        "test_yn": ["N", "Y"],
        "player_id": ["p1", "p2"],
        "server_nm": ["alpha", "beta"],
    }.get(column, ["a", "b"])
    return c.pick(values)


def _typed_condition(
    c: Chooser,
    w: World,
    table: str,
    feats: set[str],
    family: str | None = None,
    kind: str | None = None,
) -> Condition | None:
    family = family or c.pick(list(_OPS))
    cols = [x for x in _columns(w, table, parents=True) if x[2] in _FAMILY_TYPES[family]]
    cols = [x for x in cols if kind is None or x[2] == kind]
    if not cols:
        return None
    t, column, kind = _by_type(c, cols)
    op = c.pick(_OPS[family])
    feats.add(f"typed.condition.{family}.{kind}")
    if family == "null":
        return Condition(table=t, column=column, op=op, value="")
    if op in ("in", "not in"):
        return Condition(table=t, column=column, op=op, value=[_typed_value(c, w, t, column, kind)])
    if op == "between":
        low, high = sorted([_typed_value(c, w, t, column, kind) for _ in range(2)])
        return Condition(table=t, column=column, op=op, value=[low, high])
    if family == "like":
        return Condition(
            table=t, column=column, op=op, value=_typed_value(c, w, t, column, kind)[0] + "%"
        )
    return Condition(table=t, column=column, op=op, value=_typed_value(c, w, t, column, kind))


def _typed_measure(
    c: Chooser,
    w: World,
    table: str,
    feats: set[str],
    agg: str | None = None,
    kind: str | None = None,
    by_kind: str | None = None,
) -> Measure:
    agg = agg or c.pick(TYPED_AGGS)
    if kind == "rows":
        return Measure(table=table, aggregation="count", label=f"t{c.int(0, 999)}")
    allowed = _AGG_TYPES.get(agg)
    cols = [x for x in _columns(w, table, parents=False) if allowed is None or x[2] in allowed]
    cols = [x for x in cols if kind is None or x[2] == kind]
    if not cols:
        return Measure(table=table, aggregation="count", label=f"t{c.int(0, 999)}")
    _, column, kind = _by_type(c, cols)
    feats.add(f"typed.measure.{agg}.{kind}")
    by = None
    if agg in ("first", "last"):
        ordered = [x for x in _columns(w, table, parents=False) if x[2] in _ORDERED]
        ordered = [x for x in ordered if by_kind is None or x[2] == by_kind] or ordered
        by = _by_type(c, ordered)[1]
    return Measure(table=table, aggregation=agg, column=column, by=by, label=f"t{c.int(0, 999)}")


def _typed_dimension(
    c: Chooser,
    w: World,
    table: str,
    feats: set[str],
    kind: str | None = None,
    grain: bool | None = None,
    parents: bool = True,
) -> Dimension:
    cols = _columns(w, table, parents=parents)
    cols = [x for x in cols if kind is None or x[2] == kind] or cols
    t, column, kind = _by_type(c, cols)
    timed = kind in ("date", "timestamp", "text_date")
    if timed and (grain if grain is not None else c.chance(0.4)):
        grain = c.pick(["day", "week", "month", "year"])
        feats.add(f"typed.grain.{kind}")
        return Dimension(table=t, column=column, label=f"g_{column}", time_grain=grain)
    feats.add(f"typed.dimension.{kind}")
    return Dimension(table=t, column=column, label=f"by_{column}")


def _counted(spec: QuerySpec, w: World) -> str | None:
    """The table the spec's first measure counts."""
    for m in spec.measures:
        if m.metric:
            metric = next((x for x in w.snapshot.metrics if x.id == m.metric), None)
            if metric is not None:
                return metric.table
        if m.table and m.table != "over":
            return m.table
    return None


def _typed_over(c: Chooser, w: World, spec: QuerySpec, feats: set[str]) -> QuerySpec:
    """Typed fields under the inner query, and the outer one read over them."""
    inner = spec.over
    assert inner is not None
    table = next((m.table for m in inner.measures if m.table), PAY)
    what = c.pick(["measure", "measure", "dimension", "condition"])
    outer: dict[str, Any] = {}
    if what == "measure":
        m = _typed_measure(c, w, table, feats)
        index = len(inner.measures)
        inner = inner.model_copy(update={"measures": [*inner.measures, m]})
        if c.chance(0.6):
            outer["dimensions"] = [
                *spec.dimensions,
                Dimension(table="over", column=f"m{index}", label=f"by_m{index}"),
            ]
    elif what == "dimension":
        d = _typed_dimension(c, w, table, feats)
        if d.table != table:
            d = d.model_copy(update={"table": table, "column": "player_id"})
        index = len(inner.dimensions)
        inner = inner.model_copy(update={"dimensions": [*inner.dimensions, d]})
        if c.chance(0.6):
            outer["dimensions"] = [
                *spec.dimensions,
                Dimension(table="over", column=f"d{index}", label=f"by_d{index}"),
            ]
    else:
        cond = _typed_condition(c, w, table, feats)
        if cond is not None:
            inner = inner.model_copy(update={"filters": [*inner.filters, cond]})
    if c.chance(0.5):
        # A figure of the outer query over one of the inner outputs, of whatever type.
        names = [f"d{i}" for i in range(len(inner.dimensions))]
        names += [f"m{i}" for i in range(len(inner.measures))]
        column = c.pick(names)
        agg = c.pick(["min", "max", "count", "count_distinct", "median", "sum", "avg"])
        m = Measure(table="over", aggregation=agg, column=column, label=f"o_{agg}")
        feats.add(f"typed.over.{agg}")
        outer["measures"] = [*spec.measures, m]
    if c.chance(0.2):
        names = [f"d{i}" for i in range(len(inner.dimensions))]
        grain = c.pick(["day", "week", "month", "year"])
        d = Dimension(table="over", column=c.pick(names), label="o_t", time_grain=grain)
        outer["dimensions"] = [*outer.get("dimensions", spec.dimensions), d]
    return spec.model_copy(update={"over": inner, **outer})


def _typed_order(c: Chooser, spec: QuerySpec, feats: set[str]) -> QuerySpec:
    """A rank within groups, or groups kept by comparing a figure, on what is drawn."""
    base = [i for i, m in enumerate(spec.measures) if m.derive is None]
    if not base or not spec.dimensions:
        return spec
    if len(spec.dimensions) >= 2 and c.chance(0.5):
        feats.add("typed.top_per_group")
        per = TopPerGroup(
            dimension=c.int(0, len(spec.dimensions) - 1), n=c.int(1, 2), measure=c.pick(base)
        )
        return spec.model_copy(update={"top_per_group": per})
    if c.chance(0.5):
        feats.add("typed.compare")
        compare = MeasureCompare(measure=c.pick(base), op=c.pick([">", "<=", "!="]), value=2.0)
        return spec.model_copy(update={"compare": [compare]})
    feats.add("typed.top")
    return spec.model_copy(update={"top": Top(n=c.int(1, 3), lowest=c.chance(0.3))})


def typed_example(c: Chooser) -> Example:
    """A draw of one of the other strategies, then fields read as types drawn on purpose
    (a minimum of a date, a breakdown by a boolean, a range on a text date, a first value
    by a number, under an inner query or not)."""
    bases = ["example", "example", "example", "over", "over", "first_value_over", "ranged", "gap"]
    base = c.pick([*bases, *SHAPES])
    w = typed_world(c)
    if base == "example":
        drawn = example(c, w=w)
    elif base == "gap":
        feats0 = set(w.features) | {"shape.gap"}
        drawn = Example(w, _gap(c, w, feats0, any_time=True), feats0)
    elif base == "over":
        drawn = over_example(c, w=w)
    elif base == "first_value_over":
        drawn = first_value_over_example(c, w=w)
    elif base == "ranged":
        drawn = ranged_example(c, w=w)
    else:
        drawn = shaped_example(c, base, w=w)
    feats = drawn.features | w.features | {f"typed.{base}"}
    spec = drawn.spec
    for _ in range(c.int(2, 5)):
        if spec.over is not None:
            spec = _typed_over(c, w, spec, feats)
            continue
        if spec.funnel is not None:
            cond = _typed_condition(c, w, spec.funnel.table, feats)
            if cond is not None and cond.table == spec.funnel.table:
                steps = list(spec.funnel.steps)
                at = c.int(0, len(steps) - 1)
                steps[at] = steps[at].model_copy(update={"filters": [*steps[at].filters, cond]})
                spec = spec.model_copy(
                    update={"funnel": spec.funnel.model_copy(update={"steps": steps})}
                )
            continue
        table = _counted(spec, w)
        if table is None:
            break
        what = c.pick(["measure", "dimension", "condition", "condition", "order"])
        if what == "order":
            spec = _typed_order(c, spec, feats)
        elif what == "measure":
            m = _typed_measure(c, w, table, feats)
            same = (m.table, m.aggregation, m.column, m.by)
            if all(same != (x.table, x.aggregation, x.column, x.by) for x in spec.measures):
                spec = spec.model_copy(update={"measures": [*spec.measures, m]})
        elif what == "dimension":
            d = _typed_dimension(c, w, table, feats)
            if all(
                (d.table, d.column, d.time_grain) != (x.table, x.column, x.time_grain)
                for x in spec.dimensions
            ):
                spec = spec.model_copy(update={"dimensions": [*spec.dimensions, d]})
        else:
            cond = _typed_condition(c, w, table, feats)
            if cond is not None:
                spec = spec.model_copy(update={"filters": [*spec.filters, cond]})
    return Example(w, spec, feats)


def _single(c: Chooser, w: World, feats: set[str]) -> QuerySpec:
    """One table's figure, broken down or not, over a period or not: nothing else."""
    table = c.pick([PAY, PAY, PAY, LOGINS, DAILY])
    spec: dict[str, Any] = {"measures": [_measure(c, w, table, feats, allow_rows_in=False)]}
    if c.chance(0.6):
        spec["dimensions"] = [_dimension(c, w, table, feats, across=False)]
    if c.chance(0.5):
        start, end = c.pick(PERIODS)
        spec["period"] = Period(start=start, end=end)
    return QuerySpec(answerable=True, **spec)


# The strategies a shape's draw starts from.
def _shape_base(c: Chooser, w: World, shape: str) -> Example:
    feats = set(w.features) | {f"targeted.{shape}"}
    if shape in ("single", "rank", "compare", "derived", "across"):
        return Example(w, _single(c, w, feats), feats)
    if shape == "over":
        return c.pick([over_example, first_value_over_example])(c, w=w)
    if shape == "funnel":
        on = PAY if w.pay_time != "partition" and c.chance(0.7) else LOGINS
        return Example(w, _funnel(c, w, feats, table=on), feats)
    if shape == "gap":
        return Example(w, _gap(c, w, feats, any_time=True), feats)
    if shape in SHAPES:
        return shaped_example(c, shape, w=w)
    if shape == "rows_in" and c.chance(0.5):
        return ranged_example(c, w=w)
    return example(c, w=w)


def _inner_output(c: Chooser, w: World, spec: QuerySpec, kind: str, feats: set[str]):
    """An inner output (d…, m…) of `kind`, added to the inner query when there is none."""
    inner = spec.over
    assert inner is not None
    table = next((m.table for m in inner.measures if m.table), PAY)
    if kind == "number":
        m = Measure(table=table, aggregation=c.pick(["sum", "count", "max"]), label="n")
        if m.aggregation != "count":
            m = m.model_copy(update={"column": "amt" if table == PAY else None})
            if table != PAY:
                m = m.model_copy(update={"aggregation": "count"})
        name = f"m{len(inner.measures)}"
        return spec.model_copy(
            update={"over": inner.model_copy(update={"measures": [*inner.measures, m]})}
        ), name
    agg = (
        c.pick(["min", "max", "first", "last"]) if kind != "boolean" else c.pick(["first", "last"])
    )
    m = _typed_measure(c, w, table, feats, agg=agg, kind=kind)
    if m.aggregation == "count":
        return spec, None
    name = f"m{len(inner.measures)}"
    return spec.model_copy(
        update={"over": inner.model_copy(update={"measures": [*inner.measures, m]})}
    ), name


def targeted_example(c: Chooser, *targets: tuple[str, str, str, str]) -> Example:
    """A draw aimed at cells of one shape (oracle/coverage.py): a draw of the shape, in a
    world whose purchases hold the first cell's type, with each cell's field of its type
    added where it is read."""
    shape, field, kind, _ = targets[0]
    if field == "rows_in.choice":
        return two_subjects_example(c, kind)
    if field == "rows_in.own":
        return own_retention_example(c, kind != "undated", keyed=kind != "counted")
    if field == "rows_in.having":
        return population_example(c, agg=kind)
    if field == "rows_in.period":
        return population_example(c, days=kind)
    if field == "sense.period":
        return sense_example(c, kind, shape)
    if field == "sense.day":
        return day_sense_example(c, kind, shape)
    if field == "join.day":
        return joined_day_example(c, kind, shape)
    if field == "top_share":
        return top_share_example(c, kind=kind)
    if field == "family.combined":
        return partitioned_example(c, shape)
    form = {"timestamp": "timestamp", "date": "date"}.get(kind)
    if kind == "text_date":
        form = c.pick(["iso", "compact"])
    w = typed_world(c, form=form)
    drawn = _shape_base(c, w, shape)
    feats = drawn.features | {f"target.{t[1]}.{t[2]}" for t in targets}
    spec = drawn.spec
    table = _counted(spec, w) or (spec.funnel.table if spec.funnel else PAY)
    if shape == "rank" and spec.top_per_group is None and not spec.over:
        while len(spec.dimensions) < 2:
            spec = spec.model_copy(
                update={"dimensions": [*spec.dimensions, _typed_dimension(c, w, table, feats)]}
            )
        base = [i for i, m in enumerate(spec.measures) if m.derive is None] or [0]
        spec = spec.model_copy(
            update={"top_per_group": TopPerGroup(dimension=1, n=1, measure=c.pick(base))}
        )
    elif shape == "compare" and not spec.compare and spec.measures and not spec.over:
        if not spec.dimensions:
            spec = spec.model_copy(update={"dimensions": [_typed_dimension(c, w, table, feats)]})
        spec = spec.model_copy(update={"compare": [MeasureCompare(measure=0, op=">", value=1.0)]})
    elif shape == "derived" and spec.measures and not spec.over and not spec.funnel:
        spec = spec.model_copy(
            update={
                "measures": [*spec.measures, Measure(label="d", derive=Derived(op="share", of=0))]
            }
        )
    elif shape == "across" and spec.measures and not spec.over and not spec.funnel:
        # Two tables' figures meet on what both reach: the subject's columns, a time bucket.
        other = LOGINS if table != LOGINS else PAY
        shared = [d for d in spec.dimensions if d.table == PLAYERS or d.time_grain]
        spec = spec.model_copy(
            update={
                "measures": [*spec.measures, Measure(table=other, aggregation="count", label="x")],
                "dimensions": shared,
            }
        )
    for target in targets:
        spec = _aim(c, w, spec, target, table, feats)
    return Example(w, spec, feats)


def _aim(
    c: Chooser,
    w: World,
    spec: QuerySpec,
    target: tuple[str, str, str, str],
    table: str,
    feats: set[str],
) -> QuerySpec:
    """`spec` with the cell's field of its type added where it is read."""
    _, name, kind, where = target
    inner = where == "inner"
    if name.startswith("measure.") and name != "measure.by":
        agg = name.split(".", 1)[1]
        if inner and spec.over is not None:
            t = next((m.table for m in spec.over.measures if m.table), PAY)
            m = _typed_measure(c, w, t, feats, agg=agg, kind=kind)
            spec = spec.model_copy(
                update={"over": spec.over.model_copy(update={"measures": [*spec.over.measures, m]})}
            )
        elif spec.over is not None:
            if kind == "rows":
                column = None
            else:
                spec, column = _inner_output(c, w, spec, kind, feats)
            if kind == "rows" or column:
                m = Measure(table="over", aggregation=agg, column=column, label=f"o_{agg}")
                spec = spec.model_copy(update={"measures": [*spec.measures, m]})
        elif spec.funnel is None:
            m = _typed_measure(c, w, table, feats, agg=agg, kind=kind)
            same = (m.table, m.aggregation, m.column, m.by)
            if all(same != (x.table, x.aggregation, x.column, x.by) for x in spec.measures):
                spec = spec.model_copy(update={"measures": [*spec.measures, m]})
    elif name == "measure.by":
        agg = c.pick(["first", "last"])
        if spec.over is not None:
            t = next((m.table for m in spec.over.measures if m.table), PAY)
            m = _typed_measure(c, w, t, feats, agg=agg, by_kind=kind)
            spec = spec.model_copy(
                update={"over": spec.over.model_copy(update={"measures": [*spec.over.measures, m]})}
            )
        elif spec.funnel is None:
            m = _typed_measure(c, w, table, feats, agg=agg, by_kind=kind)
            spec = spec.model_copy(update={"measures": [*spec.measures, m]})
    elif name == "derive.running_total" and spec.over is not None:
        spec = _first_day_trend(c, spec, feats)
    elif name == "derive.share" and spec.over is not None:
        spec = _share_over(c, spec, feats)
    elif name.startswith("derive.") and spec.over is not None:
        # A figure of two outer ones (definition table D20): the first, over another outer count.
        measures = list(spec.measures)
        base = [i for i, m in enumerate(measures) if m.derive is None]
        rows = Measure(table="over", aggregation="count", label="전체")
        if len(base) < 2:
            same = [i for i in base if measures[i].model_copy(update={"label": "전체"}) == rows]
            if same:  # the outer rows counted already: over another of their figures
                rows = Measure(table="over", aggregation="max", column="m0", label="최대")
            measures.append(rows)
            base.append(len(measures) - 1)
        op = name.split(".", 1)[1]
        measures.append(Measure(label="o_d", derive=Derived(op=op, of=base[0], other=base[1])))
        spec = spec.model_copy(update={"measures": measures})
    elif name == "column.named" and spec.over is not None:
        # The outer figures' table left out, or the inner one's written beside them.
        inner_table = next((m.table for m in spec.over.measures if m.table), PAY)
        written = None if kind == "none" else inner_table
        feats.add("over.named")
        spec = spec.model_copy(
            update={
                "measures": [
                    m if m.metric or m.derive else m.model_copy(update={"table": written})
                    for m in spec.measures
                ]
            }
        )
    elif name == "dimension.grain_own" and spec.over is None and spec.funnel is None:
        # A time bucket and, beside it, its own column's raw value as a breakdown.
        d = _typed_dimension(c, w, table, feats, kind=kind, grain=True)
        if d.column and all((x.table, x.column) != (d.table, d.column) for x in spec.dimensions):
            raw = d.model_copy(update={"time_grain": None, "fill": False, "label": "o_raw"})
            feats.add("dimension.grain_own")
            spec = spec.model_copy(update={"dimensions": [*spec.dimensions, raw, d]})
    elif name.startswith("dimension"):
        grain = name == "dimension.grain"
        if inner and spec.over is not None:
            t = next((m.table for m in spec.over.measures if m.table), PAY)
            d = _typed_dimension(c, w, t, feats, kind=kind, grain=grain, parents=False)
            spec = spec.model_copy(
                update={
                    "over": spec.over.model_copy(update={"dimensions": [*spec.over.dimensions, d]})
                }
            )
        elif spec.over is not None:
            spec, column = _inner_output(c, w, spec, kind, feats)
            if column:
                d = Dimension(
                    table="over",
                    column=column,
                    label="o_d",
                    time_grain=c.pick(["day", "month"]) if grain else None,
                )
                spec = spec.model_copy(update={"dimensions": [*spec.dimensions, d]})
        elif spec.funnel is None:
            # Across tables, a breakdown both reach: the subject's (or a time bucket).
            on = PLAYERS if target[0] == "across" and not grain else table
            d = _typed_dimension(c, w, on, feats, kind=kind, grain=grain)
            if all(
                (d.table, d.column, d.time_grain) != (x.table, x.column, x.time_grain)
                for x in spec.dimensions
            ):
                spec = spec.model_copy(update={"dimensions": [*spec.dimensions, d]})
    elif name.startswith("condition."):
        family = name.split(".", 1)[1]
        if spec.funnel is not None:
            cond = _typed_condition(c, w, spec.funnel.table, feats, family=family, kind=kind)
            if cond is not None and cond.table == spec.funnel.table:
                steps = list(spec.funnel.steps)
                at = c.int(0, len(steps) - 1)
                steps[at] = steps[at].model_copy(update={"filters": [*steps[at].filters, cond]})
                spec = spec.model_copy(
                    update={"funnel": spec.funnel.model_copy(update={"steps": steps})}
                )
        elif spec.over is not None and c.chance(0.7):
            t = next((m.table for m in spec.over.measures if m.table), PAY)
            cond = _typed_condition(c, w, t, feats, family=family, kind=kind)
            if cond is not None:
                spec = spec.model_copy(
                    update={
                        "over": spec.over.model_copy(update={"filters": [*spec.over.filters, cond]})
                    }
                )
        elif spec.over is None:
            cond = _typed_condition(c, w, table, feats, family=family, kind=kind)
            if cond is not None:
                spec = spec.model_copy(update={"filters": [*spec.filters, cond]})
    elif name == "period":
        start, end = c.pick(PERIODS[:5])
        if spec.over is not None:
            if spec.over.period is None:
                spec = spec.model_copy(
                    update={
                        "over": spec.over.model_copy(
                            update={"period": Period(start=start, end=end)}
                        )
                    }
                )
        elif spec.period is None:
            spec = spec.model_copy(update={"period": Period(start=start, end=end)})
    elif name == "top" and spec.dimensions and spec.measures:
        spec = _typed_order(c, spec, feats)
    return spec


def two_subject_world(c: Chooser) -> World:
    """`typed_world`, then a game of each purchase and login: their rows point at two
    subjects, a player and a game (who a row elsewhere belongs to is then a choice)."""
    w = typed_world(c)
    games = _table(
        "o.games",
        [_col("game_id", "string", "identifier"), _col("genre", "string", "code")],
        role="dimension",
        key_columns=["game_id"],
        key_verified=True,
    )
    game = _col("game_id", "string", "identifier")
    tables = [
        t.model_copy(update={"columns": [*t.columns, game]}) if t.id in (PAY, LOGINS) else t
        for t in w.snapshot.tables
    ]
    joins = [
        *w.snapshot.joins,
        _join(PAY, "o.games", [("game_id", "game_id")], True),
        _join(LOGINS, "o.games", [("game_id", "game_id")], True),
    ]
    for table in (PAY, LOGINS):
        w.rows[table] = [(*r, c.pick(["g1", "g2"])) for r in w.rows[table]]
    w.rows["o.games"] = [("g1", "rpg"), ("g2", "fps")]
    w.snapshot = w.snapshot.model_copy(update={"tables": [*tables, games], "joins": joins})
    w.features.add("two_subjects")
    return w


EVENTS = "o.events"


def during_world(c: Chooser) -> World:
    """The base world with a table of periods (definition table during): each player's events, from
    a start day to an end day, some overlapping, some of no end, a test kind beside."""
    w = world(c)
    kind = "date" if c.chance(0.6) else "string"
    events = _table(
        EVENTS,
        [
            _col("player_id", "string", "identifier"),
            _col("kind", "string", "code"),
            _col("starts", kind, "time"),
            _col("ends", kind, "time"),
        ],
    )
    rows = []
    for pid in PLAYER_IDS:
        for _ in range(c.pick([0, 1, 2])):
            a, b = sorted([c.pick(DAYS), c.pick(DAYS)])
            end = None if c.chance(0.1) else b
            starts, ends = (a, end) if kind == "date" else (a.isoformat(), end and end.isoformat())
            rows.append((pid, c.pick(["sale", "pass", "test"]), starts, ends))
    w.rows[EVENTS] = rows
    joins = [*w.snapshot.joins, _join(EVENTS, PLAYERS, [("player_id", "player_id")], True)]
    w.snapshot = w.snapshot.model_copy(
        update={"tables": [*w.snapshot.tables, events], "joins": joins}
    )
    w.features.add("during")
    return w


def during_example(c: Chooser) -> Example:
    """Purchases inside their player's events (definition table during): counted once (no column of
    the events read) or once for each event (broken down by its kind)."""
    w = during_world(c)
    feats = set(w.features) | {"shape.during"}
    measure = c.pick(
        [
            Measure(table=PAY, aggregation="sum", column="amt", label="합"),
            Measure(table=PAY, aggregation="count", label="건수"),
            Measure(table=PAY, aggregation="count_distinct", column="player_id", label="대상"),
        ]
    )
    during = During(
        column=ColumnRef(table=PAY, column=w.pay_day_column),
        table=EVENTS,
        start="starts",
        end="ends",
        filters=[Condition(table=EVENTS, column="kind", op="!=", value="test")]
        if c.chance(0.4)
        else [],
    )
    dims = []
    if c.chance(0.5):
        dims.append(Dimension(table=EVENTS, column="kind", label="이벤트"))
        feats.add("during.each")
    if c.chance(0.3):
        dims.append(Dimension(table=PAY, column="platform", label="플랫폼"))
    spec: dict[str, Any] = {"measures": [measure], "dimensions": dims, "during": during}
    if c.chance(0.3):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if c.chance(0.2):
        spec["filters"] = [Condition(table=EVENTS, column="kind", op="=", value="sale")]
    return Example(w, QuerySpec(answerable=True, **spec), feats)


def two_subjects_example(c: Chooser, choice: str | None = None) -> Example:
    """Purchases of players (or games) with logins, or without: a player, a game or the
    rows counted name the subject, or two are equally near (refused, never chosen)."""
    w = two_subject_world(c)
    feats = set(w.features) | {"shape.rows_in", "rows_in.two_subjects"}
    named = [
        Measure(table=PAY, aggregation="count_distinct", column="player_id", label="n"),
        Measure(table=PAY, aggregation="count_distinct", column="game_id", label="n"),
    ]
    tied = [
        Measure(table=PAY, aggregation="count", label="n"),
        Measure(table=PAY, aggregation="sum", column="amt", label="n"),
    ]
    counted = c.pick({"named": named, "tied": tied}.get(choice or "", named + tied))
    ri = RowsIn(table=LOGINS, present=c.chance(0.6), within=c.pick(["question", "ever"]))
    spec: dict[str, Any] = {"measures": [counted], "rows_in": [ri]}
    if c.chance(0.4):
        # A breakdown by the game names it too: kept out of a tied draw.
        breakdowns = [Dimension(table=PAY, column="platform", label="플랫폼")]
        if choice != "tied":
            breakdowns.append(Dimension(table=PAY, column="game_id", label="게임"))
        spec["dimensions"] = [c.pick(breakdowns)]
    if c.chance(0.5):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    return Example(w, QuerySpec(answerable=True, **spec), feats)


def snapshot_day_example(c: Chooser) -> Example:
    """A daily snapshot's day written as a condition on its key (D4a, customer adv-008):
    one day or a range, on the question or on its figure, beside a breakdown or none; or
    a list of days, a day beside a period, a day for one figure of two (refused)."""
    w = world(c)
    days = sorted({r[0] for r in w.rows[DAILY]}) or ["2026-07-01"]
    on = c.pick(["one", "range", "list", "beside_period", "one_figure"])
    if on == "range":
        cond = Condition(table=DAILY, column="base_dt", op="between", value=[days[0], days[-1]])
    elif on == "list":
        cond = Condition(table=DAILY, column="base_dt", op="in", value=[*days[:2], "2026-06-30"])
    else:
        cond = Condition(table=DAILY, column="base_dt", op="=", value=c.pick(days))
    aggregation, column = c.pick(
        [("count", None), ("count_distinct", "player_id"), ("sum", "level")]
    )
    counted = Measure(table=DAILY, aggregation=aggregation, column=column, label="n")
    spec: dict[str, Any] = {"measures": [counted]}
    if c.chance(0.5) or on == "one_figure":
        spec["measures"] = [counted.model_copy(update={"filters": [cond]})]
    else:
        spec["filters"] = [cond]
    if on == "one_figure":
        spec["measures"].append(Measure(table=DAILY, aggregation="count", label="m"))
    if on == "beside_period":
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if c.chance(0.4):
        spec["dimensions"] = [Dimension(table=DAILY, column="grade", label="등급")]
    feats = set(w.features) | {"shape.snapshot", f"snapshot_day.{on}"}
    return Example(w, QuerySpec(answerable=True, **spec), feats)


def _with_members(c: Chooser, w: World) -> World:
    """A daily snapshot of members with no parent: its subject is itself, its key (day,
    member) less the day (D8 own subject; a user master of a game, keyed by its day and
    its user). Its rows span two months, some members active again the next. In every
    world, so it meets every other construct."""
    members = _table(
        MEMBERS,
        [
            _col("base_dt", "string", "time", partition_key=True),
            _col("member_id", "string", "identifier"),
            _col("active", "bigint", "measure"),
        ],
        role="snapshot",
        temporal_partition_keys=["base_dt"],
        latest_partition={"base_dt": "2026-07-31"},
        earliest_partition={"base_dt": "2026-06-01"},
        key_columns=["base_dt", "member_id"],
        key_verified=True,
    )
    rows = []
    for m in [f"m{i}" for i in range(c.pick([3, 5, 8]))]:
        for day in sorted({date(2026, 6, c.pick([1, 9, 20, 30])), date(2026, 6, 15)}):
            rows.append((day.isoformat(), m, c.pick([0, 1, 1])))
        if c.chance(0.5):
            rows.append((date(2026, 7, c.pick([1, 15, 31])).isoformat(), m, c.pick([0, 1])))
    w.rows[MEMBERS] = rows
    w.snapshot = w.snapshot.model_copy(update={"tables": [*w.snapshot.tables, members]})
    return w


def own_subject_world(c: Chooser) -> World:
    """`world`, read for its members' own subject."""
    w = world(c)
    w.features.add("own_subject")
    return w


def _unkeyed_members(w: World) -> World:
    """The members' table with its key not verified (a table of rows of who did what,
    not keyed by its day and member): no own key, its subject the member a figure counts
    (definition table rows_in.own, counted)."""
    members = w.snapshot.table(MEMBERS)
    unkeyed = members.model_copy(update={"key_verified": False})
    tables = [unkeyed if t.id == MEMBERS else t for t in w.snapshot.tables]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    w.features.add("own_counted")
    return w


# Definition table family.combined: the purchases cut in two copies of one table, a family a person
# confirmed is one population in parts. The shapes a combined read is drawn in.
PAY_COPY = "o.pay_b"
COMBINED_SHAPES = ("single", "derived", "across", "rows_in")


def split_pay(c: Chooser, w: World) -> World:
    """`w` with its purchases cut in two tables of one shape: each player's rows in one of
    them (a row of no player in either), the same columns, partitions and joins, and the
    family confirmed partitioned with a measurement saying so. Read combined, the rows are
    the purchases as drawn: whatever the spec asks of them, the same answer."""
    pay = w.snapshot.table(PAY)
    copy = pay.model_copy(update={"id": PAY_COPY, "name": "pay_b"})
    players = sorted({r[1] for r in w.rows[PAY] if r[1] is not None})
    there = {p for p in players if c.chance(0.5)}
    moved = [r[1] in there or (r[1] is None and c.chance(0.5)) for r in w.rows[PAY]]
    w.rows[PAY_COPY] = [r for r, m in zip(w.rows[PAY], moved, strict=True) if m]
    w.rows[PAY] = [r for r, m in zip(w.rows[PAY], moved, strict=True) if not m]
    joins = [
        *w.snapshot.joins,
        *(
            j.model_copy(update={"id": f"{PAY_COPY}->{j.parent_table}", "child_table": PAY_COPY})
            for j in w.snapshot.joins
            if j.child_table == PAY
        ),
    ]
    measured = FamilyPartition(
        members=[PAY, PAY_COPY],
        key="player_id",
        held={PAY: 30, PAY_COPY: 30},
        shared=0,
        run="oracle",
    )
    w.snapshot = w.snapshot.model_copy(
        update={
            "tables": [*w.snapshot.tables, copy],
            "joins": joins,
            "partitioned_families": [measured],
        }
    )
    w.features.add("family.combined")
    return w


def partitioned_example(c: Chooser, shape: str | None = None) -> Example:
    """A spec of `shape` (one of COMBINED_SHAPES, else any) reading the purchases, asked
    combined over the purchases cut in two (split_pay)."""
    w = world(c)
    for _ in range(8):
        if shape == "rows_in":
            drawn = ranged_example(c, w=w)
        elif shape is not None:
            drawn = _shape_base(c, w, shape)
        else:
            drawn = example(c, w=w)
        if PAY in drawn.spec.model_dump_json():
            break
    spec = drawn.spec
    if PAY not in spec.model_dump_json():
        # Eight draws of no purchases (the grammar's other tables): a figure of them.
        spec = QuerySpec(
            answerable=True,
            measures=[Measure(table=PAY, aggregation="sum", column="amt", label="n")],
        )
    if shape == "derived" and spec.measures and not spec.over and not spec.funnel:
        spec = spec.model_copy(
            update={
                "measures": [*spec.measures, Measure(label="d", derive=Derived(op="share", of=0))]
            }
        )
    elif shape == "across" and spec.measures and not spec.over and not spec.funnel:
        shared = [d for d in spec.dimensions if d.table == PLAYERS or d.time_grain]
        spec = spec.model_copy(
            update={
                "measures": [*spec.measures, Measure(table=LOGINS, aggregation="count", label="x")],
                "dimensions": shared,
            }
        )
    w = split_pay(c, drawn.world)
    combined = [PAY] if PAY in spec.model_dump_json() else []
    feats = drawn.features | {"family.combined"}
    return Example(w, spec.model_copy(update={"combined": combined}), feats)


def own_retention_example(
    c: Chooser, dated: bool | None = None, keyed: bool | None = None
) -> Example:
    """Of a month's members (active, or all), how many have rows of the same table the
    next month (or not): rows_in on the counted table itself, its subject its own key less
    its day, or (`keyed` False: no key verified) the member it counts. With no date to
    read the rows by (`dated` False), it asks nothing (refused by both)."""
    w = own_subject_world(c)
    active = Condition(table=MEMBERS, column="active", op="=", value="1")
    dated = c.chance(0.85) if dated is None else dated
    ri = RowsIn(
        table=MEMBERS,
        present=c.chance(0.7),
        filters=[active] if c.chance(0.6) else [],
        **(
            {"date": "base_dt", "of": ColumnRef(table=MEMBERS, column="base_dt"), "grain": "month"}
            if dated
            else {}
        ),
    )
    counted = Measure(table=MEMBERS, aggregation="count_distinct", column="member_id", label="n")
    kept = counted.model_copy(update={"rows_in": [ri], "label": "다음 달"})
    spec: dict[str, Any] = {
        "measures": [counted, kept] if c.chance(0.6) else [kept],
        "period": Period(start=date(2026, 6, 1), end=date(2026, 6, 30)),
    }
    if c.chance(0.5):
        spec["filters"] = [active]
    if len(spec["measures"]) == 2 and c.chance(0.5):
        spec["measures"].append(Measure(label="비율", derive=Derived(op="ratio", of=1, other=0)))
    # Drawn last: the draws before it are those of the examples recorded before it.
    if not (c.chance(0.7) if keyed is None else keyed):
        w = _unkeyed_members(w)
    feats = set(w.features) | {"shape.rows_in", "rows_in.own_subject"}
    return Example(w, QuerySpec(answerable=True, **spec), feats)


# The kinds of a period asked of a daily snapshot's own figure (definition table
# sense.snapshot_period): split by its day, distinct values of any day, along another of
# its dates (snap.as_of), and its days' states added up (refused).
SENSE_KINDS = ("day", "distinct", "first", "summed")
FIRST_ON = "first_active_on"
MEMBER_PERIODS = [
    (date(2026, 6, 1), date(2026, 6, 30)),
    (date(2026, 6, 10), date(2026, 6, 20)),
    (date(2026, 6, 1), date(2026, 7, 31)),
    (date(2026, 7, 1), date(2026, 7, 31)),
    (date(2026, 5, 20), date(2026, 6, 10)),  # begins before the first partition
    (date(2026, 6, 15), date(2026, 6, 15)),
]


def _first_dated_members(w: World) -> World:
    """The members' snapshot with the day each member was first active, as each day's
    row states it: empty until then, the same day from then on (a first payment day)."""
    members = w.snapshot.table(MEMBERS)
    first: dict[str, str] = {}
    for base_dt, member, active in sorted(w.rows[MEMBERS]):
        if active == 1:
            first.setdefault(member, base_dt)
    rows = [
        (
            base_dt,
            member,
            active,
            date.fromisoformat(first[member]) if first.get(member, "9") <= base_dt else None,
        )
        for base_dt, member, active in w.rows[MEMBERS]
    ]
    dated = members.model_copy(
        update={"columns": [*members.columns, _col(FIRST_ON, "date", "time")]}
    )
    tables = [dated if t.id == MEMBERS else t for t in w.snapshot.tables]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    w.rows = {**w.rows, MEMBERS: rows}
    return w


def _bucket_drawn(c: Chooser, shape: str | None) -> str | None:
    """A time bucket of the snapshot's day, as the shape aimed at asks (none, or one)."""
    if shape == "single":
        return None
    return c.pick(["week", "month"]) if shape == "derived" else c.pick([None, "week", "month"])


def sense_example(c: Chooser, kind: str | None = None, shape: str | None = None) -> Example:
    """What happened over a period asked of a daily snapshot's own figure (time_sense
    period, definition table sense.snapshot_period): answered split by its day (a), as distinct
    values of any day (b), along another of its dates on one day (c, snap.as_of), and
    refused where its days' states are added up. `shape`: the plan's shape aimed at (no
    time bucket: single; a time bucket: derived; another figure table's days: across)."""
    w = _first_dated_members(world(c))
    kind = kind or c.pick(SENSE_KINDS)
    feats = set(w.features) | {"shape.sense", f"sense.{kind}"}
    across = shape == "across"
    on_members = not across and (kind == "first" or c.chance(0.5))
    table = MEMBERS if on_members else DAILY
    subject, value = ("member_id", "active") if on_members else ("player_id", "level")
    start, end = c.pick(MEMBER_PERIODS if on_members else PERIODS[:6])
    period = Period(start=start, end=end)
    sense = "period"
    dimensions: list[Dimension] = []
    filters: list[Condition] = []
    if c.chance(0.4):
        filters.append(
            Condition(table=MEMBERS, column="active", op="=", value="1")
            if on_members
            else Condition(table=DAILY, column="grade", op="=", value=c.pick(["VIP", "STD"]))
        )
    extra: list[Measure] = []
    if kind == "day":
        agg = c.pick(["sum", "avg", "max", "count", "count_distinct"])
        column = subject if agg == "count_distinct" else None if agg == "count" else value
        measure = Measure(table=table, aggregation=agg, column=column, label="n")
        if across or (shape is None and not on_members and c.chance(0.25)):
            # Met along another figure table's time, day by day (the time axis).
            dimensions.append(
                Dimension(table=LOGINS, column="login_on", label="일", time_grain="day")
            )
            extra.append(Measure(table=LOGINS, aggregation="count", label="접속"))
            filters = []  # a condition both tables reach is not this draw's
        else:
            dimensions.append(
                Dimension(table=table, column="base_dt", label="일", time_grain="day")
            )
    elif kind == "distinct":
        measure = Measure(table=table, aggregation="count_distinct", column=subject, label="n")
        grain = _bucket_drawn(c, shape)
        if grain:
            dimensions.append(
                Dimension(table=table, column="base_dt", label="기간", time_grain=grain)
            )
    elif kind == "first":
        agg = c.pick(["count", "count_distinct"])
        column = subject if agg == "count_distinct" else None
        measure = Measure(table=MEMBERS, aggregation=agg, column=column, label="처음")
        if shape == "derived" or (shape is None and c.chance(0.3)):
            dimensions.append(
                Dimension(table=MEMBERS, column=FIRST_ON, label="첫날", time_grain="week")
            )
        else:
            period = period.model_copy(update={"column": ColumnRef(table=MEMBERS, column=FIRST_ON)})
        sense = "period" if shape else c.pick(["period", "period", "unstated"])
    else:
        agg = c.pick(["sum", "avg", "count"])
        column = None if agg == "count" else value
        measure = Measure(table=table, aggregation=agg, column=column, label="n")
        grain = c.pick([None, "week", "month"])
        if grain:
            dimensions.append(
                Dimension(table=table, column="base_dt", label="기간", time_grain=grain)
            )
        sense = "period" if shape else c.pick(["period", "period", "to_date"])
    spec = QuerySpec(
        answerable=True,
        measures=[measure, *extra],
        dimensions=dimensions,
        filters=filters,
        period=period,
        time_sense=sense,
    )
    return Example(w, spec, feats)


# The kinds of a day's state asked of what happened (definition table sense.event_day): an event
# table's own figure, and a daily snapshot's entries, where the question's grain is a
# day (one day, or a time bucket of a day); and either over several days with no day
# grain (refused).
DAY_SENSE_KINDS = ("event_day", "entries_day", "event_days")


def _entered_members(w: World) -> World:
    """The members' snapshot whose `active` is a lifecycle: 1 a state held day after day
    once entered, 0 a day's transition (so a condition on 1 is read as its entries)."""
    members = w.snapshot.table(MEMBERS)
    held = {
        "1": ValueDynamics(kind="sticky", held_share=0.99, pairs=7),
        "0": ValueDynamics(kind="transition", held_share=0.0, pairs=7),
    }
    columns = [
        c.model_copy(update={"value_dynamics": held}) if c.name == "active" else c
        for c in members.columns
    ]
    lifecycle = members.model_copy(update={"columns": columns})
    tables = [lifecycle if t.id == MEMBERS else t for t in w.snapshot.tables]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    return w


def day_sense_example(c: Chooser, kind: str | None = None, shape: str | None = None) -> Example:
    """A day's state (time_sense day_state) asked of what happened (definition table
    sense.event_day): an event table's own figure or a daily snapshot's entries, answered
    as that day's events where the question's grain is a day (a period of one day, or a
    time bucket of a day on its date or another figure table's time), refused over
    several days with no day grain. `shape`: the plan's shape aimed at (one day: single;
    a day bucket: derived; another figure table's days: across)."""
    kind = kind or c.pick(DAY_SENSE_KINDS)
    w = _entered_members(world(c))
    feats = set(w.features) | {"shape.sense", f"sense.{kind}"}
    across = shape == "across"
    entries = kind == "entries_day" or (kind == "event_days" and not across and c.chance(0.3))
    dimensions: list[Dimension] = []
    filters: list[Condition] = []
    extra: list[Measure] = []
    if entries:
        table, time = MEMBERS, "base_dt"
        agg = c.pick(["count", "count_distinct"])
        measure = Measure(
            table=MEMBERS,
            aggregation=agg,
            column="member_id" if agg == "count_distinct" else None,
            label="든 수",
        )
        filters.append(
            Condition(table=MEMBERS, column="active", op="=", value="1", reading="entries")
        )
        periods = MEMBER_PERIODS
    else:
        table = c.pick([PAY, LOGINS])
        time = _time_column(w, table)
        if table == PAY:
            agg = c.pick(["sum", "count", "count_distinct", "max"])
            column = {"sum": "amt", "max": "amt", "count_distinct": "player_id"}.get(agg)
        else:
            agg = c.pick(["count", "count_distinct"])
            column = "player_id" if agg == "count_distinct" else None
        measure = Measure(table=table, aggregation=agg, column=column, label="n")
        if c.chance(0.4):
            on, name, of = c.pick(_conditions_for(w, table))
            filters.append(_cond(c, on, name, of))
        periods = PERIODS
    several = [p for p in periods if p[0] < p[1]]
    one = [p for p in periods if p[0] == p[1]] or [(DAYS[0], DAYS[0])]
    if kind == "event_days":
        start, end = c.pick(several)
        grain = c.pick([None, "week", "month"])
        if grain:
            dimensions.append(Dimension(table=table, column=time, label="기간", time_grain=grain))
    elif not entries and (across or (shape is None and c.chance(0.2))):
        # Met along another figure table's time, day by day (the time axis).
        start, end = c.pick(several)
        other = LOGINS if table == PAY else PAY
        dimensions.append(
            Dimension(table=other, column=_time_column(w, other), label="일", time_grain="day")
        )
        extra.append(Measure(table=other, aggregation="count", label="곁"))
        filters = []  # a condition both tables reach is not this draw's
    elif shape == "derived" or (shape is None and c.chance(0.5)):
        start, end = c.pick(several)
        dimensions.append(Dimension(table=table, column=time, label="일", time_grain="day"))
    else:
        start, end = c.pick(one)
    spec = QuerySpec(
        answerable=True,
        measures=[measure, *extra],
        dimensions=dimensions,
        filters=filters,
        period=Period(start=start, end=end),
        time_sense="day_state",
    )
    return Example(w, spec, feats)


# The kinds of what happened asked beside a day's state (definition table sense.event_day): from a
# first day to a last, beside a snapshot's figure of one day (read); with no first or no last day,
# or of the days of what its rows belong to; beside no figure of a snapshot's; beside one of several
# days; and over a period of the question that the days of one of the two are not all of (the four
# refused).
BESIDE_STATE_KINDS = ("days", "open", "alone", "summed", "outside")
# How the players' levels are kept: a partition for each day, a row for each day the table has as a
# column like any other, or one row of each player as they are now.
KEPT_AS = ("partitions", "days", "now")


def _levels_kept(w: World, kept: str) -> World:
    """A world whose daily snapshot of players' levels is kept so (KEPT_AS)."""
    if kept == "partitions":
        return w
    daily, rows = w.snapshot.table(DAILY), w.rows[DAILY]
    if kept == "days":
        character, key = "periodic", ["base_dt", "player_id"]
        columns = [_col("base_dt", "date", "time"), *daily.columns[1:]]
        rows = [(day_of(r[0]), *r[1:]) for r in rows]
    else:
        character, key = "current_state", ["player_id"]
        columns = daily.columns[1:]
        rows = list({r[1]: r[1:] for r in rows}.values())
    table = daily.model_copy(
        update={
            "temporal_partition_keys": [],
            "latest_partition": {},
            "earliest_partition": {},
            "columns": columns,
            "time_character": character,
            "grain_columns": key,
            "key_columns": key,
        }
    )
    tables = [table if t.id == DAILY else t for t in w.snapshot.tables]
    snapshot = w.snapshot.model_copy(update={"tables": tables})
    return replace(w, snapshot=snapshot, rows={**w.rows, DAILY: rows})


def _on_days(w: World, table: str, op: str, *days: date) -> Condition:
    """A condition on the days of a table's own date (of the players', the day they joined)."""
    column = "signup_on" if table == PLAYERS else _time_column(w, table)
    form = "compact" if table == PAY and w.pay_time == "compact" else "iso"
    written = [_text_day(d, form) for d in days]
    return Condition(
        table=table, column=column, op=op, value=written if len(written) > 1 else written[0]
    )


def _levels(c: Chooser, w: World, kept: str, days: Sequence[date], *, by_period: bool) -> Measure:
    """The players' levels of one of some days, by how they are kept: with a period, a partitioned
    snapshot is counted on one day of it (D5), and with none it is read on its newest."""
    agg = "count" if kept == "partitions" and by_period else c.pick(["sum", "count", "max"])
    levels = Measure(
        table=DAILY, aggregation=agg, column=None if agg == "count" else "level", label="s"
    )
    if kept != "days":
        return levels
    if c.chance(0.3):
        # One player's first or last, of the period's days or of those from a day on or until one.
        agg = c.pick(["last", "first"])
        picked = [Condition(table=DAILY, column="player_id", op="=", value="p1")]
        if not by_period:
            picked.append(_on_days(w, DAILY, "<=" if agg == "last" else ">=", c.pick(days)))
        last = {"aggregation": agg, "column": "level", "by": "base_dt", "filters": picked}
        return levels.model_copy(update=last)
    return levels.model_copy(update={"filters": [_on_days(w, DAILY, "=", c.pick(days))]})


def _levels_summed(c: Chooser, w: World, kept: str, *, by_period: bool) -> Measure:
    """The players' levels of several days, added up over them: those of a period, of days its own
    condition keeps, or of none in particular where a day is a column like any other."""
    agg = c.pick(["sum", "max"] if kept == "partitions" and by_period else ["sum", "count", "max"])
    several = [_on_days(w, DAILY, "between", *sorted(c.subset(DAYS[:6], 2, 2)))]
    return Measure(
        table=DAILY,
        aggregation=agg,
        column=None if agg == "count" else "level",
        label="s",
        filters=c.pick([[], several]) if kept == "days" else [],
    )


def beside_state_example(c: Chooser, kind: str) -> Example:
    """A day's state (time_sense day_state) asked of what happened beside a snapshot's figure
    (definition table sense.event_day, BESIDE_STATE_KINDS): purchases or logins over the question's
    period or the days their own conditions keep, or a daily snapshot's entries over the period."""
    kept = c.pick(KEPT_AS if kind != "outside" else KEPT_AS[:2])
    w = _levels_kept(_entered_members(world(c)), kept)
    feats = set(w.features) | {"shape.sense", f"sense.beside_{kind}", f"kept.{kept}"}
    summed = kind == "summed"
    # Levels of no days are of none of a period's, and those a partition a day of several in one.
    by_period = (summed and kept != "days") or (kept != "now" and c.chance(0.4))
    start, end = c.pick([p for p in PERIODS if p[0] < p[1]])
    period: Period | None = Period(start=start, end=end)
    filters: list[Condition] = []
    entries = by_period and kind not in ("open", "outside") and c.chance(0.3)
    if entries:
        entered = Condition(table=MEMBERS, column="active", op="=", value="1", reading="entries")
        flow = Measure(table=MEMBERS, aggregation="count", label="n", filters=[entered])
    else:
        table = c.pick([PAY, LOGINS])
        agg = c.pick(["count", "sum"]) if table == PAY else "count"
        flow = Measure(
            table=table, aggregation=agg, column="amt" if agg == "sum" else None, label="n"
        )
    own = [
        [_on_days(w, flow.table, ">=", start), _on_days(w, flow.table, "<=", end)],
        [_on_days(w, flow.table, ">", start), _on_days(w, flow.table, "<", end)],
        [_on_days(w, flow.table, "between", start, end)],
        [_on_days(w, flow.table, "=", start)],
    ]
    if kind == "open":
        # No first day, no last, neither; or both of the day the player of each row joined.
        joined = ColumnRef(table=PLAYERS, column="signup_on")
        period = Period(start=start, end=end, column=joined)
        own = [
            [_on_days(w, flow.table, "<=", end)],
            [_on_days(w, flow.table, ">=", start)],
            [],
            [_on_days(w, PLAYERS, "between", start, end)],
        ]
    within = [d for d in DAYS if start <= d <= end]
    if summed:
        state = _levels_summed(c, w, kept, by_period=by_period)
    else:
        state = _levels(c, w, kept, within if by_period else DAYS[:4], by_period=by_period)
    if not by_period or (kind == "days" and not entries and c.chance(0.3)):
        flow = flow.model_copy(update={"filters": c.pick(own)})
    if not by_period:
        period = None
    if kind == "outside":
        # What happened in all the days, and the last of them the question's own: its period, or
        # the day of a partition; or what happened in a period, beside the level before it.
        state = Measure(table=DAILY, aggregation="count", label="s")
        flow = flow.model_copy(update={"filters": c.pick([own[0], own[2]])})
        way = c.pick(["period", "partition" if kept == "partitions" else "before"])
        period = Period(start=end, end=end) if way == "period" else None
        if way == "partition":
            filters = [_on_days(w, DAILY, "=", end)]
        elif way == "before":
            before = [_on_days(w, DAILY, "=", start - timedelta(days=1))]
            state = state.model_copy(update={"filters": before})
            flow = flow.model_copy(update={"filters": []})
            period = Period(start=start, end=end)
    figures = [state, flow]
    if kind == "alone":
        # Beside nothing, itself again, or the players themselves (whose rows are of no day).
        players = Measure(table=PLAYERS, aggregation="count", label="p")
        again = flow.model_copy(update={"label": "n2"})
        figures = c.pick([[flow], [flow, again], [players, flow]])
    elif c.chance(0.3):
        figures.append(Measure(derive=Derived(of=0, op="ratio", other=1), label="r"))
    spec = QuerySpec(
        answerable=True,
        measures=figures,
        filters=filters,
        period=period,
        time_sense="day_state",
    )
    return Example(w, spec, feats)


def listed_sense_example(c: Chooser) -> Example:
    """Rows listed, no figure of them, asked in a sense of time (definition table sense.event_day):
    the players' levels, however they are kept, purchases or logins, or the players themselves; of
    one day, of several or of none said, by the question's period or by a condition."""
    kept = c.pick(KEPT_AS)
    w = _levels_kept(world(c), kept)
    listed = c.pick([DAILY, DAILY, DAILY, PAY, LOGINS, PLAYERS])
    sense = c.pick(["day_state", "day_state", "day_state", "period", "to_date"])
    of = {DAILY: ["player_id", "level"], PLAYERS: ["player_id", "country"]}
    names = of.get(listed, ["player_id"])
    dimensions = [Dimension(table=listed, column=n, label=n) for n in names]
    days = sorted(c.subset(DAYS[:6], 2, 2))
    said = c.pick(["day", "day", "days", "none", "on a day", "on days"])
    dated = listed != DAILY or kept != "now"
    period, filters = None, []
    if said in ("day", "days"):
        period = Period(start=days[0], end=days[0] if said == "day" else days[1])
        if dated and listed != PLAYERS and c.chance(0.5):
            on = ColumnRef(table=listed, column=_time_column(w, listed))
            period = period.model_copy(update={"column": on})
    elif said != "none" and dated:
        op, bounds = ("=", days[:1]) if said == "on a day" else ("between", days)
        filters.append(_on_days(w, listed, op, *bounds))
    if listed == DAILY and c.chance(0.5):
        filters.append(Condition(table=DAILY, column="level", op=">", value=c.pick(["1", "10"])))
    spec = QuerySpec(
        answerable=True,
        dimensions=dimensions,
        records_from=RecordSource(table=listed),
        filters=filters,
        period=period,
        time_sense=sense,
    )
    of_a_level = "levels" if listed == DAILY else listed.partition(".")[2]
    feats = {f"listed.{of_a_level}.{sense}", f"listed.said.{said}", f"listed.kept.{kept}"}
    return Example(w, spec, set(w.features) | feats)


# What happened, a partition for each day it arrived, asked with no period and its days said by
# conditions (definition table days.said): the question's, each figure's own, or those of some
# figures alone; and so of the rows elsewhere, and of a funnel's steps.
DAYS_SAID_KINDS = ("question", "figures", "some", "elsewhere", "steps")


def _arrived_by_day(c: Chooser, w: World) -> World:
    """A world whose purchases and logins are kept in a partition for each day they arrived: the
    day they were of or the one after, how far apart the two are measured or not known."""
    tables, rows = {t.id: t for t in w.snapshot.tables}, dict(w.rows)
    for table_id in (PAY, LOGINS):
        table = tables[table_id]
        late = c.pick([[0], [0, 0, 1]])
        apart = [c.pick(late) for _ in rows[table_id]]
        days = [
            day_of(r[0]) + timedelta(days=n) for r, n in zip(rows[table_id], apart, strict=True)
        ]
        rows[table_id] = [(d.isoformat(), *r) for d, r in zip(days, rows[table_id], strict=True)]
        first, last = min(days, default=DAYS[0]), max(days, default=DAYS[0])
        lags = [-n for n in apart]
        measured = {
            _time_column(w, table_id): PartitionLag(
                min_days=min(lags, default=0),
                max_days=max(lags, default=0),
                first=first.isoformat(),
                last=last.isoformat(),
                rows=len(lags),
            )
        }
        columns = [c_.model_copy(update={"partition_key": False}) for c_ in table.columns]
        tables[table_id] = table.model_copy(
            update={
                "columns": [_col("dt", "string", "time", partition_key=True), *columns],
                "temporal_partition_keys": ["dt"],
                "latest_partition": {"dt": last.isoformat()},
                "earliest_partition": {"dt": first.isoformat()} if c.chance(0.5) else {},
                "partition_lag": measured if lags and c.chance(0.5) else {},
            }
        )
    kept = [tables[t.id] for t in w.snapshot.tables]
    return replace(w, snapshot=w.snapshot.model_copy(update={"tables": kept}), rows=rows)


def _days_written(c: Chooser, w: World, table: str, *, trees: bool = True) -> list[Any]:
    """Conditions that say days of what happened, on its own date or the partition it arrived in
    (`trees`: in an alternative or a complement too)."""
    column = c.pick([_time_column(w, table), _time_column(w, table), "dt"])
    form = "compact" if table == PAY and column != "dt" and w.pay_time == "compact" else "iso"
    start, end = c.pick(PERIODS)

    def on(op: str, *days: date) -> Condition:
        written = [_text_day(d, form) for d in days]
        value = written if op in ("in", "not in", "between") else written[0]
        return Condition(table=table, column=column, op=op, value=value)

    some = c.subset(DAYS, 1, 3)
    more: Condition = on("=", c.pick(DAYS))
    if table == PAY and c.chance(0.3):
        more = Condition(table=PAY, column="platform", op="=", value="ios")  # of any day
    ways: list[list[Any]] = [
        [on("=", start)],
        [on("in", *some)],
        [on("between", start, end)],
        [on(">=", start), on("<=", end)],
        [on(">", start), on("<", end)],
        [on(">=", start)],
        [on("<", end)],
        [on("!=", start)],
        [on("not in", *some)],
    ]
    if trees:
        ways += [
            [ConditionTree(any_of=[on("between", start, end), more])],
            [ConditionTree(all_of=[on(">=", start), more])],
            [ConditionTree(none_of=[on("between", start, end), more])],
        ]
    return c.pick(ways)


def _or_of_its_player(c: Chooser, w: World, said: list[Any], other: str) -> list[Any]:
    """That a row holds these conditions or its player has rows in another table, of some days of
    theirs or of any: no days alone (definition table cond.thing_rows)."""
    days = _days_written(c, w, other, trees=False) if c.chance(0.5) else []
    within = "question" if days and c.chance(0.7) else "ever"
    there = RowsIn(table=other, filters=days, within=within, present=c.chance(0.7))
    of_days = said[0] if len(said) == 1 else ConditionTree(all_of=said)
    return [ConditionTree(any_of=[of_days, ConditionTree(thing_rows=there)])]


def _happened(c: Chooser, table: str, label: str, filters: Sequence[Any] = ()) -> Measure:
    options = [("count", None), ("count_distinct", "player_id"), ("min", "player_id")]
    if table == PAY:
        options += [("sum", "amt"), ("max", "amt"), ("avg", "amt")]
    agg, column = c.pick(options)
    return Measure(
        table=table,
        aggregation=agg,  # type: ignore[arg-type]
        column=column,
        label=label,
        filters=list(filters),
    )


def days_said_example(c: Chooser, kind: str) -> Example:
    """What happened on the days its conditions say (definition table days.said, DAYS_SAID_KINDS),
    of tables read on their newest partition where nothing says one."""
    w = _arrived_by_day(c, world(c))
    feats = set(w.features) | {"shape.days_said", f"days_said.{kind}"}
    table = c.pick([PAY, PAY, LOGINS])
    other = LOGINS if table == PAY else PAY
    apart = [Condition(table=PAY, column="platform", op="=", value=c.pick(["aos", "ios"]))]
    said = _days_written(c, w, table)
    if kind == "steps":
        steps, each = [], c.chance(0.7)
        for n in range(c.int(2, 3)):
            of = c.pick([PAY, LOGINS])
            # A step's conditions are of columns alone.
            days = _days_written(c, w, of, trees=False) if each or c.chance(0.5) else []
            steps.append(Step(label=f"s{n}", table=of, time=_time_column(w, of), filters=days))
        funnel = Funnel(table=PAY, subject="player_id", time="paid_on", steps=steps)
        return Example(w, QuerySpec(answerable=True, measures=[], funnel=funnel), feats)
    if kind == "elsewhere":
        having = None
        there = _days_written(c, w, other, trees=False)
        if c.chance(0.4):
            figures = [
                RowsFigure(aggregation="count", filters=_days_written(c, w, other))
                for _ in range(c.int(1, 2))
            ]
            made = FigureFormula(measure=0)
            for n in range(1, len(figures)):
                made = FigureFormula(op="+", left=made, right=FigureFormula(measure=n))
            having = RowsHaving(
                aggregation="made",
                figures=figures,
                formula=made,
                op=c.pick([">=", "<"]),
                value=c.int(1, 2),
            )
            there = there if c.chance(0.3) else []
        elif c.chance(0.2):
            there = []  # of the newest day alone
        rows_in = RowsIn(table=other, filters=there, present=c.chance(0.6), having=having)
        counted = c.pick([PLAYERS, table])
        if counted == PLAYERS:
            figure = Measure(table=PLAYERS, aggregation="count", label="n")
        else:
            figure = _happened(c, table, "n", said if c.chance(0.7) else ())
        spec = QuerySpec(answerable=True, measures=[figure], rows_in=[rows_in])
        return Example(w, spec, feats)
    by = [
        Dimension(table=PLAYERS, column="country", label="c"),
        *([Dimension(table=PAY, column="platform", label="p")] if table == PAY else []),
    ]
    dimensions = [c.pick(by)] if c.chance(0.6) else []
    also = apart if table == PAY and c.chance(0.4) else []
    filters: list[Any] = []
    if of_player := c.chance(0.2):
        said = _or_of_its_player(c, w, said, other)
    if kind == "question":
        filters = [*said, *also]
        figures_ = [_happened(c, table, "m0")]
        if c.chance(0.4):
            figures_.append(_happened(c, table, "m1", _days_written(c, w, table)))
    elif kind == "figures":
        figures_ = [_happened(c, table, "m0", [*said, *also])]
        if c.chance(0.6):
            figures_.append(_happened(c, table, "m1", _days_written(c, w, table)))
        if not of_player and c.chance(0.3):
            # Of another table, each on days of its own, or on its newest.
            days = _days_written(c, w, other) if c.chance(0.7) else []
            figures_.append(_happened(c, other, "m2", days))
            dimensions = [d for d in dimensions if d.table == PLAYERS]
    else:
        figures_ = [_happened(c, table, "m0", said), _happened(c, table, "m1", also)]
    spec = QuerySpec(answerable=True, measures=figures_, filters=filters, dimensions=dimensions)
    return Example(w, spec, feats)


# Questions of a period asked without one, their conditions saying its days of the date they count
# by (definition table days.period): the figures as the grammar draws them, in the other shapes,
# over an inner question, of what happened kept in a partition for each day it arrived, and of a
# daily snapshot by its key.
SPANNED_KINDS = ("plain", "shaped", "inner", "arrived", "snapshot")
# Days conditions say that stay conditions: no first or no last of them, days apart, an alternative,
# one figure's own, those of another date than the table's data is of, and those a daily snapshot's
# members joined on.
UNSPANNED_KINDS = ("one_end", "apart", "either", "figure", "another", "members")


def _every_condition(items: Sequence[Any]) -> Iterator[Condition]:
    for x in items:
        if isinstance(x, Condition):
            yield x
        elif isinstance(x, ConditionTree):
            yield from _every_condition([*(x.all_of or []), *(x.any_of or []), *(x.none_of or [])])


def _counted_by(w: World, asked: Any) -> tuple[str, str] | None:
    """The date of its own rows a question's period is on. None: it counts two tables' rows or by
    two of their dates, a parent's row has the date, or it says days of that date otherwise too."""
    metrics = {m.id: m for m in w.snapshot.metrics}
    figures = [m for m in asked.measures if m.derive is None and m.labels is None]
    read = [metrics[m.metric] if m.metric else m for m in figures]
    read += [metrics[m.divide_by] for m in [*figures, *read] if m.divide_by]
    dates = {(m.table, getattr(m, "time_column", None) or _time_column(w, m.table)) for m in read}
    if (on := asked.period.column) is not None:
        dates = {(m.table, getattr(m, "time_column", None) or on.column) for m in read}
        dates.add((on.table, on.column))
    elsewhere = [getattr(asked, name, None) for name in ("windows", "during", "funnel")]
    if len(dates) != 1 or any(elsewhere) or any(m.window for m in figures) or (on and on.via):
        return None
    [(table, column)] = dates
    held = [*asked.filters, *(f for m in figures for f in m.filters)]
    times = {
        c_.name for t in w.snapshot.tables if t.id == table for c_ in t.columns if c_.role == "time"
    }
    said = any(x.table == table and x.column in times for x in _every_condition(held))
    [of] = [t for t in w.snapshot.tables if t.id == table]
    told_by = {*of.temporal_partition_keys[:1], clock_column(w.snapshot.metrics, of)}
    return None if said or column not in told_by else (table, column)


def _from_to_written(c: Chooser, w: World, table: str, column: str, start: date, end: date) -> Any:
    """The days from one to another as conditions on a date, in one of the ways they are written."""
    [t] = [t for t in w.snapshot.tables if t.id == table]
    [(at, of)] = [(n, x) for n, x in enumerate(t.columns) if x.name == column]
    stored = {len(str(r[at])) for r in w.rows[table] if r[at]}
    form = "compact" if of.type == "string" and stored == {8} else "iso"

    def on(op: str, *days: date) -> Condition:
        written = [_text_day(d, form) for d in days]
        value = written if op in ("in", "between") else written[0]
        return Condition(table=table, column=column, op=op, value=value)

    day = timedelta(days=1)
    ways = [
        [on("between", start, end)],
        [on(">=", start), on("<=", end)],
        [on(">=", start), on("<", end + day)],
        [on(">", start - day), on("<=", end)],
        [ConditionTree(all_of=[on(">=", start), on("<", end + day)])],
        [on("between", start - day, end), on("between", start, end + day)],
    ]
    if of.type == "timestamp":
        first, after = f"{start.isoformat()}T00:00:00", f"{(end + day).isoformat()} 00:00:00"
        on_it = Condition(table=table, column=column, op=">=", value=first)
        ways.append([on_it, on_it.model_copy(update={"op": "<", "value": after})])
    if start == end:
        ways += [[on("=", start)], [on("in", start)]]
    return c.pick(ways)


def _spanned_base(c: Chooser, kind: str) -> Example:
    if kind == "shaped":
        return shaped_example(c, c.pick(SHAPES))
    if kind == "inner":
        return over_example(c)
    if kind == "arrived":
        return example(c, _arrived_by_day(c, world(c)))
    return sense_example(c) if kind == "snapshot" else example(c)


def spanned_example(c: Chooser, kind: str) -> tuple[Example, QuerySpec]:
    """A question whose conditions say the days of a period (SPANNED_KINDS), and the same asked of
    the period on that date; of a daily snapshot, its days said by one `between` on its key."""
    for _ in range(200):
        drawn = _spanned_base(c, kind)
        asked = drawn.spec.over if drawn.spec.over is not None else drawn.spec
        if asked.period is None or (by := _counted_by(drawn.world, asked)) is None:
            continue
        [table] = [t for t in drawn.world.snapshot.tables if t.id == by[0]]
        if table.role == "snapshot" and by[1] not in table.temporal_partition_keys:
            continue
        start, end = asked.period.start, asked.period.end
        days = _from_to_written(c, drawn.world, *by, start, end)
        said = asked.model_copy(update={"period": None, "filters": [*asked.filters, *days]})
        on = ColumnRef(table=by[0], column=by[1])
        meant: dict[str, Any] = {"period": Period(start=start, end=end, column=on)}
        if table.role == "snapshot":
            span = [start.isoformat(), end.isoformat()]
            once = Condition(table=by[0], column=by[1], op="between", value=span)
            meant = {"period": None, "filters": [*asked.filters, once]}
        pair = [said, asked.model_copy(update=meant)]
        if drawn.spec.over is not None:
            pair = [drawn.spec.model_copy(update={"over": x}) for x in pair]
        return replace(drawn, spec=pair[0]), pair[1]
    raise AssertionError(f"no question of a period among the draws: {kind}")


def _of_another_date(c: Chooser, w: World, table: str, name: str) -> World:
    """A world whose table has another date of each row beside the one its data is of (the day a
    member joined on, or a purchase is due on), some of them outside the days its data is of."""
    [of] = [t for t in w.snapshot.tables if t.id == table]
    known: dict[str, Any] = {"columns": [*of.columns, _col(name, "date", "time")]}
    if not of.temporal_partition_keys:
        known |= {"earliest_date": DAYS[0].isoformat(), "newest_date": DAYS[-1].isoformat()}
    tables = [t.model_copy(update=known) if t.id == table else t for t in w.snapshot.tables]
    days = [*DAYS, date(2025, 1, 5), date(2027, 1, 5), None]
    rows = {**w.rows, table: [(*r, c.pick(days)) for r in w.rows[table]]}
    return replace(w, snapshot=w.snapshot.model_copy(update={"tables": tables}), rows=rows)


def unspanned_example(c: Chooser, kind: str) -> Example:
    """A question whose conditions say days that are read as conditions (UNSPANNED_KINDS)."""
    w, table = world(c), c.pick([PAY, LOGINS])
    if kind == "members" or (kind == "figure" and c.chance(0.5)):
        table = DAILY
    column = _time_column(w, table)
    if kind in ("members", "another"):
        table, column = (DAILY, "joined_on") if kind == "members" else (PAY, "due_on")
        w = _of_another_date(c, w, table, column)
    form = "compact" if column == "paid_on" and w.pay_time == "compact" else "iso"
    outside = [(date(y, 1, 1), date(y, 1, 31)) for y in (2025, 2027)]
    start, end = c.pick([*PERIODS, *outside] if kind == "another" else PERIODS)
    said = _from_to_written(c, w, table, column, start, end)
    if kind == "one_end":
        op, last = c.pick([(">=", start), (">", start), ("<=", end), ("<", end)])
        said = [Condition(table=table, column=column, op=op, value=_text_day(last, form))]
    elif kind == "apart":
        there = [_text_day(d, form) for d in c.subset(DAYS[::3], 2, 3)]
        said = [Condition(table=table, column=column, op="in", value=there)]
    elif kind == "either":
        other = Condition(table=table, column="player_id", op="=", value=c.pick(PLAYER_IDS))
        said = [ConditionTree(any_of=[ConditionTree(all_of=[*said, *said]), other])]

    def counted(label: str) -> Measure:
        if table != DAILY:
            return _happened(c, table, label)
        agg, of = c.pick([("count", None), ("count_distinct", "player_id"), ("sum", "level")])
        return Measure(table=DAILY, aggregation=agg, column=of, label=label)  # type: ignore[arg-type]

    figures, dimensions = [counted("m0")], []
    if kind == "figure":
        figures, said = [figures[0].model_copy(update={"filters": said}), counted("m1")], []
    elif c.chance(0.5):
        on = "grade" if table == DAILY else "player_id"
        dimensions = [Dimension(table=table, column=on, label="by")]
    spec = QuerySpec(answerable=True, measures=figures, filters=said, dimensions=dimensions)
    return Example(w, spec, set(w.features) | {f"unspanned.{kind}"})


# The kinds of a daily snapshot's state read through a join (definition table join.snapshot_day):
# met on each counted row's own day (an aligned join, over a period), on the snapshot's
# newest day (no period: now), or over a period through a join not aligned (refused).
JOIN_DAY_KINDS = ("row_day", "newest", "unmatched")
HOLD, CHARS = "o.hold", "o.chars"
JOIN_DAYS = [date(2026, 7, d) for d in range(1, 7)]
JOIN_PERIODS = [
    (date(2026, 7, 1), date(2026, 7, 3)),
    (date(2026, 7, 2), date(2026, 7, 6)),
    (date(2026, 7, 4), date(2026, 7, 4)),
    (date(2026, 7, 1), date(2026, 7, 31)),
]
CHAR_IDS = ["c1", "c2", "c3", "c4"]


def joined_day_world(c: Chooser, aligned: bool) -> World:
    """A daily snapshot of holdings (each character's quantity of each good, per day) whose
    characters are another daily snapshot (each character's level and server, per day),
    joined on the character, by day too when `aligned`. The two are taken on days of their
    own (one may have days the other lacks, and a newest day of its own); a character's
    level and server change from day to day; a holding may name a character not taken
    that day; the characters' snapshot may carry an entity rule."""
    ruled = c.chance(0.3)
    form = c.pick(["iso", "compact", "date"])

    def written(d: date) -> Any:
        return d if form == "date" else _text_day(d, form)

    day_type = "date" if form == "date" else "string"
    hold_days = sorted(c.subset(JOIN_DAYS, 1, 6))
    char_days = sorted(c.subset(JOIN_DAYS, 1, 6))
    chars_rows = []
    for d in char_days:
        for cid in c.subset(CHAR_IDS, 0, 4):
            test = c.pick(["N", "Y", None]) if ruled else "N"
            chars_rows.append(
                (written(d), cid, c.pick([5, 30, 45, None]), c.pick(["s1", "s2", None]), test)
            )
    hold_rows = []
    for d in hold_days:
        for cid in c.subset([*CHAR_IDS, "c9"], 0, 4):
            for goods in c.subset(["a", "b"], 1, 2):
                hold_rows.append((written(d), cid, goods, c.pick([1, 2, 10, None])))

    def daily(id_, columns, days, grain):
        newest, first = days[-1], days[0]
        return _table(
            id_,
            [_col("base_dt", day_type, "time", partition_key=True), *columns],
            role="snapshot",
            temporal_partition_keys=["base_dt"],
            latest_partition={"base_dt": _text_day(newest, "iso" if form == "date" else form)},
            earliest_partition={"base_dt": _text_day(first, "iso" if form == "date" else form)},
            grain_columns=grain,
            key_columns=["base_dt", *grain],
            key_verified=True,
        )

    hold = daily(
        HOLD,
        [
            _col("char_id", "string", "identifier"),
            _col("goods", "string", "code"),
            _col("qty", "bigint", "measure"),
        ],
        hold_days,
        ["char_id", "goods"],
    )
    chars = daily(
        CHARS,
        [
            _col("char_id", "string", "identifier"),
            _col("level", "bigint", "measure"),
            _col("server", "string", "code"),
            _col(
                "test_yn",
                "string",
                "code",
                excludes_rows_when="Y" if ruled else None,
                exclusion_scope="entity" if ruled else None,
            ),
        ],
        char_days,
        ["char_id"],
    )
    join = _join(HOLD, CHARS, [("char_id", "char_id")], False)
    if aligned:
        join = join.model_copy(update={"aligned_on": ("base_dt", "base_dt")})
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=[hold, chars],
        joins=[join],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    features = {f"join_day.{form}", "join_day.aligned" if aligned else "join_day.unaligned"}
    if ruled:
        features.add("inherited_rule")
    return World(snapshot, {HOLD: hold_rows, CHARS: chars_rows}, features)


def joined_day_example(c: Chooser, kind: str | None = None, shape: str | None = None) -> Example:
    """Definition table join.snapshot_day: holdings counted with a condition or a breakdown on the
    characters' daily snapshot: over a period through a join aligned by day, each row
    meets its own day's character (`row_day`); with no period, on the newest day of each
    (`newest`, either join); over a period through a join not aligned, refused
    (`unmatched`). `shape`: derived, a day bucket of the holdings' day (on a calendar)."""
    kind = kind or c.pick(JOIN_DAY_KINDS)
    aligned = kind == "row_day" or (kind == "newest" and c.chance(0.5))
    w = joined_day_world(c, aligned)
    feats = set(w.features) | {"shape.join_day", f"join_day.{kind}"}
    agg = c.pick(["sum", "count", "count_distinct", "max"])
    column = {"sum": "qty", "max": "qty", "count_distinct": "char_id"}.get(agg)
    measures = [Measure(table=HOLD, aggregation=agg, column=column, label="보유")]
    if c.chance(0.3):
        measures[0] = measures[0].model_copy(
            update={"filters": [Condition(table=HOLD, column="goods", op="=", value="a")]}
        )
    filters: list[Condition] = []
    dimensions: list[Dimension] = []
    on_chars = c.pick(["condition", "breakdown", "both"])
    if on_chars in ("condition", "both"):
        filters.append(
            c.pick(
                [
                    Condition(table=CHARS, column="level", op=">=", value="30"),
                    Condition(table=CHARS, column="server", op="=", value="s1"),
                    Condition(table=CHARS, column="server", op="!=", value="s1"),
                ]
            )
        )
    if on_chars in ("breakdown", "both"):
        dimensions.append(Dimension(table=CHARS, column="server", label="서버"))
    period = None
    if kind != "newest":
        start, end = c.pick(JOIN_PERIODS)
        period = Period(start=start, end=end)
        if shape == "derived" or (shape is None and c.chance(0.5)):
            dimensions.append(Dimension(table=HOLD, column="base_dt", label="일", time_grain="day"))
    spec = QuerySpec(
        answerable=True,
        measures=measures,
        dimensions=dimensions,
        filters=filters,
        period=period,
    )
    return Example(w, spec, feats)


# ======================================================================================
# A period on a date of the row each counted row belongs to (definition table period.parent, D54)
# ======================================================================================

# The kinds drawn: any question of `example` on the day its players signed up; lines that have no
# date of their own, by their head's day or its player's; beside their heads' own figures; lines
# of a date of their own as well, or cut by the day they were loaded; heads cut by day, met whole
# or each by the line's own day; a table of dates two ways lead to, one written; the period of an
# inner query; one moved back; beside their heads' own figures again, whatever date they have, the
# way to their head named with the period's date; lines of no date along a trend of their heads'
# (across.of_parent, D77), in a period or in none; and each refusal, by both.
PARENT_DATE_KINDS = (
    "grammar",
    "undated",
    "beside",
    "dated",
    "loaded",
    "cut",
    "roles",
    "inner",
    "shifted",
    "refused",
    "named",
    "along",
)
HEADS, LINES = "o.heads", "o.lines"
HEAD_IDS = ["h1", "h2", "h3", "h4", "h5"]
# Those of `example`, one across the end of July and one no row is dated in.
_PARENT_PERIODS = [
    *PERIODS,
    (date(2026, 7, 31), date(2026, 8, 2)),
    (date(2026, 9, 1), date(2026, 9, 20)),
]


def lines_world(
    c: Chooser,
    *,
    dated: bool = False,
    loaded: bool = False,
    cut: str = "",
    aligned: bool = False,
) -> World:
    """Lines (a good, a quantity) of heads (a day, a state) of players (a signup day, a country):
    some lines of a head not there or of none, some heads of no day or of no player. `dated`: a
    line has a date of its own besides; `loaded`: the lines are cut by the day they were loaded;
    `cut`: the heads are cut by day, a table of that role, met by the lines' own day where
    `aligned`. How far each table's data goes is known in some worlds, and not in others."""
    form = c.pick(["date", "iso", "compact", "timestamp"])
    ruled, inherited = c.chance(0.3), c.chance(0.3)
    head_scope = c.pick(["entity", "row"]) if ruled else None
    features = {f"head_time.{form}"}

    def written(d: date | None) -> Any:
        if d is None or form == "date":
            return d
        if form == "timestamp":
            return datetime(d.year, d.month, d.day, c.pick([0, 13]), c.pick([0, 30]))
        return _text_day(d, form)

    player_rows = [
        (
            p,
            c.pick(["KR", "JP", None]),
            c.pick(["N", "Y", None]) if inherited else "N",
            c.pick([*DAYS, None]),
        )
        for p in PLAYER_IDS[: c.int(1, 4)]
    ]
    cut_days = sorted(c.subset(JOIN_DAYS, 1, 3)) if cut else [None]
    head_rows = []
    for base in cut_days:
        for head in c.subset(HEAD_IDS, 1, 5):
            row = (
                head,
                written(c.pick([*DAYS, None])),
                c.pick([*(r[0] for r in player_rows), "p9", None]),
                c.pick(["P", "X", None]) if ruled else c.pick(["P", "Q", None]),
            )
            head_rows.append(row if base is None else (*row, base.isoformat()))
    line_rows = []
    for i in range(c.int(1, 16)):
        line = (
            f"l{i}",
            c.pick([*HEAD_IDS, "h9", None]),
            c.pick(["a", "b", None]),
            c.pick([1, 2, 5, 10, None]),
            *([c.pick([*DAYS, None])] if dated else []),
            *([c.pick(JOIN_DAYS).isoformat()] if loaded else []),
        )
        line_rows.append(line)

    def held(days: list[date], known: float) -> dict[str, Any]:
        """The newest and the oldest day a table with no partition is known to hold."""
        if not days or not c.chance(known):
            return {}
        first = {"earliest_date": min(days).isoformat()} if c.chance(0.6) else {}
        return {"newest_date": max(days).isoformat(), **first}

    def partitioned(column: str, days: list[str]) -> dict[str, Any]:
        first = {"earliest_partition": {column: min(days)}} if c.chance(0.6) else {}
        return {
            "temporal_partition_keys": [column],
            "latest_partition": {column: max(days)},
            **first,
        }

    players = _table(
        PLAYERS,
        [
            _col("player_id", "string", "identifier"),
            _col("country", "string", "code"),
            _col("test_yn", "string", "code", excludes_rows_when="Y" if inherited else None),
            _col("signup_on", "date", "time"),
        ],
        role="dimension",
        key_columns=["player_id"],
        key_verified=True,
        **held([r[3] for r in player_rows if r[3]], 0.5),
    )
    time_type = {"date": "date", "timestamp": "timestamp"}.get(form, "string")
    heads = _table(
        HEADS,
        [
            _col("head_id", "string", "identifier"),
            _col("paid_on", time_type, "time"),
            _col("player_id", "string", "identifier"),
            _col(
                "state",
                "string",
                "code",
                excludes_rows_when="X" if ruled else None,
                exclusion_scope=head_scope,
            ),
            *([_col("base_dt", "string", "time", partition_key=True)] if cut else []),
        ],
        role=cut or c.pick(["event", "other", "dimension"]),
        key_columns=["base_dt", "head_id"] if cut else ["head_id"],
        key_verified=True,
        **(
            partitioned("base_dt", [r[4] for r in head_rows])
            if cut
            else held([day_of(r[1]) for r in head_rows if r[1]], 0.5)
        ),
    )
    lines = _table(
        LINES,
        [
            _col("line_id", "string", "identifier"),
            _col("head_id", "string", "identifier"),
            _col("goods", "string", "code"),
            _col("qty", "bigint", "measure"),
            *([_col("made_on", "date", "time")] if dated else []),
            *([_col("load_dt", "string", "time", partition_key=True)] if loaded else []),
        ],
        key_columns=["load_dt", "line_id"] if loaded else ["line_id"],
        key_verified=True,
        **(
            partitioned("load_dt", [r[-1] for r in line_rows])
            if loaded
            else held([r[4] for r in line_rows if r[4]], 0.5)
            if dated
            else {}
        ),
    )
    to_heads = _join(LINES, HEADS, [("head_id", "head_id")], False)
    if aligned:
        to_heads = to_heads.model_copy(update={"aligned_on": ("load_dt", "base_dt")})
    metrics = [
        MetricKnowledge(
            id="o.heads.heads",
            name="heads",
            label="주문",
            table=HEADS,
            aggregation="count",
            target_column=None,
            time_column="paid_on",
        )
    ]
    if dated:
        metrics.append(
            MetricKnowledge(
                id="o.lines.made",
                name="made",
                label="제작",
                table=LINES,
                aggregation="sum",
                target_column="qty",
                time_column="made_on",
            )
        )
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=[lines, heads, players],
        joins=[to_heads, _join(HEADS, PLAYERS, [("player_id", "player_id")], False)],
        code_domains=[],
        concepts=[],
        metrics=metrics,
    )
    for flag, name in [
        (ruled, "rule"),
        (inherited, "inherited_rule"),
        (dated, "parent_date.own_date"),
        (loaded, "parent_date.loaded"),
        (bool(cut), f"parent_date.cut.{cut}"),
        (aligned, "parent_date.aligned"),
        (heads.newest_date is not None, "parent_date.covered"),
    ]:
        if flag:
            features.add(name)
    return World(snapshot, {LINES: line_rows, HEADS: head_rows, PLAYERS: player_rows}, features)


def _line_condition(c: Chooser) -> Condition:
    return c.pick(
        [
            Condition(table=LINES, column="goods", op="=", value="a"),
            Condition(table=LINES, column="goods", op="!=", value="a"),
            Condition(table=LINES, column="qty", op=">=", value="2"),
            Condition(table=HEADS, column="state", op="=", value="P"),
            Condition(table=HEADS, column="state", op="is null", value=""),
            Condition(table=PLAYERS, column="country", op="=", value="KR"),
            Condition(table=PLAYERS, column="country", op="not in", value=["KR"]),
        ]
    )


def _line_figure(c: Chooser, label: str = "줄") -> Measure:
    aggregation = c.pick(["sum", "sum", "count", "avg", "min", "max", "count_distinct"])
    column = {"count": None, "count_distinct": c.pick(["head_id", "goods"])}
    m = Measure(
        table=LINES,
        aggregation=aggregation,
        column=column.get(aggregation, "qty"),
        label=label,
    )
    return m.model_copy(update={"filters": [_line_condition(c)]}) if c.chance(0.25) else m


def _dated_by_parent(c: Chooser, column: ColumnRef | None = None) -> Period:
    start, end = c.pick(_PARENT_PERIODS)
    on = column or c.pick(
        [
            ColumnRef(table=HEADS, column="paid_on"),
            ColumnRef(table=HEADS, column="paid_on"),
            ColumnRef(table=PLAYERS, column="signup_on"),
        ]
    )
    return Period(start=start, end=end, column=on)


def _line_groups(c: Chooser, *own: tuple[str, str], most: int = 2) -> list[Dimension]:
    """Breakdowns of the lines: their own column, their head's or its player's, a day of either
    as the column it is (no calendar), and the `own` dates of the lines (one)."""
    grain = c.pick(["month", "week", "day", "year"])
    options = [
        Dimension(table=LINES, column="goods", label="상품"),
        Dimension(table=HEADS, column="state", label="상태"),
        Dimension(table=PLAYERS, column="country", label="국가"),
        Dimension(table=HEADS, column="paid_on", label="결제", time_grain=grain),
        Dimension(table=PLAYERS, column="signup_on", label="가입", time_grain="month"),
    ]
    picked = c.subset(options, 0, most)
    if own and c.chance(0.5):
        table, column = c.pick(own)
        picked = [
            Dimension(table=table, column=column, label="기간", time_grain=grain),
            *[d for d in picked[:1] if not d.time_grain],
        ]
    return picked


def _cut_and_ordered(c: Chooser, spec: dict[str, Any]) -> None:
    """A share, a line on a figure, the first n, an order: what stands on any figures."""
    figures = len(spec["measures"])
    if not spec.get("dimensions"):
        return
    if c.chance(0.2):
        spec["measures"].append(Measure(label="비중", derive=Derived(op="share", of=0)))
    if c.chance(0.2):
        op = c.pick([">", "<=", "!="])
        spec["compare"] = [MeasureCompare(measure=c.int(0, figures - 1), op=op, value=2)]
    if c.chance(0.25):
        spec["top"] = Top(n=c.int(1, 3), measure=c.int(0, figures - 1), lowest=c.chance(0.3))
    elif c.chance(0.25):
        spec["sort"] = Sort(measure=c.int(0, figures - 1), lowest=c.chance(0.5))


def _grammar_by_parent(c: Chooser) -> Example:
    """A question of `example` whose rows belong to a player each, on the day the player signed
    up; its metrics written as the figures they are (a metric has a date of its own: D18)."""
    plain = {
        "o.pay.revenue": ("sum", "amt"),
        "o.pay.payers": ("count_distinct", "player_id"),
        "o.pay.paid": ("avg", "amt"),
        "o.pay.shipped": ("count", None),
        "o.logins.logins": ("count", None),
        "o.logins.dau": ("count_distinct", "player_id"),
    }
    ex = example(c)
    for _ in range(40):
        counted = {m.table or (m.metric or "").rpartition(".")[0] for m in ex.spec.measures}
        if ex.spec.funnel is None and not counted & {DAILY, MEMBERS}:
            break
        ex = example(c)
    measures = []
    for m in ex.spec.measures:
        if m.metric:
            aggregation, column = plain[m.metric]
            table = m.metric.rpartition(".")[0]
            written = {"metric": None, "table": table, "aggregation": aggregation, "column": column}
            m = m.model_copy(update=written)
        measures.append(m)
    period = _dated_by_parent(c, ColumnRef(table=PLAYERS, column="signup_on"))
    spec = ex.spec.model_copy(update={"measures": measures, "period": period})
    return Example(ex.world, spec, ex.features)


def _lines_refused(c: Chooser) -> Example:
    """A period no counted row is dated by: each reason in turn."""
    on_heads = ColumnRef(table=HEADS, column="paid_on")
    why = c.pick(
        [
            "own_metric",
            "child",
            "two_ways",
            "snapshot",
            "funnel",
            "cut_event",
            "cut_day",
            "cut_state",
            "no_date",
            "not_time",
        ]
    )
    spec: dict[str, Any] = {"measures": [_line_figure(c)], "period": _dated_by_parent(c, on_heads)}
    if why == "own_metric":
        w = lines_world(c, dated=True)
        spec["measures"].append(Measure(metric="o.lines.made", label="제작"))
        if c.chance(0.5):
            spec["measures"].reverse()
    elif why == "child":  # a head has no one line
        w = lines_world(c, dated=True)
        spec["measures"] = [Measure(table=HEADS, aggregation="count", label="주문")]
        spec["period"] = _dated_by_parent(c, ColumnRef(table=LINES, column="made_on"))
    elif why == "two_ways":
        ex = role_example(c, c.pick(["both", "filters", "mixed"]))
        on = ColumnRef(table=LOCATIONS, column="opens_on")
        spec, w = ex.spec.model_dump(), ex.world
        spec["period"] = _dated_by_parent(c, on)
    elif why in ("snapshot", "funnel"):
        w = world(c)
        on = ColumnRef(table=PLAYERS, column="signup_on")
        spec["period"] = _dated_by_parent(c, on)
        if why == "snapshot":
            spec["measures"] = [Measure(table=DAILY, aggregation="count", label="상태")]
        else:
            spec["measures"] = []
            spec["funnel"] = _funnel(c, w, set(), c.pick([PAY, LOGINS])).funnel
    elif why == "cut_event":  # the newest day's heads alone are met
        w = lines_world(c, cut=c.pick(["event", "other"]), loaded=c.chance(0.5))
    elif why == "cut_day":  # one day for all of them
        w = lines_world(c, cut=c.pick(["dimension", "dictionary"]))
        spec["period"] = _dated_by_parent(c, ColumnRef(table=HEADS, column="base_dt"))
    elif why == "cut_state":
        w = lines_world(c, cut="snapshot", loaded=c.chance(0.5))
    elif why == "no_date":  # lines met on the day of heads that are kept by the day
        w = lines_world(c, cut=c.pick(["dimension", "dictionary"]))
        spec["measures"].append(Measure(table=HEADS, aggregation="count", label="주문"))
        spec["dimensions"] = [
            Dimension(table=HEADS, column="paid_on", label="기간", time_grain="month")
        ]
        spec["measures"].reverse()
    else:
        w = lines_world(c)
        spec["period"] = _dated_by_parent(c, ColumnRef(table=HEADS, column="state"))
    return Example(w, QuerySpec(**{"answerable": True, **spec}), {f"parent_date.refused.{why}"})


def parent_date_example(c: Chooser, kind: str | None = None) -> Example:
    """A period named on a date of the row each counted row belongs to (D54): the lines of the
    heads paid in July, the purchases of the players who signed up in it."""
    kind = kind or c.pick(PARENT_DATE_KINDS)
    if kind == "refused":
        ex = _lines_refused(c)
        return Example(ex.world, ex.spec, ex.features | {f"parent_date.{kind}"})
    if kind == "grammar":
        ex = _grammar_by_parent(c)
        return Example(ex.world, ex.spec, ex.features | {f"parent_date.{kind}"})
    on_heads = ColumnRef(table=HEADS, column="paid_on")
    own: list[tuple[str, str]] = []
    spec: dict[str, Any] = {}
    if kind == "roles":
        ex = role_example(c, c.pick(["both", "filters", "mixed"]))
        on = ColumnRef(table=LOCATIONS, column="opens_on", via=[c.pick([ORIGIN, DESTINATION])])
        start = c.pick([date(2026, 7, 1), date(2026, 7, 2), date(2026, 7, 5), date(2026, 8, 1)])
        period = Period(start=start, end=start + timedelta(days=c.pick([0, 2, 30])), column=on)
        spec_of = ex.spec.model_copy(update={"period": period})
        return Example(ex.world, spec_of, ex.features | {f"parent_date.{kind}"})
    if kind == "cut":
        aligned = c.chance(0.6)
        whole = ["dimension", "dictionary"]
        role = c.pick([*whole, "event", "other", "snapshot"] if aligned else whole)
        w = lines_world(c, cut=role, aligned=aligned, loaded=aligned or c.chance(0.3))
        its_day = aligned and c.chance(0.3)
        on = ColumnRef(table=HEADS, column="base_dt") if its_day else on_heads
        spec["period"] = _dated_by_parent(c, on)
        if its_day:
            start, end = c.pick(JOIN_PERIODS)
            spec["period"] = Period(start=start, end=end, column=on)
    else:
        dated = kind == "dated" or (kind in ("beside", "shifted", "inner") and c.chance(0.4))
        dated = dated or (kind == "named" and c.chance(0.8))
        loaded = kind == "loaded" or (kind == "shifted" and c.chance(0.2))
        w = lines_world(c, dated=dated, loaded=loaded)
        if dated:
            own.append((LINES, "made_on"))
        elif loaded:
            own.append((LINES, "load_dt"))
        named = on_heads.model_copy(update={"via": [w.snapshot.joins[0].id]})
        said = {"beside": on_heads, "named": named, "along": on_heads}
        spec["period"] = _dated_by_parent(c, said.get(kind))
    spec["measures"] = [_line_figure(c)]
    if kind == "inner":
        each = c.pick(
            [
                Dimension(table=LINES, column="head_id", label="주문"),
                Dimension(table=HEADS, column="player_id", label="회원"),
                Dimension(table=LINES, column="goods", label="상품"),
            ]
        )
        aggregation = c.pick(["avg", "sum", "max", "min", "count"])
        over = InnerQuery(
            measures=[_line_figure(c)],
            dimensions=[each],
            period=spec["period"],
            filters=[_line_condition(c)] if c.chance(0.3) else [],
        )
        again = Measure(
            table="over",
            aggregation=aggregation,
            column=None if aggregation == "count" else "m0",
            label="다시",
        )
        spec = {"over": over, "measures": [again]}
        if c.chance(0.3):
            spec["filters"] = [Condition(table="over", column="m0", op=">", value="1")]
    elif kind == "shifted":
        start, end = c.pick(PERIODS[:5])
        spec["period"] = spec["period"].model_copy(update={"start": start, "end": end})
        moved = {**_moved(c), "label": "전"}
        spec["measures"].append(spec["measures"][0].model_copy(update=moved))
        if c.chance(0.4):
            rate = Derived(op=c.pick(["change_rate", "difference"]), of=0, other=1)
            spec["measures"].append(Measure(label="증감", derive=rate))
        spec["dimensions"] = [d for d in _line_groups(c, most=1) if not d.time_grain]
    elif kind in ("beside", "named", "along"):
        heads = c.pick(
            [
                Measure(table=HEADS, aggregation="count", label="주문"),
                Measure(metric="o.heads.heads", label="주문"),
                Measure(
                    table=HEADS, aggregation="count_distinct", column="player_id", label="회원"
                ),
            ]
        )
        spec["measures"].append(heads)
        if c.chance(0.5):
            spec["measures"].reverse()
        both = [
            Dimension(table=HEADS, column="state", label="상태"),
            Dimension(table=PLAYERS, column="country", label="국가"),
        ]
        spec["dimensions"] = c.subset(both, 0, 2)
        if kind == "along" or (kind == "named" and c.chance(0.5)):
            # Along the one date both are read by.
            grain = c.pick(["month", "week", "day"])
            along = Dimension(table=HEADS, column="paid_on", label="기간", time_grain=grain)
            spec["dimensions"] = [along, *spec["dimensions"][:1]]
            if kind == "along" and c.chance(0.5):
                del spec["period"]
        elif own and kind == "beside" and c.chance(0.5):
            day_kept = c.pick([(HEADS, "paid_on"), (LINES, "made_on")])
            grain = c.pick(["month", "week", "day"])
            spec["dimensions"] = [
                Dimension(table=day_kept[0], column=day_kept[1], label="기간", time_grain=grain)
            ]
        if own and kind == "named" and c.chance(0.1):  # of a date of its own: read by no other
            spec["measures"].append(Measure(metric="o.lines.made", label="제작"))
        if c.chance(0.3):
            made = Derived(op=c.pick(["ratio", "difference"]), of=0, other=1)
            spec["measures"].append(Measure(label="주문당", derive=made))
    else:
        if c.chance(0.35):
            spec["measures"].append(_line_figure(c, "또"))
        spec["dimensions"] = _line_groups(c, *own)
        if c.chance(0.35):
            spec["filters"] = [_line_condition(c)]
        _cut_and_ordered(c, spec)
    feats = w.features | {f"parent_date.{kind}", f"parent_date.on.{_dated_on(spec)}"}
    return Example(w, QuerySpec(answerable=True, **spec), feats)


def _dated_on(spec: dict[str, Any]) -> str:
    period = spec["over"].period if "over" in spec else spec.get("period")
    return f"{period.column.table}.{period.column.column}" if period else "none"


# Definition table over.inner_cut: the inner query a question of its own. Figures of two
# tables met on the subject, a figure of two of a subject's, its share among its group, the
# subjects a comparison keeps, the first n by a figure (ties by the subjects); and the
# inner figures read along time, refused by both.
INNER_KINDS = ("two_tables", "ratio", "share", "compare", "top", "along")


def inner_example(c: Chooser, kind: str | None = None) -> Example:
    """A question over an inner one whose inner query makes more than its aggregates: each
    subject's figures of one table or two, a figure made of them, the subjects kept by a
    comparison or the first n of them; counted again, by another breakdown or not."""
    w = world(c)
    kind = kind or c.pick(INNER_KINDS)
    feats = set(w.features) | {"over", f"over.inner.{kind}"}
    total = Measure(table=PAY, aggregation="sum", column="amt", label="합")
    paid = Measure(table=PAY, aggregation="count", label="건수")
    highest = Measure(table=PAY, aggregation="max", column="amt", label="최대")
    logins = Measure(table=LOGINS, aggregation="count", label="접속")
    subject = Dimension(table=PAY, column="player_id", label="대상")
    platform = Dimension(table=PAY, column="platform", label="플랫폼")
    two = Derived(op=c.pick(["ratio", "difference", "sum", "change_rate"]), of=0, other=1)
    inner: dict[str, Any] = {}
    if kind == "two_tables":
        country = Dimension(table=PLAYERS, column="country", label="국가")
        dims = [Dimension(table=PLAYERS, column="player_id", label="대상")]
        if c.chance(0.5):
            dims.append(country)
        measures = [c.pick([total, paid]), logins]
        if c.chance(0.6):
            measures.append(Measure(label="둘로", derive=two))
    elif kind == "ratio":
        dims = [subject, *([platform] if c.chance(0.4) else [])]
        measures = [c.pick([total, highest]), paid, Measure(label="둘로", derive=two)]
    elif kind == "share":
        dims = [subject, platform] if c.chance(0.7) else [subject]
        within = 1 if len(dims) > 1 and c.chance(0.6) else None
        share = Derived(op="share", of=0, within=within)
        measures = [c.pick([total, paid]), Measure(label="비중", derive=share)]
    elif kind == "compare":
        dims = [subject, *([platform] if c.chance(0.3) else [])]
        measures = [c.pick([total, highest]), paid]
        inner["compare"] = [
            c.pick(
                [
                    MeasureCompare(measure=0, op=c.pick([">", ">=", "<"]), value=c.pick([2, 5])),
                    MeasureCompare(measure=0, op=c.pick([">", "!="]), other=1),
                    MeasureCompare(measure=1, op=">=", value=2),
                ]
            )
        ]
    elif kind == "top":
        dims = [subject, *([platform] if c.chance(0.3) else [])]
        first = c.pick([total, paid, highest])
        measures = [first, *([paid] if first is not paid and c.chance(0.4) else [])]
        inner["top"] = Top(n=c.int(1, 4), lowest=c.chance(0.3), measure=c.int(0, len(measures) - 1))
        if c.chance(0.3):
            inner["compare"] = [MeasureCompare(measure=0, op=">", value=1)]
    else:  # along: read along time inside, refused by both
        dims = [subject]
        op = c.pick(["running_total", "previous", "moving_average"])
        along = Derived(op=op, of=0, periods=2 if op == "moving_average" else None)
        measures = [total, Measure(label="시간 순", derive=along)]
    if c.chance(0.4):
        inner["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    over = InnerQuery(measures=measures, dimensions=dims, **inner)
    figures = [f"m{i}" for i in range(len(measures))]
    agg = c.pick(["avg", "count", "sum", "max", "min"])
    column = None if agg == "count" else c.pick(figures)
    spec: dict[str, Any] = {
        "over": over,
        "measures": [Measure(table="over", aggregation=agg, column=column, label="다시")],
    }
    if len(dims) > 1 and c.chance(0.6):
        spec["dimensions"] = [Dimension(table="over", column="d1", label="기준")]
    if c.chance(0.2):
        spec["filters"] = [
            Condition(table="over", column="m0", op=">", value=c.pick(["1", "2", "5"]))
        ]
    return Example(w, QuerySpec(answerable=True, **spec), feats)


# Conditions of the outer question on the inner result's columns (over.inner under
# cond.tree, cond.columns, expression.case, dim.labels): a tree of them, a figure's own,
# two inner figures compared, a first time and a date compared (by its day), a number
# chosen by them, the subjects labelled by them; and two columns of unlike kinds, refused
# by both.
OVER_CONDITION_KINDS = ("tree", "own", "columns", "days", "case", "row_labels", "unlike")
# Each inner column drawn beside its kind: a subject, its platform, its player's sign-up
# day; its amounts added up, its rows, its first day and its largest count.
_INNER_NUMBERS = ("m0", "m1", "m3")
_INNER_DAYS = ("d2", "m2")


def _inner_leaf(c: Chooser) -> Condition:
    if c.chance(0.55):
        op = c.pick([">", ">=", "<", "<=", "=", "!=", "is null", "is not null"])
        return Condition(
            table="over", column=c.pick(_INNER_NUMBERS), op=op, value=c.pick(["1", "2", "5"])
        )
    if c.chance(0.5):
        op = c.pick(["=", "!=", "in", "not in", "is null", "is not null"])
        value = {"in": ["aos", "web"], "not in": ["ios"]}.get(op, c.pick(["aos", "ios"]))
        return Condition(table="over", column="d1", op=op, value=value)
    op = c.pick([">", ">=", "<", "<=", "=", "!=", "is null"])
    day = c.pick(["2026-07-01", "2026-07-02", "2026-06-30"])
    return Condition(table="over", column="d2", op=op, value=day)


def _inner_pair(c: Chooser, kind: str) -> ConditionTree:
    """Two columns of the inner result compared: of numbers, of days, or unlike."""
    pairs = {
        "columns": [("m0", "m1"), ("m0", "m3"), ("m3", "m1")],
        "days": [_INNER_DAYS],
        "unlike": [("d1", "m0"), ("m1", "d2"), ("m2", "m1")],
    }[kind]
    (a, b), op = c.pick(pairs), c.pick(["=", "!=", ">", ">=", "<", "<="])
    if c.chance(0.5):
        a, b = b, a
    left, right = (ColumnRef(table="over", column=x) for x in (a, b))
    return ConditionTree(columns=ColumnsCompared(column=left, op=op, other=right))


def _inner_number(c: Chooser) -> Expression:
    return Expression(column=ColumnRef(table="over", column=c.pick(_INNER_NUMBERS)))


def _inner_tree(c: Chooser, *leaves: ConditionTree) -> ConditionTree:
    """A group of the leaves given and of conditions on the inner columns, in any order."""
    items: list[Condition | ConditionTree] = [*leaves, _inner_leaf(c)]
    if c.chance(0.4):
        op = c.pick([">", "<=", "!="])
        rate = Expression(op="/", left=_inner_number(c), right=_inner_number(c))
        items.append(ConditionTree(compared=NumbersCompared(expression=rate, op=op, value=2)))
    if c.chance(0.4) or len(items) < 2:
        items.append(_inner_leaf(c))
    kind = c.pick(["any_of", "none_of", "all_of"])
    tree = ConditionTree.model_validate({kind: items})
    return ConditionTree(none_of=[tree]) if c.chance(0.2) else tree


def over_condition_example(c: Chooser, kind: str | None = None) -> Example:
    """Each player's purchases on each platform first, then counted by conditions on what
    came of them."""
    w = expression_world(c)
    kind = kind or c.pick(OVER_CONDITION_KINDS)
    feats = set(w.features) | {"over", f"over.condition.{kind}"}
    inner = InnerQuery(
        measures=[
            Measure(table=PAY, aggregation="sum", column="amt", label="합"),
            Measure(table=PAY, aggregation="count", label="건수"),
            Measure(table=PAY, aggregation=c.pick(["min", "max"]), column="paid_on", label="첫날"),
            Measure(table=PAY, aggregation="max", column="qty", label="최대"),
        ],
        dimensions=[
            Dimension(table=PAY, column="player_id", label="대상"),
            Dimension(table=PAY, column="platform", label="플랫폼"),
            Dimension(table=PLAYERS, column="signup_on", label="가입일"),
        ],
        period=Period(start=date(2026, 7, 1), end=date(2026, 7, 31)) if c.chance(0.3) else None,
    )
    counted = Measure(table="over", aggregation="count", label="대상 수")
    spec: dict[str, Any] = {"over": inner, "measures": [counted]}
    dimensions: list[Dimension] = []

    def one() -> ConditionTree:
        """The condition the kind is of, alone or within a group."""
        if kind not in ("columns", "days", "unlike"):
            return _inner_tree(c)
        pair = _inner_pair(c, kind)
        return _inner_tree(c, pair) if c.chance(0.4) else pair

    if kind == "case":
        branches = [
            CaseBranch(
                when=c.pick([_inner_leaf(c), _inner_tree(c), _inner_pair(c, "days")]),
                then=c.pick([_inner_number(c), Expression(number=c.pick([0, 1, 2]))]),
            )
            for _ in range(c.int(1, 2))
        ]
        chosen = Case(branches=branches, otherwise=c.pick([None, Expression(number=0)]))
        spec["measures"].append(
            Measure(
                table="over",
                aggregation=c.pick(["sum", "avg", "min", "max"]),
                label="점수",
                expression=Expression(case=chosen),
            )
        )
    elif kind == "row_labels":
        when = lambda: c.pick([_inner_leaf(c), _inner_tree(c), _inner_pair(c, "columns")])  # noqa: E731
        dimensions.append(Dimension(table="over", label="구분", labels=_labels(c, when)))
    elif kind == "own" or c.chance(0.4):
        spec["measures"].append(counted.model_copy(update={"label": "곁", "filters": [one()]}))
    else:
        spec["filters"] = [one()]
    if c.chance(0.4):
        dimensions.append(Dimension(table="over", column="d1", label="플랫폼"))
    if c.chance(0.25):
        spec["filters"] = [*spec.get("filters", []), _inner_leaf(c)]
    return Example(w, QuerySpec(answerable=True, dimensions=dimensions, **spec), feats)


# A calculation in steps (definition table over.inner, D20): what the first question asks of each
# subject is a question of its own. Its rows are kept by a tree of conditions, each figure's by its
# own, a number chosen by a case, its rows and its groups labelled, an amount put in ranges, those
# with rows elsewhere apart from those without, a calendar of it (every period of it or those with
# rows), each subject's latest row or its first read, figures of two tables met, the period before,
# every registered subject shown (roster.every, D45); all of it read again by the question over it,
# which grades the subjects and counts them, or takes the top percents of them (D31). Then what
# no question may ask, inside one either, and a tree beside those percents, planned by neither.
STEP_KINDS = (
    "tree",
    "own",
    "case",
    "row_labels",
    "group_labels",
    "ranges",
    "elsewhere",
    "calendar",
    "latest",
    "tables",
    "moved",
    "every",
    "first_share",
    "refused",
)
_STEP_REFUSED = ("too_deep", "grain", "row_on_group", "as_figure", "top_share", "unlike")
# The texts a graded, ranged or labelled column of the inner result can be asked for.
_GRADES = ["높음", "보통", "NORMAL", "그 밖"]


@dataclass
class FirstMade:
    """A first question, and what it makes of each subject: the columns of its result read as
    numbers, as texts (each with values it holds) and as days."""

    query: InnerQuery
    numbers: list[str]
    texts: list[tuple[str, list[str]]] = field(default_factory=list)
    days: list[str] = field(default_factory=list)


def _made_leaf(c: Chooser, step: FirstMade) -> Condition:
    """A condition on what the first question made of a subject."""
    if step.days and c.chance(0.15):
        op = c.pick([">", ">=", "<", "=", "is null"])
        return Condition(table="over", column=c.pick(step.days), op=op, value="2026-07-02")
    if step.texts and c.chance(0.4):
        column, values = c.pick(step.texts)
        op = c.pick(["=", "!=", "in", "not in", "is null", "is not null"])
        value: Any = [c.pick(values)] if op in ("in", "not in") else c.pick(values)
        return Condition(table="over", column=column, op=op, value=value)
    op = c.pick([">", ">=", "<", "<=", "=", "!=", "is null", "is not null"])
    number = c.pick(["0", "1", "2", "5"])
    return Condition(table="over", column=c.pick(step.numbers), op=op, value=number)


def _made_when(c: Chooser, step: FirstMade) -> Condition | ConditionTree:
    if c.chance(0.6):
        return _made_leaf(c, step)
    kind = c.pick(["all_of", "any_of", "none_of"])
    leaves = [_made_leaf(c, step) for _ in range(c.int(1, 2))]
    if c.chance(0.3):
        number = Expression(column=ColumnRef(table="over", column=c.pick(step.numbers)))
        half = Expression(op=c.pick(["*", "/"]), left=number, right=Expression(number=2))
        op = c.pick([">", "<=", "!="])
        leaves.append(
            ConditionTree(compared=NumbersCompared(expression=half, op=op, value=c.pick([0, 1, 5])))
        )
    return ConditionTree.model_validate({kind: leaves})


def _asked_again(c: Chooser, step: FirstMade) -> QuerySpec:
    """The question over what the first one made of each subject: how many there are and a figure
    of theirs again, by a grade given each or by what the first one called it, of the subjects a
    condition keeps."""
    counted = Measure(table="over", aggregation="count", label="대상 수")
    measures = [counted]
    if c.chance(0.7):
        how = c.pick(["sum", "avg", "min", "max", "count", "count_distinct"])
        again = Measure(table="over", aggregation=how, column=c.pick(step.numbers), label="다시")
        if c.chance(0.25):
            again = again.model_copy(update={"filters": [_made_when(c, step)]})
        measures.append(again)
    if step.texts and c.chance(0.2):
        column, _ = c.pick(step.texts)
        measures.append(
            Measure(table="over", aggregation="count_distinct", column=column, label="가짓수")
        )
    dimensions = []
    if c.chance(0.55):
        graded = _labels(c, lambda: _made_when(c, step))
        dimensions.append(Dimension(table="over", label="등급", labels=graded))
    if step.texts and c.chance(0.4):
        column, _ = c.pick(step.texts)
        dimensions.append(Dimension(table="over", column=column, label="기준"))
    spec: dict[str, Any] = {}
    if c.chance(0.3):
        spec["filters"] = [_made_when(c, step)]
    if dimensions and c.chance(0.2):
        at = c.int(0, len(measures) - 1)
        spec["compare"] = [MeasureCompare(measure=at, op=c.pick([">", "<=", "!="]), value=1)]
    if dimensions and c.chance(0.2):
        spec["sort"] = Sort(measure=c.int(0, len(measures) - 1), lowest=c.chance(0.5))
    elif dimensions and c.chance(0.2):
        spec["top"] = Top(n=c.int(1, 2), measure=c.int(0, len(measures) - 1))
    return QuerySpec(
        answerable=True, over=step.query, measures=measures, dimensions=dimensions, **spec
    )


def _own_condition(c: Chooser, w: World) -> Condition | ConditionTree:
    """A condition of one figure of the purchases: a leaf, a tree of them, numbers compared."""
    return c.pick(
        [
            _leaf(c, w),
            _across(c, w),
            _tree(c, w, c.pick(["all_of", "any_of", "none_of"]), depth=c.int(0, 1)),
            _compared(c),
        ]
    )


def _figures_of_purchases(c: Chooser, n: int) -> list[Measure]:
    return c.subset(
        [
            Measure(table=PAY, aggregation="sum", column="amt", label="합"),
            Measure(table=PAY, aggregation="count", label="건수"),
            Measure(table=PAY, aggregation="max", column="amt", label="최대"),
            Measure(table=PAY, aggregation="sum", column="qty", label="개수"),
            Measure(table=PAY, aggregation="avg", column="qty", label="평균 개수"),
            Measure(table=PAY, aggregation="count_distinct", column="platform", label="플랫폼 수"),
        ],
        n,
        n,
    )


def _of_a_table(c: Chooser, table: str) -> Measure:
    """A figure of one of the tables of a player's rows, of no condition."""
    options = {
        PAY: [("sum", "amt"), ("count", None), ("max", "amt"), ("sum", "qty"), ("avg", "amt")],
        LOGINS: [("count", None), ("count", None), ("count_distinct", "player_id")],
        DAILY: [("count", None), ("sum", "level"), ("max", "level"), ("count_distinct", "grade")],
    }[table]
    aggregation, column = c.pick(options)
    label = {PAY: "구매", LOGINS: "접속", DAILY: "상태"}[table]
    return Measure(table=table, aggregation=aggregation, column=column, label=label)


def _player_leaf(c: Chooser, via: Sequence[str] = ()) -> Condition:
    """A condition on the player a row is of, which the rows of every table reach."""
    column, op, value = c.pick(
        [
            ("country", c.pick(["=", "!="]), "KR"),
            ("country", "in", ["KR", "JP"]),
            ("country", c.pick(["is null", "is not null"]), ""),
            ("player_id", c.pick(["=", "!="]), "p1"),
            ("player_id", c.pick(["in", "not in"]), ["p1", "p2"]),
            ("signup_on", c.pick([">=", "<"]), "2026-07-02"),
            ("score", c.pick([">", "<=", "!="]), "0"),
        ]
    )
    return Condition(table=PLAYERS, column=column, op=op, value=value, via=list(via))


def _player_tree(c: Chooser, via: Sequence[str] = ()) -> ConditionTree:
    """A tree of conditions on the player each row is of, or a number of the player's compared."""
    score = Expression(column=ColumnRef(table=PLAYERS, column="score", via=list(via)))
    twice = Expression(op=c.pick(["*", "+"]), left=score, right=_number(c))
    op = c.pick([">", ">=", "<", "!="])
    compared = ConditionTree(compared=NumbersCompared(expression=twice, op=op, value=1))
    if c.chance(0.2):
        return compared
    leaves: list[Condition | ConditionTree] = [_player_leaf(c, via), _player_leaf(c, via)]
    if c.chance(0.3):
        leaves.append(compared)
    tree = ConditionTree.model_validate({c.pick(["any_of", "none_of", "all_of"]): leaves})
    return ConditionTree(none_of=[tree]) if c.chance(0.2) else tree


def _own_of(c: Chooser, w: World, table: str) -> Condition | ConditionTree:
    """A condition of one table's figure alone: of its own columns, of its player's or of both."""
    if table == PAY:
        return _own_condition(c, w)
    own: list[Condition] = {
        LOGINS: [],
        DAILY: [_cond(c, DAILY, "grade", "code"), _cond(c, DAILY, "level", "number")],
    }[table]
    kept = [x for x in own if x.value != []]
    if c.chance(0.4) or not kept:
        return c.pick([_player_leaf(c), _player_tree(c)])
    leaves = [c.pick(kept), _player_leaf(c)]
    kind = c.pick(["any_of", "none_of", "all_of"])
    return c.pick([leaves[0], ConditionTree.model_validate({kind: leaves})])


def _in_days(c: Chooser, w: World, tables: Sequence[str], start: date, end: date) -> Period:
    """A period, on one of the purchases' dates by its name where they have two (mostly)."""
    named = w.second_date and PAY in tables and c.chance(0.8)
    on = ColumnRef(table=PAY, column=c.pick(["paid_on", "shipped_on"])) if named else None
    return Period(start=start, end=end, column=on)


def _july(c: Chooser, w: World, tables: Sequence[str], p: float) -> Period | None:
    return _in_days(c, w, tables, date(2026, 7, 1), date(2026, 7, 31)) if c.chance(p) else None


def _tables_met(c: Chooser) -> list[str]:
    return c.pick(
        [[PAY, LOGINS], [LOGINS, PAY], [PAY, DAILY], [DAILY, LOGINS], [PAY, LOGINS, DAILY]]
    )


def _first_step(c: Chooser, w: World, kind: str, feats: set[str]) -> FirstMade:
    """The first question of the kind asked, of each player's purchases or of each player's rows
    of several tables."""
    subject = Dimension(table=PAY, column="player_id", label="대상")
    named = Dimension(table=PLAYERS, column="player_id", label="대상")
    platform = Dimension(table=PAY, column="platform", label="플랫폼")
    country = Dimension(table=PLAYERS, column="country", label="국가")
    texts: list[tuple[str, list[str]]] = []
    dims = [c.pick([subject, named])]
    beside = c.pick([None, None, platform, country])
    if beside is not None and kind not in ("ranges", "row_labels", "elsewhere", "tables"):
        dims.append(beside)
        texts.append(("d1", ["aos", "ios"] if beside is platform else ["KR", "JP"]))
    inner: dict[str, Any] = {"period": _july(c, w, [PAY], 0.35)}
    days: list[str] = []
    measures = _figures_of_purchases(c, c.int(1, 3))
    if kind == "tree":
        inner["filters"] = [_own_condition(c, w)]
        if c.chance(0.3):
            inner["filters"].append(_leaf(c, w))
        if not any(isinstance(x, ConditionTree) for x in inner["filters"]):
            inner["filters"] = [ConditionTree(any_of=[*inner["filters"], _leaf(c, w)])]
    elif kind == "own":
        measures = [
            m.model_copy(update={"filters": [_own_condition(c, w)]}) if c.chance(0.75) else m
            for m in measures
        ]
        if c.chance(0.3):
            inner["filters"] = [_leaf(c, w)]
        if all(m.filters for m in measures):
            feats.add("step.own.every")
    elif kind == "case":
        how = c.pick(["sum", "avg", "min", "max"])
        measures = [
            Measure(table=PAY, aggregation=how, label="점수", expression=_case(c, w)),
            *measures[:1],
        ]
    elif kind == "row_labels":
        when = lambda: _own_condition(c, w)  # noqa: E731
        dims.append(Dimension(table=PAY, label="구분", labels=_labels(c, when)))
        texts.append(("d1", _GRADES))
    elif kind == "group_labels":
        n = len(measures)
        measures.append(Measure(label="상태", labels=_labels(c, lambda: _figures_tree(c, n))))
        texts.append((f"m{n}", _GRADES))
        if c.chance(0.3):
            inner["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<=", "!="]), value=1)]
    elif kind == "ranges":
        edges = c.pick([[2, 5], [1], [0, 3, 10]])
        ranged = Dimension(table=PAY, column=c.pick(["amt", "qty"]), label="구간", bins=edges)
        dims.append(ranged)
        texts.append(("d1", [f"< {edges[0]}", f"≥ {edges[-1]}"]))
    elif kind == "elsewhere":
        asked = _rows_in(c, w, PAY, feats).model_copy(update={"present": True})
        dims.append(Dimension(table=PAY, column="", label="유무", rows_in=asked))
        texts.append(("d1", ["있음", "없음"]))
        if c.chance(0.4):
            inner["filters"] = [_own_condition(c, w)]
    elif kind == "calendar":
        grain = c.pick(["month", "month", "week", "day"])
        when_ = Dimension(
            table=PAY, column=_time_column(w, PAY), label="기간", time_grain=grain,
            fill=c.chance(0.6),
        )  # fmt: skip
        dims.append(when_)
        if c.chance(0.4):
            inner["filters"] = [_own_condition(c, w)]
        elif c.chance(0.4):
            # Of figures each of conditions of its own, a calendar is of a period asked for: one
            # of the rows' own buckets is not planned (derived: the groups are the question's).
            own = _own_condition(c, w)
            measures = [m.model_copy(update={"filters": [own]}) for m in measures]
            inner["period"] = inner["period"] or _july(c, w, [PAY], 1.0)
        days.append(f"d{len(dims) - 1}")
    elif kind == "latest":
        time = _time_column(w, PAY)
        how = c.pick(["last", "last", "first"])
        read = c.subset(["amt", "qty", "platform", "tier"], 1, 3)
        if not {"amt", "qty"} & set(read):
            read.append("qty")
        measures = [Measure(table=PAY, aggregation=how, column=x, by=time, label=x) for x in read]
        texts += [
            (f"m{i}", {"platform": ["aos", "ios"], "tier": ["gold", "silver"]}[x])
            for i, x in enumerate(read)
            if x in ("platform", "tier")
        ]
        if c.chance(0.4):
            measures.append(Measure(table=PAY, aggregation="count", label="건수"))
        if c.chance(0.3):
            inner["filters"] = [_own_condition(c, w)]
        elif c.chance(0.3):
            own = _own_condition(c, w)
            measures = [m.model_copy(update={"filters": [own]}) for m in measures]
    elif kind == "tables":
        dims = [named]
        if c.chance(0.4):
            dims.append(country)
            texts.append(("d1", ["KR", "JP"]))
        tables = _tables_met(c)
        measures = [_of_a_table(c, t) for t in tables]
        inner["period"] = _july(c, w, tables, 0.35)
        if c.chance(0.5):
            measures = [
                m.model_copy(update={"filters": [_own_of(c, w, m.table or "")]})
                if c.chance(0.8)
                else m
                for m in measures
            ]
        if c.chance(0.35):
            inner["filters"] = [c.pick([_player_leaf(c), _player_tree(c)])]
        if c.chance(0.3):
            op = c.pick(["ratio", "difference"])
            measures.append(Measure(label="둘로", derive=Derived(op=op, of=0, other=1)))
        if c.chance(0.2):
            inner["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<="]), value=1)]
        if c.chance(0.2):
            inner["top"] = Top(n=c.int(1, 3), measure=c.int(0, 1))
        if all(m.filters or m.derive for m in measures):
            feats.add("step.tables.every_own")
    elif kind == "moved":
        start, end = c.pick(PERIODS[:5])
        inner["period"] = _in_days(c, w, [PAY], start, end)
        own = {"filters": [_own_condition(c, w)]} if c.chance(0.7) else {}
        now = measures[0].model_copy(update=own)
        before = {"label": "전", **_moved(c)}
        if own and c.chance(0.4):
            before["filters"] = [_own_condition(c, w)]
        measures = [now, now.model_copy(update=before)]
        if c.chance(0.4):
            op = c.pick(["change_rate", "difference"])
            measures.append(Measure(label="증감", derive=Derived(op=op, of=0, other=1)))
        if c.chance(0.3):
            inner["filters"] = [_leaf(c, w)]
    else:
        raise ValueError(kind)
    numbers = [
        f"m{i}"
        for i, m in enumerate(measures)
        if m.labels is None and f"m{i}" not in {name for name, _ in texts}
    ]
    if kind == "latest" and c.chance(0.4):
        time = _time_column(w, PAY)
        if w.snapshot.table(PAY).columns[0].type == "date":
            measures.append(Measure(table=PAY, aggregation="max", column=time, label="마지막 날"))
            days.append(f"m{len(measures) - 1}")
    return FirstMade(InnerQuery(measures=measures, dimensions=dims, **inner), numbers, texts, days)


def _every_step(c: Chooser, w: World, feats: set[str]) -> FirstMade:
    """A first question asked of every registered player: of the purchases or of the rows of
    several tables, its figures of conditions or of none, one of no row there included."""
    of = c.pick(["tree", "own", "own", "case", "latest", "tables", "tables", "moved"])
    feats.add(f"step.every.{of}")
    step = _first_step(c, w, of, feats)
    dims = [d.model_copy(update={"fill": i == 0}) for i, d in enumerate(step.query.dimensions)]
    if dims[-1].column == "platform":
        # What a purchase was made on is of no player: a player there is no purchase of has none.
        dims = dims[:1]
        step.texts = [x for x in step.texts if x[0] != "d1"]
    elif len(dims) > 1 and c.chance(0.5):
        dims[1] = dims[1].model_copy(update={"fill": True})
    return replace(step, query=step.query.model_copy(update={"dimensions": dims}))


def _first_share(c: Chooser, figures: int, kept: Sequence[Any] = ()) -> dict[str, Any]:
    """The top percents of the subjects by a figure of theirs: it, and how many they are."""
    by = f"m{c.int(0, figures - 1)}"
    how = c.pick(["sum", "avg", "min", "max"])
    first = Measure(
        table="over", aggregation=how, column=by, label="상위", ranked_by=by, filters=list(kept)
    )
    number = Measure(table="over", aggregation="count", column="d0", label="상위 수", ranked_by=by)
    share = TopShare(percents=c.pick(TOP_PERCENTS))
    return {"measures": [first, *([number] if c.chance(0.5) else [])], "top_share": share}


def _refused_step(c: Chooser, w: World, why: str) -> QuerySpec:
    """What a first question may not ask, as none may (its own checks are made of it too), or
    what neither plans beside a share of the subjects."""
    dims = [Dimension(table=PAY, column="player_id", label="대상")]
    measures = _figures_of_purchases(c, 1)
    inner: dict[str, Any] = {}
    if why == "too_deep":
        inner["filters"] = [_nested(c, w, CONDITION_DEPTH + 1)]
    elif why == "grain":
        inner["filters"] = [ConditionTree(any_of=[_figure(c, 1), _leaf(c, w)])]
    elif why == "row_on_group":
        measures.append(Measure(label="상태", labels=_labels(c, lambda: _leaf(c, w))))
    elif why == "as_figure":
        measures.append(Measure(label="상태", labels=_labels(c, lambda: _figure(c, 1))))
        if c.chance(0.5):
            inner["top"] = Top(n=1, measure=1)
        else:
            inner["compare"] = [MeasureCompare(measure=1, op=">", value=1)]
    elif why == "unlike":  # a text with a number
        unlike = ColumnsCompared(
            column=ColumnRef(table=PAY, column="tier"),
            op=c.pick(["=", "<"]),
            other=ColumnRef(table=PAY, column="qty"),
        )
        inner["filters"] = [ConditionTree(columns=unlike)]
    again: dict[str, Any] = {
        "measures": [Measure(table="over", aggregation="count", label="대상 수")]
    }
    if why == "top_share":
        kept = ConditionTree(
            any_of=[
                _made_leaf(c, FirstMade(InnerQuery(measures=[], dimensions=[]), ["m0"]))
                for _ in range(2)
            ]
        )
        again = _first_share(c, 1, [kept])
    over = InnerQuery(measures=measures, dimensions=dims, **inner)
    return QuerySpec(answerable=True, over=over, **again)


def step_example(c: Chooser, kind: str | None = None) -> Example:
    """A calculation in steps: a first question of each player, graded and counted again."""
    w = expression_world(c)
    kind = kind or c.pick(STEP_KINDS)
    feats = set(w.features) | {"over", f"step.{kind}"}
    if kind == "refused":
        why = c.pick(_STEP_REFUSED)
        feats.add(f"step.refused.{why}")
        return Example(w, _refused_step(c, w, why), feats)
    if kind == "first_share":
        of = c.pick(["tree", "own", "case", "row_labels", "ranges", "tables"])
        feats.add(f"step.first_share.{of}")
        step = _first_step(c, w, of, feats)
        if step.query.top is not None:
            step.query = step.query.model_copy(update={"top": None})
        asked = _first_share(c, len(step.numbers))
        return Example(w, QuerySpec(answerable=True, over=step.query, **asked), feats)
    step = _every_step(c, w, feats) if kind == "every" else _first_step(c, w, kind, feats)
    return Example(w, _asked_again(c, step), feats)


# The figures of several tables (definition table across.via, D57; cond.tree, expression.case,
# dim.labels and measure.labels of D36-D39 asked of them): each table's rows by the way they
# reach the player the conditions and the breakdowns are of, each figure's own conditions of its
# own table's; the same asked of each player first ("inner"); a period of the row each row
# belongs to, of a table of several dates (period.parent, D54); a way named to one table's player
# ("via"), which those of a table whose rows belong to it follow ("via_beside"); what is asked of
# rows that belong to those of one of the tables, asked of these ("belonging", D80); and what is
# refused, by both.
ACROSS_KINDS = (
    "tree",
    "own",
    "case",
    "row_labels",
    "group_labels",
    "calendar",
    "moved",
    "inner",
    "via",
    "via_inner",
    "via_beside",
    "dates",
    "refused",
    "by_code",
    "by_key",
    "belonging",
)
_ACROSS_REFUSED = ("unreachable", "case_elsewhere", "several_ways", "no_way", "grain", "as_figure")
BUYER, GIVEN = "pay.buyer", "pay.given"


def two_ways_world(c: Chooser) -> World:
    """`expression_world`, each purchase naming two players: who bought it and who it was given
    to (another, none, or one there is not). A login names the one who logged in."""
    w = expression_world(c)
    pay = w.snapshot.table(PAY)
    held = [r[0] for r in w.rows[PLAYERS]]
    w.rows[PAY] = [(*r, c.pick([*(held or ["p1"]), "p9", None])) for r in w.rows[PAY]]
    columns = [*pay.columns, _col("given_to", "string", "identifier")]
    tables = [
        pay.model_copy(update={"columns": columns}) if t.id == PAY else t for t in w.snapshot.tables
    ]
    joins = []
    for j in w.snapshot.joins:
        if (j.child_table, j.parent_table) == (PAY, PLAYERS):
            given = _join(PAY, PLAYERS, [("given_to", "player_id")], False)
            joins += [
                j.model_copy(update={"id": BUYER}),
                given.model_copy(update={"id": GIVEN}),
            ]
        else:
            joins.append(j)
    w.snapshot = w.snapshot.model_copy(update={"tables": tables, "joins": joins})
    w.features.add("two_ways")
    return w


def _of_several(c: Chooser, w: World, kind: str, via: Sequence[str] = ()) -> dict[str, Any]:
    """The figures of two or three tables and what is asked of them all; `via`: the way a
    purchase names its player, said of what is read of the player."""
    tables = _tables_met(c)
    if via and PAY not in tables:
        tables = [PAY, *tables[:1]]
    measures = [_of_a_table(c, t) for t in tables]
    n = len(measures)
    if kind == "own":
        measures = [
            m.model_copy(update={"filters": [_own_of(c, w, m.table or "")]}) if c.chance(0.8) else m
            for m in measures
        ]
    elif kind == "case":
        first = tables.index(PAY) if PAY in tables else 0
        table = tables[first]
        chosen = (
            _case(c, w)
            if table == PAY
            else Expression(
                case=Case(
                    branches=[CaseBranch(when=_own_of(c, w, table), then=Expression(number=2))],
                    otherwise=c.pick([None, Expression(number=1)]),
                )
            )
        )
        how = c.pick(["sum", "avg", "max"])
        measures[first] = Measure(table=table, aggregation=how, label="점수", expression=chosen)
    dims = c.subset(
        [
            Dimension(table=PLAYERS, column="country", label="국가", via=list(via)),
            Dimension(table=PLAYERS, column="player_id", label="회원", via=list(via)),
        ],
        0,
        1,
    )
    spec: dict[str, Any] = {}
    if kind == "tree" or c.chance(0.25):
        spec["filters"] = [_player_tree(c, via)]
        if c.chance(0.3):
            spec["filters"].append(_player_leaf(c, via))
    elif c.chance(0.25):
        spec["filters"] = [_player_leaf(c, via)]
    if kind == "row_labels" or (via and c.chance(0.35)):
        when = lambda: c.pick([_player_leaf(c, via), _player_tree(c, via)])  # noqa: E731
        dims.append(Dimension(table=PLAYERS, label="구분", labels=_labels(c, when)))
    if kind == "group_labels" or c.chance(0.1):
        measures.append(Measure(label="상태", labels=_labels(c, lambda: _figures_tree(c, n))))
        if not dims:
            dims = [Dimension(table=PLAYERS, column="country", label="국가", via=list(via))]
    if kind == "calendar":
        first = tables[0]
        grain = c.pick(["month", "month", "week", "day"])
        when_ = _time_column(w, first)
        dims = [Dimension(table=first, column=when_, label="기간", time_grain=grain), *dims[:1]]
    spec["period"] = _july(c, w, tables, 0.4)
    if dims and c.chance(0.25):
        spec["compare"] = [MeasureCompare(measure=c.int(0, n - 1), op=c.pick([">", "<="]), value=1)]
    if dims and kind != "calendar" and c.chance(0.2):
        spec["sort"] = Sort(measure=c.int(0, n - 1), lowest=c.chance(0.5))
    elif dims and kind != "calendar" and c.chance(0.2):
        spec["top"] = Top(n=c.int(1, 3), measure=c.int(0, n - 1))
    if kind == "moved":
        start, end = c.pick(PERIODS[:5])
        spec["period"] = _in_days(c, w, tables, start, end)
        at = c.int(0, n - 1)
        before = {"label": "전", **_moved(c)}
        if c.chance(0.5):
            before["filters"] = [_own_of(c, w, tables[at])]
        measures.append(measures[at].model_copy(update=before))
        if c.chance(0.4):
            of = Derived(op=c.pick(["change_rate", "difference"]), of=at, other=n)
            measures.append(Measure(label="증감", derive=of))
    elif c.chance(0.2):
        op = c.pick(["ratio", "difference"])
        measures.append(Measure(label="둘로", derive=Derived(op=op, of=0, other=1)))
    return {"measures": measures, "dimensions": dims, **spec}


def _of_each_first(c: Chooser, asked: dict[str, Any], via: Sequence[str] = ()) -> QuerySpec:
    """The figures of several tables asked of each player first, then graded and counted."""
    named = Dimension(table=PLAYERS, column="player_id", label="대상", via=list(via))
    others = [d for d in asked["dimensions"] if d.column != "player_id"]
    texts = [
        (f"d{i}", _GRADES if d.labels else ["KR", "JP"]) for i, d in enumerate(others, start=1)
    ]
    measures = asked["measures"]
    texts += [(f"m{i}", _GRADES) for i, m in enumerate(measures) if m.labels]
    numbers = [f"m{i}" for i, m in enumerate(measures) if not m.labels]
    every = not any(d.labels for d in others) and c.chance(0.4)
    query = InnerQuery(
        measures=measures,
        # What a row is labelled is of no player: which a player of no row would have is not known.
        dimensions=[named.model_copy(update={"fill": every}), *others],
        filters=asked.get("filters", []),
        period=asked["period"],
        compare=asked.get("compare", []),
        top=asked.get("top"),
    )
    return _asked_again(c, FirstMade(query, numbers, texts))


def _dates_of_several(c: Chooser) -> Example:
    """Lines of several dates, none of them said, beside the heads they are of, counted by the
    day of the heads; or the lines' own dates said, one of the two (D54)."""
    w = lines_world(c, dated=True)
    lines = w.snapshot.table(LINES)
    columns = [*lines.columns, _col("packed_on", "date", "time")]
    w.rows[LINES] = [(*r, c.pick([*DAYS, None])) for r in w.rows[LINES]]
    tables = [
        lines.model_copy(update={"columns": columns}) if t.id == LINES else t
        for t in w.snapshot.tables
    ]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    heads = c.pick(
        [
            Measure(table=HEADS, aggregation="count", label="주문"),
            Measure(table=HEADS, aggregation="count_distinct", column="player_id", label="회원"),
        ]
    )
    measures = [heads, _line_figure(c)]
    if c.chance(0.5):
        measures.reverse()
    dims = c.subset(
        [
            Dimension(table=HEADS, column="state", label="상태"),
            Dimension(table=PLAYERS, column="country", label="국가"),
        ],
        0,
        2,
    )
    start, end = c.pick(PERIODS)
    on = ColumnRef(table=HEADS, column="paid_on")
    filters: list[Condition | ConditionTree] = []
    if c.chance(0.4):
        kept = [
            Condition(table=HEADS, column="state", op="=", value="P"),
            Condition(table=PLAYERS, column="country", op="=", value="KR"),
        ]
        filters = [ConditionTree.model_validate({c.pick(["any_of", "none_of"]): kept})]
    asked = {
        "measures": measures,
        "dimensions": dims,
        "filters": filters,
        "period": Period(start=start, end=end, column=on),
    }
    feats = w.features | {"across.dates"}
    if c.chance(0.3):
        each = Dimension(table=HEADS, column="player_id", label="회원")
        texts = [(f"d{i}", ["P", "KR"]) for i, _ in enumerate(dims, start=1)]
        query = InnerQuery(**{**asked, "dimensions": [each, *dims]})
        return Example(w, _asked_again(c, FirstMade(query, ["m0", "m1"], texts)), feats)
    return Example(w, QuerySpec(answerable=True, **asked), feats)


def beside_world(c: Chooser) -> World:
    """`lines_world`, each head naming two players, whose it is and whom it is for, and each player
    the one who brought them. A line is of a head; in some worlds of the one before it too, or of
    the player who packed it."""
    w = lines_world(c, dated=True)
    players = [*(r[0] for r in w.rows[PLAYERS]), "p9", None]
    heads = [*HEAD_IDS, None]
    more = [
        (HEADS, "for_player", PLAYERS, players),
        (PLAYERS, "brought_by", PLAYERS, players),
        *([(LINES, "packed_by", PLAYERS, players)] if c.chance(0.5) else []),
        *([(LINES, "head_before", HEADS, heads)] if c.chance(0.25) else []),
    ]
    tables = {t.id: t for t in w.snapshot.tables}
    joins = [*w.snapshot.joins]
    for child, name, parent, held in more:
        w.rows[child] = [(*r, c.pick(held)) for r in w.rows[child]]
        columns = [*tables[child].columns, _col(name, "string", "identifier")]
        tables[child] = tables[child].model_copy(update={"columns": columns})
        key = "player_id" if parent == PLAYERS else "head_id"
        join = _join(child, parent, [(name, key)], False)
        joins.append(join.model_copy(update={"id": f"{child}.{name}"}))
        w.features.add(f"beside.{name}")
    w.snapshot = w.snapshot.model_copy(update={"tables": [*tables.values()], "joins": joins})
    return w


def _ways_beside(c: Chooser) -> Example:
    """Figures of the heads and of their lines, the players' beside them or not, by what a way
    named from any of the three says of a player, one for all that is asked of them or one each."""
    w = beside_world(c)
    of = {(HEADS, PLAYERS): [], (LINES, HEADS): [], (LINES, PLAYERS): [], (PLAYERS, PLAYERS): []}
    for join in w.snapshot.joins:
        of[join.child_table, join.parent_table].append(join.id)
    ways = [[i] for i in (*of[HEADS, PLAYERS], *of[LINES, PLAYERS])]
    ways += [[i, j] for i in of[LINES, HEADS] for j in of[HEADS, PLAYERS]]
    ways += [[*way, i] for i in of[PLAYERS, PLAYERS] for way in [*ways, []]]
    one = c.pick(ways) if c.chance(0.7) else None

    def via() -> list[str]:
        return one if one is not None else c.pick([*ways, []])

    def leaf() -> Condition:
        column, op, value = c.pick(
            [
                ("country", c.pick(["=", "!="]), "KR"),
                ("country", c.pick(["is null", "is not null"]), ""),
                ("player_id", c.pick(["in", "not in"]), ["p1", "p2"]),
                ("signup_on", c.pick([">=", "<"]), "2026-07-02"),
            ]
        )
        return Condition(table=PLAYERS, column=column, op=op, value=value, via=via())

    def tree() -> ConditionTree:
        leaves = [leaf(), leaf()]
        return ConditionTree.model_validate({c.pick(["any_of", "none_of", "all_of"]): leaves})

    measures = [
        c.pick(
            [
                Measure(table=HEADS, aggregation="count", label="주문"),
                Measure(table=HEADS, aggregation="count_distinct", column="state", label="상태 수"),
            ]
        ),
        c.pick(
            [
                Measure(table=LINES, aggregation="count", label="줄"),
                Measure(table=LINES, aggregation=c.pick(["sum", "max"]), column="qty", label="양"),
            ]
        ),
    ]
    if c.chance(0.3):
        measures.append(Measure(table=PLAYERS, aggregation="count", label="회원 수"))
    if c.chance(0.5):
        measures.reverse()
    dims = c.subset(
        [
            Dimension(table=PLAYERS, column="country", label="국가", via=via()),
            Dimension(table=PLAYERS, column="player_id", label="회원", via=via()),
            Dimension(
                table=PLAYERS, label="구분", labels=_labels(c, lambda: c.pick([leaf, tree])())
            ),
        ],
        0,
        2,
    )
    filters = [c.pick([leaf, tree])()] if not dims or c.chance(0.3) else []
    asked: dict[str, Any] = {"measures": measures, "filters": filters}
    if c.chance(0.25):
        start, end = c.pick(PERIODS)
        asked["period"] = Period(start=start, end=end)
    feats = w.features | {"across.via_beside", f"across.via_beside.{'one' if one else 'each'}"}
    if c.chance(0.25):
        each = Dimension(table=PLAYERS, column="player_id", label="대상", via=via())
        others = [d for d in dims if d.column != "player_id"]
        texts = [
            (f"d{i}", _GRADES if d.labels else ["KR", "JP"]) for i, d in enumerate(others, start=1)
        ]
        numbers = [f"m{i}" for i in range(len(measures))]
        step = InnerQuery(dimensions=[each, *others], **asked)
        return Example(w, _asked_again(c, FirstMade(step, numbers, texts)), feats)
    return Example(w, QuerySpec(answerable=True, dimensions=dims, **asked), feats)


NOTES = "o.notes"


def _by_code(c: Chooser) -> Example:
    """Figures of the lines and of the notes of the heads, neither of the heads' own or with it, by
    the player a head names: by the code the head holds and by what is known of that player, a way
    named to it from the lines, while the notes (and in some worlds the lines) name another of
    their own; the code a breakdown, a condition or neither."""
    w = lines_world(c)
    players = [*(r[0] for r in w.rows[PLAYERS]), "p9", None]
    heads = [*HEAD_IDS, "h9", None]
    w.rows[NOTES] = [(f"n{i}", c.pick(heads), c.pick([1, 2, 5, None])) for i in range(c.int(1, 10))]
    columns = [
        _col("note_id", "string", "identifier"),
        _col("head_id", "string", "identifier"),
        _col("score", "bigint", "measure"),
    ]
    notes = _table(NOTES, columns, key_columns=["note_id"], key_verified=True)
    tables = {t.id: t for t in (*w.snapshot.tables, notes)}
    to_head = _join(NOTES, HEADS, [("head_id", "head_id")], False)
    joins = [*w.snapshot.joins, to_head.model_copy(update={"id": "notes.head"})]
    more = [
        (NOTES, "written_by", PLAYERS, "player_id", players, 0.7),
        (LINES, "packed_by", PLAYERS, "player_id", players, 0.3),
        (HEADS, "for_player", PLAYERS, "player_id", players, 0.2),
        (NOTES, "head_before", HEADS, "head_id", heads, 0.15),
    ]
    for child, name, parent, key, held, often in more:
        if not c.chance(often):
            continue
        w.rows[child] = [(*r, c.pick(held)) for r in w.rows[child]]
        columns = [*tables[child].columns, _col(name, "string", "identifier")]
        tables[child] = tables[child].model_copy(update={"columns": columns})
        named = _join(child, parent, [(name, key)], False)
        joins.append(named.model_copy(update={"id": f"{child}.{name}"}))
        w.features.add(f"by_code.{name}")
    w.snapshot = w.snapshot.model_copy(update={"tables": [*tables.values()], "joins": joins})
    lines_to_head, head_to_player = (j.id for j in w.snapshot.joins[:2])
    way = [lines_to_head, head_to_player]
    code = {"table": HEADS, "column": "player_id", "via": c.pick([[], [], way[:1]])}
    measures = [
        _line_figure(c).model_copy(update={"filters": []}),
        Measure(table=NOTES, aggregation=c.pick(["sum", "max"]), column="score", label="점수"),
    ]
    if c.chance(0.3):
        measures[1] = Measure(table=NOTES, aggregation="count", label="메모")
    if c.chance(0.3):
        measures.append(Measure(table=HEADS, aggregation="count", label="주문"))
    if c.chance(0.4):
        measures.reverse()
    country = Dimension(table=PLAYERS, column="country", label="국가", via=way)
    of_them = Condition(table=PLAYERS, column="country", op="=", value="KR", via=way)
    dims = [country] if c.chance(0.7) else []
    filters: list[Condition | ConditionTree] = [] if dims and c.chance(0.7) else [of_them]
    kept = Condition(**code, op="in", value=["p1", "p2"])
    where = c.pick(["by", "by", "by", "kept", "none"])
    if where == "by":
        dims.insert(c.int(0, len(dims)), Dimension(**code, label="회원"))
    elif where == "kept":
        filters.append(kept if c.chance(0.7) else ConditionTree(all_of=[kept, of_them]))
    asked = {"measures": measures, "dimensions": dims, "filters": filters}
    feats = w.features | {"across.by_code", f"across.by_code.{where}"}
    return Example(w, QuerySpec(answerable=True, **asked), feats)


SLIPS, BOXES = "o.slips", "o.boxes"
_SAID_OF_A_HEAD = {SLIPS: ("method", ["cash", "card"]), BOXES: ("size", ["big", "small"])}


def _by_key(c: Chooser) -> Example:
    """Figures of tables that hold one row of each head, its slip and its box, beside the heads'
    and the lines': by the head's id as one of them holds it, and by what a slip or a box says of
    the head, a way named to it. Some of the rows counted are that slip or box themselves, or hold
    the id it is found by; some are of a head no row holds, or of none; and a box may name another
    slip besides its head's. No rule leaves rows out: of tables joined key to key it is a matter of
    its own (D3)."""
    w = lines_world(c)
    plain = [
        t.model_copy(
            update={
                "columns": [x.model_copy(update={"excludes_rows_when": None}) for x in t.columns]
            }
        )
        for t in w.snapshot.tables
    ]
    w.snapshot = w.snapshot.model_copy(update={"tables": plain})
    w.features -= {"rule", "inherited_rule"}
    heads = [*(r[0] for r in w.rows[HEADS]), "h8", "h9"]
    more, short = [], {HEADS: "heads", LINES: "lines"}
    for t, (said, values) in _SAID_OF_A_HEAD.items():
        short[t] = t.removeprefix("o.")
        of = [*c.subset(heads, 1, len(heads)), *[None] * c.int(0, 2)]
        w.rows[t] = [
            (f"{said[0]}{i}", head, c.pick([*values, None]), c.pick([1, 2, 5, None]))
            for i, head in enumerate(of)
        ]
        columns = [
            _col("id", "string", "identifier"),
            _col("head_id", "string", "identifier"),
            _col(said, "string", "code"),
            _col("amount", "bigint", "measure"),
        ]
        keys = {"key_columns": ["id"], "key_verified": True, "unique_sets": [["head_id"]]}
        more.append(_table(t, columns, **keys))
    joins, ways = [*w.snapshot.joins], {(LINES, HEADS): w.snapshot.joins[0].id}
    drawn = [(HEADS, SLIPS, 0.9), (SLIPS, HEADS, 0.9), (HEADS, BOXES, 0.8), (BOXES, HEADS, 0.8)]
    drawn += [(BOXES, SLIPS, 0.4), (SLIPS, BOXES, 0.3), (LINES, SLIPS, 0.3)]
    for child, parent, often in drawn:
        if c.chance(often):
            ways[child, parent] = f"{short[child]}.{short[parent]}"
            join = _join(child, parent, [("head_id", "head_id")], False)
            joins.append(join.model_copy(update={"id": ways[child, parent]}))
    if c.chance(0.35):
        others = [*(r[0] for r in w.rows[SLIPS]), "m9", None]
        w.rows[BOXES] = [(*r, c.pick(others)) for r in w.rows[BOXES]]
        columns = [*more[1].columns, _col("other_slip", "string", "identifier")]
        more[1] = more[1].model_copy(update={"columns": columns})
        other = _join(BOXES, SLIPS, [("other_slip", "id")], False)
        joins.append(other.model_copy(update={"id": "boxes.other"}))
        w.features.add("across.by_key.other_slip")
    tables = [*w.snapshot.tables, *more]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables, "joins": joins})
    figures = {
        HEADS: Measure(table=HEADS, aggregation="count", label="주문"),
        LINES: _line_figure(c).model_copy(update={"filters": []}),
    }
    for t, label in ((SLIPS, "전표"), (BOXES, "상자")):
        made = (
            {"aggregation": "count"}
            if c.chance(0.4)
            else {"aggregation": "sum", "column": "amount"}
        )
        figures[t] = Measure(table=t, label=label, **made)
    counted = c.pick(
        [
            (HEADS, SLIPS),
            (HEADS, BOXES),
            (HEADS, SLIPS, BOXES),
            (HEADS, LINES),
            (LINES, SLIPS),
            (BOXES, SLIPS),
        ]
    )
    goal = c.pick([SLIPS, SLIPS, BOXES])
    begun = c.pick([t for t in counted if t != goal])
    on = [(LINES, HEADS), (HEADS, goal)] if begun == LINES else [(begun, goal)]
    said, values = _SAID_OF_A_HEAD[goal]
    told = {"table": goal, "column": said, "via": [ways[x] for x in on if x in ways]}
    code = {"table": HEADS if begun == LINES else begun, "column": "head_id"}
    dims = [Dimension(**told, label="종류")] if c.chance(0.7) else []
    filters = [] if dims and c.chance(0.7) else [Condition(**told, op="=", value=c.pick(values))]
    where = c.pick(["by", "by", "by", "kept", "none"])
    if where == "by":
        dims.insert(c.int(0, len(dims)), Dimension(**code, label="주문 번호"))
    elif where == "kept":
        filters.append(Condition(**code, op="in", value=["h1", "h2", "h9"]))
    measures = [figures[t] for t in (counted if c.chance(0.6) else counted[::-1])]
    asked = {"measures": measures, "dimensions": dims, "filters": filters}
    feats = w.features | {"across.by_key", f"across.by_key.{where}"}
    return Example(w, QuerySpec(answerable=True, **asked), feats)


def _of_a_line(c: Chooser) -> Condition | ConditionTree:
    """A condition a line holds, by itself or by its head and its player: a head has several lines,
    and a player several heads."""
    kind = c.pick(["leaf", "leaf", "all", "any", "none", "number", "deep"])
    lines = [
        Condition(table=LINES, column="goods", op="=", value="a"),
        Condition(table=LINES, column="goods", op="!=", value="b"),
        Condition(table=LINES, column="qty", op=">=", value="2"),
        Condition(table=LINES, column="qty", op="<", value="10"),
        Condition(table=LINES, column="goods", op="is null", value=""),
    ]
    heads = [
        Condition(table=HEADS, column="state", op="=", value="P"),
        Condition(table=HEADS, column="state", op="is null", value=""),
    ]
    players = [
        Condition(table=PLAYERS, column="country", op="=", value="KR"),
        Condition(table=PLAYERS, column="country", op="not in", value=["KR"]),
    ]
    if kind == "leaf":
        return c.pick([*lines, *heads, *players])
    if kind == "all":
        return ConditionTree(all_of=[c.pick(lines), c.pick([*lines, *heads, *players])])
    if kind in ("any", "none"):
        # Of the lines alone, or of what a head or a player could hold without one as well.
        second = c.pick([*lines, *lines, *heads, *players])
        return ConditionTree(**{f"{kind}_of": [c.pick(lines), second]})
    # A number of the line and of its player, as a score of a case and of whose it is.
    qty = Expression(column=ColumnRef(table=LINES, column="qty"))
    twice = CaseBranch(when=c.pick([*heads, *players]), then=Expression(number=2))
    by = Expression(case=Case(branches=[twice], otherwise=Expression(number=1)))
    over = NumbersCompared(
        expression=Expression(op=c.pick(["*", "/"]), left=qty, right=by),
        op=c.pick([">", ">=", "<"]),
        value=c.pick([1, 2, 4]),
    )
    number = ConditionTree(compared=over)
    if kind == "number":
        return number
    return ConditionTree(all_of=[ConditionTree(any_of=[number, c.pick(lines)]), number])


def _belonging(c: Chooser) -> Example:
    """Figures of players, of their heads and of the lines of those, by what the lines or the heads
    are: a player is counted whose line it is, once (D80). A line of no head, and a head of no
    player, are of nobody; one that a rule leaves out is no line of theirs."""
    w = lines_world(c)
    who = {"aggregation": "count_distinct", "column": "player_id"}
    figures = {
        PLAYERS: Measure(table=PLAYERS, label="사람", **c.pick([{"aggregation": "count"}, who])),
        HEADS: c.pick(
            [
                Measure(metric="o.heads.heads", label="주문"),
                Measure(table=HEADS, label="주문", **who),
                Measure(table=HEADS, aggregation="count", label="주문"),
            ]
        ),
        LINES: _line_figure(c),
    }
    counted = c.pick([(PLAYERS, LINES), (HEADS, LINES), (PLAYERS, HEADS), (PLAYERS, HEADS, LINES)])
    measures = [figures[t] for t in (counted if c.chance(0.6) else counted[::-1])]
    filters = [_of_a_line(c) for _ in range(c.pick([1, 1, 2]))]
    by = c.pick(["none", "none", "none", "country", "state"])
    of = {"country": (PLAYERS, "country"), "state": (HEADS, "state")}.get(by)
    dims = [Dimension(table=of[0], column=of[1], label="기준")] if of is not None else []
    feats = w.features | {"across.belonging", f"across.belonging.by_{by}"}
    if by != "none" and c.chance(0.4):
        inner = InnerQuery(measures=measures, dimensions=dims, filters=filters)
        again = [
            Measure(table="over", aggregation="sum", column=f"m{i}", label=f"합 {i}")
            for i in range(len(measures))
        ]
        feats.add("across.belonging.inner")
        return Example(w, QuerySpec(answerable=True, measures=again, over=inner), feats)
    asked = {"measures": measures, "dimensions": dims, "filters": filters}
    return Example(w, QuerySpec(answerable=True, **asked), feats)


def _across_refused(c: Chooser, why: str) -> Example:
    """What figures of several tables may not be asked: a column one of them has no way to, a
    way none of them starts, one of several not named, and what no question may be."""
    w = two_ways_world(c) if why in ("several_ways", "no_way") else expression_world(c)
    measures = [_of_a_table(c, PAY), _of_a_table(c, LOGINS)]
    spec: dict[str, Any] = {}
    if why == "unreachable":  # a login was made on no platform
        elsewhere = Condition(table=PAY, column="platform", op="=", value="aos")
        tree = ConditionTree(any_of=[elsewhere, _player_leaf(c)])
        if c.chance(0.5):
            spec["filters"] = [tree]
        else:
            labels = Labels(branches=[LabelBranch(when=tree, label="x")], otherwise="y")
            spec["dimensions"] = [Dimension(table=PLAYERS, label="구분", labels=labels)]
    elif why == "case_elsewhere":  # a login's number of a purchase's column
        when = Condition(table=PAY, column="platform", op="=", value="aos")
        case = Case(branches=[CaseBranch(when=when, then=Expression(number=1))])
        scored = Expression(case=case)
        measures[1] = Measure(table=LOGINS, aggregation="sum", label="점수", expression=scored)
    elif why in ("several_ways", "no_way"):
        # A purchase names two players, neither said; or the way said is a day's of a player.
        via = [] if why == "several_ways" else [f"{DAILY}->{PLAYERS}"]
        if c.chance(0.4):
            spec["filters"] = [_player_tree(c, via)]
        else:
            by = c.pick(["country", "player_id"])
            spec["dimensions"] = [Dimension(table=PLAYERS, column=by, label="기준", via=via)]
    elif why == "grain":
        spec["filters"] = [ConditionTree(any_of=[_figure(c, 2), _player_leaf(c)])]
    else:  # a label is no figure to order by
        measures.append(Measure(label="상태", labels=_labels(c, lambda: _figure(c, 2))))
        spec["dimensions"] = [Dimension(table=PLAYERS, column="country", label="국가")]
        spec["top"] = Top(n=1, measure=2)
    feats = w.features | {f"across.refused.{why}"}
    return Example(w, QuerySpec(answerable=True, measures=measures, **spec), feats)


def across_example(c: Chooser, kind: str | None = None) -> Example:
    """Figures of several tables of a player's rows, by the conditions, cases and labels a
    figure of one table takes."""
    kind = kind or c.pick(ACROSS_KINDS)
    if kind == "dates":
        return _dates_of_several(c)
    if kind == "via_beside":
        return _ways_beside(c)
    if kind == "by_code":
        return _by_code(c)
    if kind == "by_key":
        return _by_key(c)
    if kind == "belonging":
        return _belonging(c)
    if kind == "refused":
        return _across_refused(c, c.pick(_ACROSS_REFUSED))
    if kind in ("via", "via_inner"):
        w = two_ways_world(c)
        via = [c.pick([BUYER, GIVEN])]
        of = c.pick(["tree", "row_labels", "group_labels", "via"])
        asked = _of_several(c, w, of, via)
        feats = set(w.features) | {f"across.{kind}", f"across.via.{of}"}
        if kind == "via_inner":
            return Example(w, _of_each_first(c, asked, via), feats)
        return Example(w, QuerySpec(answerable=True, **asked), feats)
    w = expression_world(c)
    feats = set(w.features) | {f"across.{kind}"}
    if kind == "inner":
        of = c.pick(["tree", "own", "case", "row_labels", "group_labels"])
        feats.add(f"across.inner.{of}")
        return Example(w, _of_each_first(c, _of_several(c, w, of)), feats)
    return Example(w, QuerySpec(answerable=True, **_of_several(c, w, kind)), feats)


# The time since the row before (D13) of the rows a figure's own conditions keep: by conditions
# and trees, by rows elsewhere, by a window, beside other figures of the table, and by a time
# bucket, its empty ones filled or not.
GAP_OWN_KINDS = ("conditions", "elsewhere", "window", "beside", "calendar")


def gap_own_example(c: Chooser, kind: str | None = None) -> Example:
    """The gaps of some of a table's rows, each row of the others in a group all the same."""
    w = expression_world(c)
    kind = kind or c.pick(GAP_OWN_KINDS)
    feats = set(w.features) | {f"gap_own.{kind}"}
    table = c.pick([PAY, PAY, LOGINS, DAILY]) if kind != "window" else c.pick([PAY, LOGINS])
    by = _time_column(w, table)
    own: dict[str, Any] = {}
    if kind == "elsewhere":
        own["rows_in"] = [_rows_in(c, w, table, feats)]
    elif kind == "window":
        anchor: dict[str, Any] = {"anchor": ColumnRef(table=PLAYERS, column="signup_on")}
        if c.chance(0.5):
            other = LOGINS if table == PAY else PAY
            anchor = {
                "anchor": ColumnRef(table=other, column=_time_column(w, other)),
                "anchor_pick": c.pick(["earliest", "latest"]),
            }
        days = {"start_days": c.pick([0, -7]), "end_days": c.pick([1, 7, 30])}
        own["window"] = Window(column=ColumnRef(table=table, column=by), **anchor, **days)
    if kind not in ("elsewhere", "window") or c.chance(0.3):
        own["filters"] = [_own_of(c, w, table) for _ in range(c.int(1, 2))]
    unit = c.pick(["day", "day", "hour"])
    since = Measure(
        table=table,
        aggregation=c.pick(["avg", "min", "max", "count", "sum", "median"]),
        label="간격",
        gap=Gap(by=by, per="player_id", unit=unit),
        **own,
    )
    spec: dict[str, Any] = {"measures": [since]}
    if kind == "beside":
        for _ in range(c.int(1, 2)):
            m = _measure(c, w, table, feats).model_copy(update={"label": f"곁{c.int(0, 999)}"})
            spec["measures"].insert(c.int(0, len(spec["measures"])), m)
    if kind == "calendar":
        grain = c.pick(["month", "week", "day"])
        on = Dimension(table=table, column=by, label="때", time_grain=grain, fill=c.chance(0.5))
        spec["dimensions"] = [on]
    elif c.chance(0.85):
        spec["dimensions"] = [_dimension(c, w, table, feats, across=False)]
    if c.chance(0.2) and table == PAY:
        spec["dimensions"] = [
            *spec.get("dimensions", []),
            Dimension(table=PAY, column="tier", label="등급"),
        ]
    if c.chance(0.3):
        spec["filters"] = [_own_of(c, w, table)]
    if c.chance(0.5):
        spec["period"] = _period(c, w, table, feats)
        ref = spec["period"].column
        if kind == "calendar" and ref is not None and ref != ColumnRef(table=table, column=by):
            # Every bucket of one date, in a period of another, is not planned yet.
            spec["dimensions"][0] = on.model_copy(update={"fill": False})
    return Example(w, QuerySpec(answerable=True, **spec), feats)


# Definition table measure.when_missing (D46): a figure with no value where a row it counts
# has none; its own conditions within it, a number of each row, figures of two made of it
# (empty with it), a count of rows it is said of too (the count it is), and its refusals, by
# both.
WHEN_MISSING_KINDS = ("plain", "own", "row", "pair", "twin", "rows", "refused")


def when_missing_example(c: Chooser, kind: str | None = None) -> Example:
    """Purchases by one breakdown or two, a figure of them unknown where one of its values is
    missing, beside the same figure of the values there are."""
    w = expression_world(c)
    kind = kind or c.pick(WHEN_MISSING_KINDS)
    feats = set(w.features) | {f"when_missing.{kind}"}
    known = Measure(
        table=PAY,
        aggregation=c.pick(["sum", "avg", "min", "max"]),
        column=c.pick(["amt", "qty"]),
        label="아는 값",
    )
    if kind == "row":
        parts = [Expression(column=ColumnRef(table=PAY, column=x)) for x in ("amt", "qty")]
        number = Expression(op=c.pick(["+", "-", "*", "/"]), left=parts[0], right=parts[1])
        known = known.model_copy(update={"column": None, "expression": number})
    whole = known.model_copy(update={"label": "모두 알 때", "when_missing": "unknown"})
    if kind == "own":
        t, col, k = c.pick(_conditions_for(w, PAY))
        whole = whole.model_copy(update={"filters": [_cond(c, t, col, k)]})
    measures = [whole, known]
    if kind == "pair":
        op = c.pick(["ratio", "difference", "sum", "change_rate"])
        of, other = c.pick([(0, 1), (1, 0)])
        measures.append(Measure(label="둘로", derive=Derived(op=op, of=of, other=other)))
    if kind == "rows":
        measures.append(
            Measure(table=PAY, aggregation="count", label="건수", when_missing="unknown")
        )
    if kind == "refused":
        which = c.pick(["count", "share", "along"])
        feats.add(f"when_missing.refused.{which}")
        if which == "count":
            counted = Measure(
                table=PAY,
                aggregation=c.pick(["count", "count_distinct"]),
                column="amt",
                label="건수",
                when_missing="unknown",
            )
            measures[0] = counted
        else:
            op = "share" if which == "share" else "running_total"
            measures.append(Measure(label="함께", derive=Derived(op=op, of=0)))
    choices = [
        Dimension(table=PAY, column="platform", label="플랫폼"),
        Dimension(table=PAY, column="player_id", label="대상"),
        Dimension(table=PLAYERS, column="country", label="국가"),
    ]
    spec: dict[str, Any] = {"dimensions": c.subset(choices, 0 if kind == "twin" else 1, 2)}
    if kind == "refused" and "when_missing.refused.along" in feats:
        time = _time_column(w, PAY)
        spec["dimensions"] = [Dimension(table=PAY, column=time, label="월", time_grain="month")]
    if c.chance(0.4):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if c.chance(0.4):
        t, col, k = c.pick(_conditions_for(w, PAY))
        spec["filters"] = [_cond(c, t, col, k)]
    return Example(w, QuerySpec(answerable=True, measures=measures, **spec), feats)


# Definition table measure.overall (D35): a figure beside the same figure over every row of
# the question, or over each group of some of its dimensions; compared, made a figure of two
# with the group's own, of conditions of its own; asked with no figure of the group's own;
# and its refusals, by both.
OVERALL_KINDS = ("all", "within", "compare", "derive", "own", "bucket", "refused", "alone")


def overall_example(c: Chooser, kind: str | None = None) -> Example:
    """Purchases by one breakdown or two (a month among them or not), each group's figure
    beside the same figure over every purchase of the question or over each group of the
    breakdowns kept, compared with it or made into a figure of the two."""
    w = world(c)
    kind = kind or c.pick(OVERALL_KINDS)
    feats = set(w.features) | {f"overall.{kind}"}
    figure = c.pick(
        [
            Measure(table=PAY, aggregation="sum", column="amt", label="합"),
            Measure(table=PAY, aggregation="count", label="건수"),
            Measure(table=PAY, aggregation="avg", column="amt", label="평균"),
            Measure(table=PAY, aggregation="count_distinct", column="player_id", label="대상 수"),
            Measure(table=PAY, aggregation="max", column="amt", label="최대"),
        ]
    )
    choices = [
        Dimension(table=PAY, column="platform", label="플랫폼"),
        Dimension(table=PAY, column="player_id", label="대상"),
        Dimension(table=PLAYERS, column="country", label="국가"),
    ]
    dims = c.subset(choices, 1, 2)
    if kind == "bucket":
        time = _time_column(w, PAY)
        dims = [Dimension(table=PAY, column=time, label="월", time_grain="month"), *dims[:1]]
    keeps: list[int] = []
    if kind in ("within", "own") or (len(dims) > 1 and c.chance(0.4)):
        keeps = [c.int(0, len(dims) - 1)] if len(dims) > 1 else []
    if kind == "bucket" and keeps == [0]:
        keeps = []  # over a calendar: a figure of each bucket's rows is not planned
    beside = figure.model_copy(update={"label": "전체", "overall": Overall(within=keeps)})
    if kind == "own":
        t, col, k = c.pick(_conditions_for(w, PAY))
        beside = beside.model_copy(update={"filters": [_cond(c, t, col, k)]})
    measures = [figure, beside]
    spec: dict[str, Any] = {"dimensions": dims}
    if kind == "alone":
        # The groups are those of every row the question reads, of the figure's own
        # conditions or not.
        if c.chance(0.6):
            t, col, k = c.pick(_conditions_for(w, PAY))
            beside = beside.model_copy(update={"filters": [_cond(c, t, col, k)]})
        measures = [beside]
        if c.chance(0.5):
            measures.append(figure.model_copy(update={"label": "모두", "overall": Overall()}))
        if c.chance(0.5):
            spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
        if c.chance(0.4):
            t, col, k = c.pick(_conditions_for(w, PAY))
            spec["filters"] = [_cond(c, t, col, k)]
        return Example(w, QuerySpec(answerable=True, measures=measures, **spec), feats)
    if kind == "compare" or c.chance(0.3):
        spec["compare"] = [MeasureCompare(measure=0, op=c.pick([">", ">=", "<"]), other=1)]
    if kind == "derive" or c.chance(0.3):
        op = c.pick(["ratio", "difference", "change_rate"])
        measures.append(Measure(label="둘로", derive=Derived(op=op, of=0, other=1)))
    if kind == "refused":
        which = c.pick(["ranked", "within_all", "within", "along", "derived", "shift"])
        feats.add(f"overall.refused.{which}")
        if which == "ranked":
            spec["top"] = Top(n=1, measure=1)
        elif which == "within_all":
            measures[1] = beside.model_copy(
                update={"overall": Overall(within=list(range(len(dims))))}
            )
        elif which == "within":
            measures[1] = beside.model_copy(update={"overall": Overall(within=[len(dims)])})
        elif which == "along":
            measures.append(Measure(label="비중", derive=Derived(op="share", of=1)))
        elif which == "derived":
            measures.append(
                Measure(
                    label="둘로",
                    derive=Derived(op="difference", of=0, other=1),
                    overall=Overall(),
                )
            )
        else:
            measures[1] = beside.model_copy(update={"period_shift": "previous"})
            spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if "period" not in spec and c.chance(0.5):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if c.chance(0.3):
        t, col, k = c.pick(_conditions_for(w, PAY))
        spec["filters"] = [_cond(c, t, col, k)]
    if kind != "refused" and c.chance(0.2):
        spec["top"] = Top(n=c.int(1, 3), lowest=c.chance(0.3))
    return Example(w, QuerySpec(answerable=True, measures=measures, **spec), feats)


# Definition table top.rows (D41): the first or last n of a table's rows (the latest quote, the
# largest), each its own group, ties on the ranked figure broken by the key in the ranking's
# direction (else by every column read, rows alike in them one); beside them, the twin that
# picks a group (the average at the latest instant), and a breakdown holding the key.
ROW_PICK_KINDS = ("latest", "earliest", "largest", "offset", "keyed", "keyless", "twin")
QUOTES, VENUES = "o.quotes", "o.venues"


def row_pick_example(c: Chooser, kind: str | None = None) -> Example:
    """Quotes taken at a few instants (many tied), of venues in regions: the latest,
    earliest or largest n quotes as rows; their ties broken by the key, or by every column
    read when the table has none; the average at the latest instant as its twin."""
    kind = kind or c.pick(ROW_PICK_KINDS)
    keyed = kind != "keyless" and c.chance(0.85)
    text_key = c.chance(0.4)
    feats = {f"top.rows.{kind}", "top.rows.keyed" if keyed else "top.rows.keyless"}
    quotes = _table(
        QUOTES,
        [
            _col("quote_no", "string" if text_key else "bigint", "identifier"),
            _col("venue_id", "string", "identifier"),
            _col("side", "string", "code"),
            _col("taken_at", "timestamp", "time"),
            _col("price", "double", "measure"),
            _col("size", "bigint", "measure"),
        ],
        key_columns=["quote_no"] if keyed else [],
        key_verified=keyed,
    )
    venues = _table(
        VENUES,
        [_col("venue_id", "string", "identifier"), _col("region", "string", "code")],
        role="dimension",
        key_columns=["venue_id"],
        key_verified=True,
    )
    instants = [datetime(2026, 7, 1, h, m) for h, m in ((9, 0), (9, 30), (10, 0))]
    rows = [
        (
            f"q{n}" if text_key else n,
            c.pick(["v1", "v2", "v3", None]),
            c.pick(["ask", "bid", None]),
            c.pick([*instants, instants[-1], None]),
            c.pick([1.0, 2.5, 4.0, None]),
            c.pick([1, 2, 10]),
        )
        for n in c.subset(list(range(1, 40)), 0, 12)
    ]
    if not keyed and rows and c.chance(0.5):
        rows.append(rows[0])  # a row alike in every column: one row of a table of no key
        feats.add("top.rows.alike")
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=[quotes, venues],
        joins=[_join(QUOTES, VENUES, [("venue_id", "venue_id")], c.chance(0.5))],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    venue_rows = [("v1", "east"), ("v2", "west"), ("v3", None)]
    w = World(snapshot, {QUOTES: rows, VENUES: venue_rows}, feats)
    figure = c.pick(
        [
            Measure(table=QUOTES, aggregation="avg", column="price", label="가격"),
            Measure(table=QUOTES, aggregation="sum", column="price", label="가격 합"),
            Measure(
                table=QUOTES,
                aggregation="avg",
                expression=Expression(
                    op="*",
                    left=Expression(column=ColumnRef(table=QUOTES, column="price")),
                    right=Expression(column=ColumnRef(table=QUOTES, column="size")),
                ),
                label="금액",
            ),
            Measure(table=QUOTES, aggregation="count", label="건수"),
        ]
    )
    lowest = kind == "earliest" or (kind in ("largest", "keyed", "keyless") and c.chance(0.3))
    when = Measure(
        table=QUOTES,
        aggregation="min" if kind == "earliest" else "max",
        column="taken_at",
        label="시각",
    )
    shown = [
        Dimension(table=QUOTES, column="side", label="구분"),
        Dimension(table=QUOTES, column="taken_at", label="시각"),
        Dimension(table=VENUES, column="region", label="지역"),
    ]
    dims = c.subset(shown, 0, 3)
    if kind == "twin":
        dims = [shown[1]]  # the average at the latest instant: a group, every row tied in it
    if kind == "keyed":
        dims = [*dims, Dimension(table=QUOTES, column="quote_no", label="번호")]
    ranked = 0 if kind == "largest" or (kind in ("keyed", "keyless") and c.chance(0.5)) else 1
    top = Top(n=c.int(1, 3), lowest=lowest, measure=ranked, rows=kind not in ("twin", "keyed"))
    spec: dict[str, Any] = {"measures": [figure, when], "dimensions": dims, "top": top}
    if kind == "offset":
        spec["offset"] = c.int(1, 2)
    if c.chance(0.3):
        spec["filters"] = [Condition(table=QUOTES, column="side", op="!=", value="bid")]
    if c.chance(0.2):
        spec["sort"] = Sort(measure=0, lowest=c.chance(0.5))
    elif dims and c.chance(0.3):
        first = OrderKey(measure=ranked, lowest=lowest) if c.chance(0.7) else None
        spec["sort"] = _asked(c, 2, len(dims), feats, first)
    if c.chance(0.25):
        # Groups kept after aggregating (plan/derived.py): the rows cut among them alike.
        spec["compare"] = [MeasureCompare(measure=0, op=">", value=c.pick([0.0, 2.0]))]
        feats.add("top.rows.compare")
    return Example(w, QuerySpec(answerable=True, **spec), feats)


# Definition table derive.rank (D43): each group's place among the groups by one figure
# (rank, dense rank, percent rank, cumulative share, ntile bucket), the lowest first or the
# highest, among them all or those alike in one breakdown; kept, cut, sorted or labelled by
# it; of a figure made of two or of a latest day; over a calendar; inside an inner query
# kept outside by a breakdown, or outside one whose groups passed a line; and its refusals.
RANK_KINDS = (
    "all",
    "within",
    "compare",
    "cut",
    "labels",
    "derived",
    "dated",
    "calendar",
    "inner",
    "outer",
    "refused",
)
PLACE_OPS = ("rank", "dense_rank", "percent_rank", "cume_dist", "ntile")
RANK_REFUSED = (
    "of_place",
    "kind",
    "order",
    "unbucketed",
    "bucketed",
    "within",
    "within_whole",
    "overall",
)


def _place(c: Chooser, of: int, within: int | None = None, op: str | None = None) -> Measure:
    op = op or c.pick(PLACE_OPS)
    return Measure(
        label="자리",
        derive=Derived(
            op=op,
            of=of,
            lowest=c.chance(0.5),
            buckets=c.int(2, 5) if op == "ntile" else None,
            within=within,
        ),
    )


def _place_line(c: Chooser, at: int, op: str) -> MeasureCompare:
    """A line a place is kept by: a bucket, a rank or a share of the groups."""
    if op in ("percent_rank", "cume_dist"):
        return MeasureCompare(measure=at, op=c.pick([">=", "<=", ">"]), value=c.pick([0.25, 0.5]))
    return MeasureCompare(measure=at, op=c.pick(["=", "<=", ">"]), value=c.pick([1, 2, 3]))


def rank_example(c: Chooser, kind: str | None = None) -> Example:
    """Purchases by one breakdown or two (many figures tied, some of none), each group placed
    among the groups by one of its figures; or players by country by their latest signup."""
    w = world(c)
    kind = kind or c.pick(RANK_KINDS)
    feats = set(w.features) | {f"rank.{kind}"}
    figure = c.pick(
        [
            Measure(table=PAY, aggregation="sum", column="amt", label="합"),
            Measure(table=PAY, aggregation="count", label="건수"),
            Measure(table=PAY, aggregation="avg", column="amt", label="평균"),
            Measure(table=PAY, aggregation="count_distinct", column="player_id", label="대상 수"),
            Measure(table=PAY, aggregation="max", column="amt", label="최대"),
        ]
    )
    subject = Dimension(table=PAY, column="player_id", label="대상")
    platform = Dimension(table=PAY, column="platform", label="플랫폼")
    choices = [platform, subject, Dimension(table=PLAYERS, column="country", label="국가")]
    dims = c.subset(choices, 2 if kind in ("within", "inner") else 1, 2)
    op = c.pick(PLACE_OPS)
    within = (
        c.int(0, len(dims) - 1) if kind == "within" or (len(dims) > 1 and c.chance(0.3)) else None
    )
    measures = [figure, _place(c, 0, within, op)]
    spec: dict[str, Any] = {}
    if kind == "compare":
        spec["compare"] = [_place_line(c, 1, op)]
    elif kind == "cut":
        spec["top"] = Top(n=c.int(1, 3), lowest=c.chance(0.3), measure=c.int(0, 1))
        if c.chance(0.5):
            spec["sort"] = Sort(measure=1, lowest=c.chance(0.5))
        elif c.chance(0.5):
            spec["sort"] = _asked(c, 2, len(dims), feats)
    elif kind == "labels":
        line = _place_line(c, 1, op)
        measures.append(
            Measure(
                label="구분",
                labels=Labels(
                    branches=[LabelBranch(when=ConditionTree(figure=line), label="안")],
                    otherwise=c.pick([None, "밖"]),
                ),
            )
        )
    elif kind == "derived":
        paid = Measure(table=PAY, aggregation="count", label="건수")
        if figure.aggregation == "count":
            paid = Measure(table=PAY, aggregation="sum", column="amt", label="합")
        two = Derived(op=c.pick(["ratio", "difference", "change_rate"]), of=0, other=1)
        measures = [figure, paid, Measure(label="둘로", derive=two), _place(c, 2, within, op)]
    elif kind == "dated":
        time = _time_column(w, PAY)
        if w.pay_time in ("date", "timestamp"):
            figure = Measure(table=PAY, aggregation=c.pick(["max", "min"]), column=time, label="날")
        else:
            figure = Measure(table=PLAYERS, aggregation="max", column="signup_on", label="가입일")
            dims = [Dimension(table=PLAYERS, column="country", label="국가")]
            within = None
        measures = [figure, _place(c, 0, within, op)]
    elif kind == "calendar":
        time = _time_column(w, PAY)
        grain = c.pick(["day", "week", "month"])
        dims = [Dimension(table=PAY, column=time, label="때", time_grain=grain), *dims[:1]]
        within = c.pick([None, *range(len(dims))]) if len(dims) > 1 else None
        measures = [figure, _place(c, 0, within, op)]
        spec["period"] = c.pick([Period(start=a, end=b) for a, b in PERIODS[:4]])
    elif kind == "inner":
        # Placed among every subject inside, kept outside by a breakdown and by the place.
        dims = [
            subject,
            c.pick([platform, Dimension(table=PLAYERS, column="country", label="국가")]),
        ]
        inner = InnerQuery(measures=[figure, _place(c, 0, None, op)], dimensions=dims)
        value = "aos" if dims[1].column == "platform" else "KR"
        kept = [Condition(table="over", column="d1", op="=", value=value)]
        if c.chance(0.5):
            kept.append(Condition(table="over", column="m1", op="<=", value=c.pick(["1", "2"])))
        outer = [
            Measure(table="over", aggregation="max", column="m0", label="값"),
            Measure(table="over", aggregation="max", column="m1", label="자리"),
        ]
        over_dims = [Dimension(table="over", column="d0", label="대상")]
        return Example(
            w,
            QuerySpec(
                answerable=True, over=inner, measures=outer, dimensions=over_dims, filters=kept
            ),
            feats,
        )
    elif kind == "outer":
        # The subjects whose figures pass a line inside, placed among themselves outside.
        dims = [subject, *([platform] if c.chance(0.4) else [])]
        line = MeasureCompare(measure=0, op=c.pick([">", ">="]), value=c.pick([1, 2, 5]))
        inner = InnerQuery(measures=[figure], dimensions=dims, compare=[line])
        over_dims = [
            Dimension(table="over", column=f"d{i}", label=f"기준{i}") for i in range(len(dims))
        ]
        placed_within = 1 if len(dims) > 1 and c.chance(0.5) else None
        outer = [
            Measure(table="over", aggregation="max", column="m0", label="값"),
            _place(c, 0, placed_within, op),
        ]
        return Example(
            w, QuerySpec(answerable=True, over=inner, measures=outer, dimensions=over_dims), feats
        )
    elif kind == "refused":
        which = c.pick(RANK_REFUSED)
        feats.add(f"rank.refused.{which}")
        place = measures[1].derive
        assert place is not None
        if which == "of_place":
            measures.append(Measure(label="다시", derive=place.model_copy(update={"of": 1})))
        elif which == "kind":
            text = Measure(
                table=PAY, aggregation=c.pick(["max", "min"]), column="platform", label="글"
            )
            measures = [text, measures[1]]
        elif which == "order":
            measures[1] = Measure(label="자리", derive=place.model_copy(update={"lowest": None}))
        elif which == "unbucketed":
            changed = {"op": "ntile", "buckets": None}
            measures[1] = Measure(label="자리", derive=place.model_copy(update=changed))
        elif which == "bucketed":
            changed = {"op": c.pick(PLACE_OPS[:4]), "buckets": 4}
            measures[1] = Measure(label="자리", derive=place.model_copy(update=changed))
        elif which == "within":
            changed = {"within": len(dims)}
            measures[1] = Measure(label="자리", derive=place.model_copy(update=changed))
        elif which == "within_whole":
            dims = dims[:1]
            measures[1] = Measure(label="자리", derive=place.model_copy(update={"within": 0}))
        else:
            overall = figure.model_copy(update={"label": "전체", "overall": Overall()})
            measures = [figure, overall, _place(c, 1, None, op)]
            if len(dims) > 1:
                dims = dims[:1]
            measures[2] = Measure(
                label="자리", derive=measures[2].derive.model_copy(update={"within": None})
            )
    if kind != "refused" and "period" not in spec and c.chance(0.4):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if kind != "refused" and measures[0].table == PAY and c.chance(0.25):
        t, col, k = c.pick(_conditions_for(w, PAY))
        spec["filters"] = [_cond(c, t, col, k)]
    return Example(w, QuerySpec(answerable=True, measures=measures, dimensions=dims, **spec), feats)


# Definition table derive.formula (D47): a figure computed from one to three of its group's by
# a formula with numbers beside them; of one table's figures or of two's, met on the subject;
# cut, kept, labelled or placed by it, shown first by it when no order is asked; over a
# calendar, moved in time, of a figure over every row; inside an inner query or outside one;
# and its refusals.
FORMULA_KINDS = (
    "one",
    "several",
    "tables",
    "cut",
    "compare",
    "labels",
    "placed",
    "calendar",
    "moved",
    "overall",
    "inner",
    "outer",
    "refused",
)
FORMULA_REFUSED = ("itself", "kind", "place", "label")


def _figures_formula(c: Chooser, places: list[int], depth: int = 2) -> FigureFormula:
    """A formula that reads each figure at `places` once, numbers beside them: a quotient of
    what may come to 0 among them."""
    if len(places) > 1:
        cut = c.int(1, len(places) - 1)
        sides = [_figures_formula(c, part, depth - 1) for part in (places[:cut], places[cut:])]
    elif depth > 0 and c.chance(0.7):
        number = FigureFormula(number=c.pick([100, 2, 0.5, 1, 0, -3]))
        sides = [_figures_formula(c, places, depth - 1), number]
        if c.chance(0.3):
            sides.reverse()
    else:
        return FigureFormula(measure=places[0])
    return FigureFormula(op=c.pick(["+", "-", "*", "/"]), left=sides[0], right=sides[1])


def _computed(c: Chooser, places: list[int], label: str = "식") -> Measure:
    made = _figures_formula(c, places)
    decimals = c.pick([None, None, None, 0, 2])
    return Measure(
        label=label,
        derive=Derived(op="formula", of=made.reads()[0], formula=made),
        decimals=decimals,
    )


def formula_example(c: Chooser, kind: str | None = None) -> Example:
    """Purchases by one breakdown or two, some of their figures computed into another one by
    a formula of them."""
    w = world(c)
    kind = kind or c.pick(FORMULA_KINDS)
    feats = set(w.features) | {f"formula.{kind}"}
    figures = [
        Measure(table=PAY, aggregation="sum", column="amt", label="합"),
        Measure(table=PAY, aggregation="count", label="건수"),
        Measure(table=PAY, aggregation="avg", column="amt", label="평균"),
        Measure(table=PAY, aggregation="count_distinct", column="player_id", label="대상 수"),
        Measure(table=PAY, aggregation="max", column="amt", label="최대"),
    ]
    subject = Dimension(table=PAY, column="player_id", label="대상")
    platform = Dimension(table=PAY, column="platform", label="플랫폼")
    country = Dimension(table=PLAYERS, column="country", label="국가")
    dims = c.subset([platform, subject, country], 1, 2)
    n = 1 if kind == "one" else c.int(2, 3)
    base = c.subset(figures, n, n)
    at = len(base)
    measures = [*base, _computed(c, list(range(at)))]
    spec: dict[str, Any] = {}
    if kind == "one" and c.chance(0.5):
        # A figure of a denominator of its own (a registered rate), times a number.
        dims = c.subset([platform, subject, country], 0, 2)
    elif kind == "tables":
        logins = Measure(table=LOGINS, aggregation="count", label="접속")
        base = [*base[:1], logins, *base[1:]]
        at = len(base)
        measures = [*base, _computed(c, list(range(at)))]
        dims = [Dimension(table=PLAYERS, column="player_id", label="대상")]
        if c.chance(0.5):
            dims.append(country)
    elif kind == "cut":
        spec["top"] = Top(n=c.int(1, 3), lowest=c.chance(0.3), measure=c.pick([0, at]))
        if c.chance(0.5):
            spec["sort"] = Sort(measure=at, lowest=c.chance(0.5))
    elif kind in ("compare", "labels"):
        line = MeasureCompare(measure=at, op=c.pick([">", "<=", "!="]), value=c.pick([0, 2, 100]))
        if kind == "compare":
            spec["compare"] = [line]
        else:
            branch = LabelBranch(when=ConditionTree(figure=line), label="위")
            labels = Labels(branches=[branch], otherwise=c.pick([None, "아래"]))
            measures.append(Measure(label="구분", labels=labels))
    elif kind == "placed":
        within = c.int(0, len(dims) - 1) if len(dims) > 1 and c.chance(0.4) else None
        measures.append(_place(c, at, within))
    elif kind == "calendar":
        time = _time_column(w, PAY)
        grain = c.pick(["day", "week", "month"])
        when = Dimension(table=PAY, column=time, label="때", time_grain=grain, fill=c.chance(0.3))
        dims = [when, *dims[:1]] if not when.fill else [when]
        spec["period"] = c.pick([Period(start=a, end=b) for a, b in PERIODS[:4]])
        if c.chance(0.3):
            along = Derived(op=c.pick(["running_total", "previous"]), of=0)
            if base[0].aggregation in ("sum", "count") or along.op == "previous":
                measures.append(Measure(label="시간 순", derive=along))
    elif kind == "moved":
        before = base[0].model_copy(update={"label": "직전", "period_shift": "previous"})
        measures = [base[0], before, _computed(c, [0, 1])]
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    elif kind == "overall":
        whole = base[0].model_copy(update={"label": "전체", "overall": Overall()})
        measures = [base[0], whole, _computed(c, [0, 1])]
    elif kind == "inner":
        dims = [subject, *([platform] if c.chance(0.4) else [])]
        inner = InnerQuery(
            measures=[m.model_copy(update={"decimals": None}) for m in measures], dimensions=dims
        )
        agg = c.pick(["avg", "count", "sum", "max", "min"])
        outer = [
            Measure(
                table="over",
                aggregation=agg,
                column=None if agg == "count" else f"m{at}",
                label="다시",
            )
        ]
        over_dims = (
            [Dimension(table="over", column="d1", label="기준")]
            if len(dims) > 1 and c.chance(0.6)
            else []
        )
        kept = (
            [Condition(table="over", column=f"m{at}", op=">", value=c.pick(["0", "2"]))]
            if c.chance(0.4)
            else []
        )
        return Example(
            w,
            QuerySpec(
                answerable=True, over=inner, measures=outer, dimensions=over_dims, filters=kept
            ),
            feats,
        )
    elif kind == "outer":
        inner = InnerQuery(measures=base, dimensions=[subject, platform])
        outer = [
            Measure(table="over", aggregation=agg, column=column, label=f"다시{i}")
            for i, (agg, column) in enumerate(
                c.subset([("avg", "m0"), ("count", None), ("max", "m1"), ("sum", "m0")], 2, 3)
            )
        ]
        outer.append(_computed(c, list(range(len(outer)))))
        over_dims = [Dimension(table="over", column="d1", label="기준")] if c.chance(0.6) else []
        return Example(
            w, QuerySpec(answerable=True, over=inner, measures=outer, dimensions=over_dims), feats
        )
    elif kind == "refused":
        which = c.pick(FORMULA_REFUSED)
        feats.add(f"formula.refused.{which}")
        if which == "itself":
            measures[at] = _computed(c, [0, at])
        elif which == "place":
            measures.append(_computed(c, [0, at + 5], "없는 것"))
        elif which == "kind":
            text = Measure(
                table=PAY, aggregation=c.pick(["max", "min"]), column="platform", label="글"
            )
            measures = [base[0], text, _computed(c, [0, 1])]
        else:
            line = MeasureCompare(measure=0, op=">", value=2)
            branch = LabelBranch(when=ConditionTree(figure=line), label="위")
            measures = [
                base[0],
                Measure(label="구분", labels=Labels(branches=[branch])),
                _computed(c, [0, 1]),
            ]
    if kind != "refused" and "period" not in spec and c.chance(0.4):
        spec["period"] = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    if kind != "refused" and c.chance(0.25):
        t, col, k = c.pick(_conditions_for(w, PAY))
        spec["filters"] = [_cond(c, t, col, k)]
    return Example(w, QuerySpec(answerable=True, measures=measures, dimensions=dims, **spec), feats)


# Definition table derive.chain (D58): figures made of figures made of others, each of the one
# before it and any other, written in any order: of one row, of a share of an amount made, of
# two places; cut, kept, labelled and shown by the last; along a calendar (the bucket before,
# the change, the average or the total so far of one computed on the row, and what is made of
# that); of two tables' figures, of one moved in time, of one over every row; inside an inner
# query and outside one; and its refusals, with the one the compiler does not plan yet (a
# figure read along time of another read so, of a share or of a place).
CHAIN_KINDS = (
    "row",
    "share",
    "placed",
    "cut",
    "compare",
    "labels",
    "calendar",
    "tables",
    "moved",
    "overall",
    "inner",
    "outer",
    "held",
    "refused",
    "along_made",
)
CHAIN_REFUSED = (
    "itself",
    "each_other",
    "round",
    "place",
    "label",
    "share_of_ratio",
    "sum_of_ratio",
    "sum_of_share",
    "running_of_ratio",
    "share_of_before",
    "share_of_overall",
    "before_of_overall",
    "place_of_place",
)


def _amounts(measures: Sequence[Measure]) -> set[int]:
    """The places of the amounts among them (D58): a sum or a count of rows, what is before one
    or comes to so far, the sum or the difference of two."""
    of_amounts = ("sum", "difference", "previous", "running_total")
    found: set[int] = set()
    for _ in measures:  # as long as the longest chain of them
        found |= {
            i
            for i, m in enumerate(measures)
            if (
                m.aggregation in ("sum", "count") and m.overall is None
                if m.derive is None
                else m.derive.op in of_amounts and found.issuperset(m.derive.reads())
            )
        }
    return found


def _made_on(c: Chooser, measures: Sequence[Measure], steps: int) -> list[Measure]:
    """`measures` and `steps` figures more, each of the last one and any other (the first of
    any two): a sum of amounts alone."""
    made = list(measures)
    for step in range(steps):
        last = len(made) - 1 if step or made[-1].derive is not None else c.int(0, len(made) - 1)
        two = [last, c.int(0, len(made) - 1)]
        if c.chance(0.5):
            two.reverse()
        ops = ["ratio", "ratio", "difference", "change_rate", "formula"]
        if set(two) <= _amounts(made):
            ops += ["sum", "sum", "difference"]
        label = f"단계{len(made)}"
        if (op := c.pick(ops)) == "formula":
            made.append(_computed(c, list(dict.fromkeys(two)), label))
            continue
        derive = Derived(op=op, of=two[0], other=two[1])
        decimals = c.pick([None, None, None, 0, 2])
        made.append(Measure(label=label, derive=derive, decimals=decimals))
    return made


def _in_any_order(
    c: Chooser, measures: Sequence[Measure]
) -> tuple[list[Measure], Callable[[int], int]]:
    """The measures written in another order, each made of the same ones, and where each is (a
    place of none of them is as it was)."""
    order = c.subset(range(len(measures)), len(measures), len(measures))
    if c.chance(0.4):
        order.sort()

    def to(place: int) -> int:
        return order.index(place) if place in order else place

    moved = [
        m if m.derive is None else m.model_copy(update={"derive": m.derive.moved(to)})
        for m in (measures[old] for old in order)
    ]
    return moved, to


def _held_in_part(c: Chooser) -> Example:
    """What is made of an amount, unknown on some rows, and of a count, or of two counts, of one
    table or of two, read along the days each was measured to hold, and what is made of that."""
    pay, paid = _event_table(c, PAY, 12)
    tables, rows = [pay], {PAY: paid}
    amount = Measure(table=PAY, aggregation="sum", column="amt", label="합")
    count = Measure(table=PAY, aggregation="count", label="건수")
    apart = Condition(table=PAY, column="platform", op="=", value="aos")
    other = count.model_copy(update={"label": "한쪽 건수", "filters": [apart]})
    if two := c.chance(0.5):
        logins, seen = _event_table(c, LOGINS, 8)
        tables, rows = [*tables, logins], {**rows, LOGINS: seen}
        other = Measure(table=LOGINS, aggregation="count", label="접속")
    if c.chance(0.4):
        rows[PAY] = [
            (day, who, None if c.chance(0.5) else amt, *more) for day, who, amt, *more in paid
        ]
    base = c.pick([[amount, count], [amount, other], [count, other]])
    base.append(
        Measure(label="순액", derive=Derived(op=c.pick(["sum", "difference"]), of=0, other=1))
    )
    read = c.subset(["running_total", "moving_average", "previous", "change_rate"], 1, 2)
    for op in read:
        along = Derived(op=op, of=2, periods=c.int(1, 3) if op == "moving_average" else None)
        base.append(Measure(label=op, derive=along))
    when = Dimension(
        table=PAY,
        column="paid_on",
        label="때",
        time_grain=c.pick(["day", "week", "month"]),
        fill=c.chance(0.3),
    )
    dims = [when]
    if not two and not when.fill and c.chance(0.7):
        dims.append(Dimension(table=PAY, column="platform", label="플랫폼"))
    asked: dict[str, Any] = {}
    if len(dims) > 1 or c.chance(0.6):
        asked["period"] = c.pick([Period(start=a, end=b) for a, b in PERIODS[:5]])
    measures, _ = _in_any_order(c, _made_on(c, base, c.int(0, 1)))
    spec = QuerySpec(answerable=True, measures=measures, dimensions=dims, **asked)
    return Example(_world_of(tables, rows, {"chain.held"}), spec, {"chain.held"})


def chain_example(c: Chooser, kind: str | None = None) -> Example:
    """Purchases by one breakdown or two, some of their figures made into others, one on
    another, in as many as four steps."""
    kind = kind or c.pick(CHAIN_KINDS)
    if kind == "held":
        return _held_in_part(c)
    w = world(c)
    feats = set(w.features) | {f"chain.{kind}"}
    amount = Measure(table=PAY, aggregation="sum", column="amt", label="합")
    count = Measure(table=PAY, aggregation="count", label="건수")
    apart = Condition(table=PAY, column="platform", op="=", value="aos")
    figures = [
        amount,
        count,
        count.model_copy(update={"label": "한쪽 건수", "filters": [apart]}),
        Measure(table=PAY, aggregation="avg", column="amt", label="평균"),
        Measure(table=PAY, aggregation="count_distinct", column="player_id", label="대상 수"),
        Measure(table=PAY, aggregation="max", column="amt", label="최대"),
    ]
    subject = Dimension(table=PAY, column="player_id", label="대상")
    platform = Dimension(table=PAY, column="platform", label="플랫폼")
    country = Dimension(table=PLAYERS, column="country", label="국가")
    dims = c.subset([platform, subject, country], 0 if kind == "row" else 1, 2)
    base = c.subset(figures, 2, 3)
    spec: dict[str, Any] = {}
    period = Period(start=date(2026, 7, 1), end=date(2026, 7, 31))
    when = Dimension(
        table=PAY,
        column=_time_column(w, PAY),
        label="때",
        time_grain=c.pick(["day", "week", "month"]),
        fill=c.chance(0.3),
    )
    line = {"op": c.pick([">", "<=", "!="]), "value": c.pick([0, 1, 2, 100])}

    def within() -> int | None:
        return c.int(0, len(dims) - 1) if len(dims) > 1 and c.chance(0.4) else None

    if kind == "tables":
        logins = Measure(table=LOGINS, aggregation="count", label="접속")
        base = [*base[:1], logins, *base[1:]]
        dims = [Dimension(table=PLAYERS, column="player_id", label="대상")]
        if c.chance(0.5):
            dims = [country]
    elif kind == "moved":
        base = base[:2]
        base += [
            m.model_copy(update={"label": f"직전 {m.label}", "period_shift": "previous"})
            for m in base
        ]
        base = [
            *base,
            Measure(label="이번", derive=Derived(op="ratio", of=0, other=1)),
            Measure(label="직전", derive=Derived(op="ratio", of=2, other=3)),
        ]
        spec["period"] = period
    elif kind == "overall":
        whole = base[0].model_copy(update={"label": "전체", "overall": Overall()})
        base = [*base[:2], whole, Measure(label="몫", derive=Derived(op="ratio", of=0, other=2))]
    if kind in ("share", "calendar"):
        # An amount made of two, by their sum or their difference.
        base = [amount, *c.subset(figures[1:3], 1, 2)]
        op = c.pick(["sum", "difference"])
        base.append(Measure(label="순액", derive=Derived(op=op, of=0, other=len(base) - 1)))
    net = len(base) - 1
    if kind == "share":
        share = Derived(op="share", of=net, within=within())
        base.append(Measure(label="비중", derive=share))
        measures = _made_on(c, base, c.int(0, 2))
    elif kind == "calendar":
        dims = [when] if when.fill else [when, *dims[:1]]
        if len(dims) > 1 or c.chance(0.6):
            spec["period"] = c.pick([Period(start=a, end=b) for a, b in PERIODS[:5]])
        base = _made_on(c, base, c.int(0, 2))
        for n in range(c.int(1, 2)):
            of = net if n else c.int(net, len(base) - 1)
            ops = ["previous", "change_rate", "moving_average"]
            if of == net:
                ops += ["running_total", "running_total"]
            op = c.pick(ops)
            along = Derived(op=op, of=of, periods=c.int(1, 3) if op == "moving_average" else None)
            base.append(Measure(label=f"시간 순{n}", derive=along))
        measures = _made_on(c, base, c.int(0, 2))
    elif kind == "placed":
        measures = _made_on(c, base, c.int(1, 2))
        at = len(measures) - 1
        placed = [_place(c, of, within()) for of in (at, c.int(0, at))]
        named = [m.model_copy(update={"label": f"자리{n}"}) for n, m in enumerate(placed)]
        measures = _made_on(c, [*measures, *named], c.int(1, 2))
    else:
        measures = _made_on(c, base, c.int(1 if kind in ("moved", "overall") else 2, 4))
    if kind == "inner":
        if c.chance(0.4):
            # A rate of two whole numbers beside one of them: no whole number itself.
            measures = [
                *figures[1:3],
                Measure(label="비율", derive=Derived(op="ratio", of=1, other=0)),
            ]
            two = c.pick([(2, 0), (0, 2), (2, 1)])
            apart_by = Derived(op="difference", of=two[0], other=two[1])
            measures = _made_on(c, [*measures, Measure(label="차", derive=apart_by)], 0)
        dims = [subject, *([platform] if c.chance(0.4) else [])]
        plain = [m.model_copy(update={"decimals": None}) for m in measures]
        inside, to = _in_any_order(c, plain)
        agg = c.pick(["avg", "count", "sum", "max", "min"])
        last = f"m{to(len(measures) - 1)}"
        outer = [
            Measure(
                table="over",
                aggregation=agg,
                column=None if agg == "count" else last,
                label="다시",
            )
        ]
        grouped = len(dims) > 1 and c.chance(0.6)
        kept = Condition(table="over", column=last, op=">", value=c.pick(["0", "2"]))
        return Example(
            w,
            QuerySpec(
                answerable=True,
                over=InnerQuery(measures=inside, dimensions=dims),
                measures=outer,
                dimensions=[Dimension(table="over", column="d1", label="기준")] if grouped else [],
                filters=[kept] if c.chance(0.4) else [],
            ),
            feats,
        )
    if kind == "outer":
        inner = InnerQuery(
            measures=[m.model_copy(update={"decimals": None}) for m in base],
            dimensions=[subject, platform],
        )
        again = [("avg", "m0"), ("count", None), ("max", "m1"), ("sum", "m0")]
        outer = [
            Measure(table="over", aggregation=agg, column=column, label=f"다시{i}")
            for i, (agg, column) in enumerate(c.subset(again, 2, 3))
        ]
        measures, _ = _in_any_order(c, _made_on(c, outer, c.int(2, 3)))
        by = [Dimension(table="over", column="d1", label="기준")] if c.chance(0.6) else []
        return Example(
            w, QuerySpec(answerable=True, over=inner, measures=measures, dimensions=by), feats
        )
    if kind == "along_made":
        dims = [when, *dims[:1]] if not when.fill else [when]
        spec["period"] = period
        first = c.pick(
            [
                Derived(op="previous", of=0),
                Derived(op="change_rate", of=0),
                Derived(op="share", of=0, within=0 if len(dims) > 1 else None),
                _place(c, 0).derive,
            ]
        )
        op = c.pick(["previous", "change_rate", "moving_average"])
        measures = [amount, count, Measure(label="먼저", derive=first)]
        of = 2
        if c.chance(0.5):
            measures.append(Measure(label="사이", derive=Derived(op="ratio", of=2, other=1)))
            of = 3
        along = Derived(op=op, of=of, periods=2 if op == "moving_average" else None)
        measures.append(Measure(label="다시", derive=along))
    elif kind == "refused":
        which = c.pick(CHAIN_REFUSED)
        feats.add(f"chain.refused.{which}")
        measures = [amount, count, Measure(label="비율", derive=Derived(op="ratio", of=0, other=1))]

        def more(op: str, of: int, other: int | None = None) -> None:
            derive = Derived(op=op, of=of, other=other)
            measures.append(Measure(label=f"더{len(measures)}", derive=derive))

        two = c.pick(["ratio", "difference", "sum"])
        if which == "itself":
            more(two, 3, 0)
        elif which == "each_other":
            more(two, 4, 0)
            more(two, 0, 3)
        elif which == "round":
            more(two, 5, 0)
            more(two, 1, 3)
            more(two, 4, 0)
        elif which == "place":
            more(two, 2, c.pick([4, 9, -1]))
        elif which == "label":
            held = ConditionTree(figure=MeasureCompare(measure=2, **line))
            labels = Labels(branches=[LabelBranch(when=held, label="위")])
            measures.append(Measure(label="구분", labels=labels))
            more(two, 2, 3)
        elif which == "share_of_ratio":
            more("share", 2)
        elif which == "sum_of_ratio":
            more("sum", *c.pick([(0, 2), (2, 1)]))
        elif which == "sum_of_share":
            more("share", 0)
            more("sum", *c.pick([(0, 3), (3, 1)]))
        elif which.endswith("_of_overall"):
            whole = amount.model_copy(update={"label": "전체", "overall": Overall()})
            apart_of = Derived(op=c.pick(["difference", "ratio"]), of=0, other=2)
            if which == "share_of_overall":
                apart_of = apart_of.model_copy(update={"op": "difference"})
            else:
                dims, spec["period"] = [when], period
            measures = [amount, count, whole, Measure(label="비율", derive=apart_of)]
            more("share" if which == "share_of_overall" else "previous", 3)
        elif which == "place_of_place":
            measures.append(_place(c, 2))
            measures.append(_place(c, 3).model_copy(update={"label": "다시"}))
        else:
            dims = [when]
            spec["period"] = period
            if which == "running_of_ratio":
                more("running_total", 2)
            else:
                more("previous", 0)
                more("share", 3)
    measures, to = _in_any_order(c, measures)
    last = to(len(measures) - 1)
    if kind == "cut":
        spec["top"] = Top(n=c.int(1, 3), lowest=c.chance(0.3), measure=c.pick([last, to(0)]))
        if c.chance(0.5):
            spec["sort"] = Sort(measure=last, lowest=c.chance(0.5))
    elif kind == "compare":
        spec["compare"] = [MeasureCompare(measure=last, **line)]
    elif kind == "labels":
        kept = ConditionTree(figure=MeasureCompare(measure=last, **line))
        branches = [LabelBranch(when=kept, label="위")]
        labels = Labels(branches=branches, otherwise=c.pick([None, "아래"]))
        measures.append(Measure(label="구분", labels=labels))
    if kind not in ("refused", "along_made"):
        if "period" not in spec and c.chance(0.4):
            spec["period"] = period
        if c.chance(0.25):
            t, col, k = c.pick(_conditions_for(w, PAY))
            spec["filters"] = [_cond(c, t, col, k)]
    return Example(w, QuerySpec(answerable=True, measures=measures, dimensions=dims, **spec), feats)


# ======================================================================================
# D59: rows of buckets outside the days the data was measured to hold, with no period
# ======================================================================================

# By the date measured and by another; with another breakdown; with days the question leaves
# out; figures made of others read back; two tables, each measured to its own days; a daily
# snapshot taken since.
BEYOND_KINDS = ("own", "other", "groups", "left_out", "computed", "tables", "snapshot")


def _some_days(c: Chooser, most: int) -> list[date]:
    """Days in runs of near ones with weeks or months of none between, none after the day the
    question is asked of (interpreter.TODAY)."""
    out: list[date] = []
    day = c.pick([date(2026, 4, 27), date(2026, 5, 30), date(2026, 6, 29)])
    for _ in range(c.int(1, most)):
        day += timedelta(days=c.pick([0, 1, 1, 2, 3, 7, 8, 14, 30, 31]))
        out.append(min(day, date(2026, 9, 27)))
    return out


def _measured(c: Chooser, days: list[date]) -> tuple[date, date]:
    """The first and the last day a measurement found, before or after some of the rows'."""
    held = sorted({*days, date(2026, 6, 10), date(2026, 7, 1), date(2026, 7, 31)})
    first = c.int(0, len(held) - 1)
    return held[first], held[c.int(first, len(held) - 1)]


def _event_table(c: Chooser, id_: str, most: int) -> tuple[TableKnowledge, list[tuple]]:
    """A table of what happened on some days, measured to hold some of them; purchases have a
    second date."""
    days = _some_days(c, most)
    first, last = _measured(c, days)
    known: dict[str, Any] = {"earliest_date": first.isoformat(), "newest_date": last.isoformat()}
    if partitioned := c.chance(0.4):
        known = {
            "temporal_partition_keys": ["paid_on"],
            "earliest_partition": {"paid_on": first.isoformat()},
            "latest_partition": {"paid_on": last.isoformat()},
        }
    columns = [
        _col("paid_on", "date", "time", partition_key=partitioned),
        _col("platform", "string", "code"),
        _col("amt", "double", "measure"),
    ]
    rows = [
        (d, c.pick(["aos", "ios", None]), c.pick([1.0, 2.0, 5.0, 10.0, -5.0, None])) for d in days
    ]
    if id_ == PAY:
        columns.append(_col("shipped_on", "date", "time"))
        rows = [(*r, c.pick([None, r[0], r[0] + timedelta(days=c.pick([1, 7, 40]))])) for r in rows]
    return _table(id_, columns, **known), rows


def _world_of(tables: list[TableKnowledge], rows: dict[str, list[tuple]], feats: set[str]) -> World:
    """A world of these tables alone, of no join and nothing registered."""
    snapshot = KnowledgeSnapshot(
        project_id="p",
        version=1,
        created_at=datetime(2026, 9, 27, tzinfo=UTC),
        analysis_runs=[],
        tables=tables,
        joins=[],
        code_domains=[],
        concepts=[],
        metrics=[],
    )
    return World(snapshot, rows, set(feats))


def beyond_example(c: Chooser, kind: str | None = None) -> Example:
    kind = kind or c.pick(BEYOND_KINDS)
    feats = {f"beyond.{kind}"}
    pay, paid = _event_table(c, PAY, 9)
    tables, rows = [pay], {PAY: paid}
    counted, column = PAY, "shipped_on" if kind == "other" else "paid_on"
    platform = Condition(table=PAY, column="platform", op="=", value="aos")
    figures = [
        Measure(table=PAY, aggregation="sum", column="amt", label="합"),
        Measure(table=PAY, aggregation="count", label="건수"),
        Measure(table=PAY, aggregation="count", label="한쪽 건수", filters=[platform]),
    ]
    others = [
        Measure(table=PAY, aggregation="avg", column="amt", label="평균"),
        Measure(table=PAY, aggregation="max", column="amt", label="최대"),
    ]
    if kind == "tables":
        more, seen = _event_table(c, LOGINS, 6)
        tables, rows = [*tables, more], {**rows, LOGINS: seen}
        logins = Measure(table=LOGINS, aggregation="count", label="접속")
        figures = [c.pick(figures), logins]
        others = [Measure(table=LOGINS, aggregation="max", column="amt", label="접속 최대")]
    elif kind == "snapshot":
        days = sorted(set(_some_days(c, 7)))
        first, last = _measured(c, days)
        daily = _table(
            DAILY,
            [
                _col("base_dt", "date", "time", partition_key=True),
                _col("player_id", "string", "identifier"),
                _col("level", "bigint", "measure"),
            ],
            role="snapshot",
            temporal_partition_keys=["base_dt"],
            earliest_partition={"base_dt": first.isoformat()},
            latest_partition={"base_dt": last.isoformat()},
            key_columns=["base_dt", "player_id"],
            key_verified=True,
        )
        held = [(d, p, c.pick([1, 2, 5])) for d in days for p in c.subset(PLAYER_IDS[:3], 0, 3)]
        tables, rows = [daily], {DAILY: held}
        counted, column = DAILY, "base_dt"
        figures = [Measure(table=DAILY, aggregation="count", label="건수")]
        others = [Measure(table=DAILY, aggregation="max", column="level", label="최고")]
    base = c.subset([*figures, *others], 1, 3)
    if kind == "tables":
        base = [*figures, *c.subset(others, 0, 1)]
    if kind == "computed":
        base = [*figures[:2], c.pick(others)]
        ops = c.pick([("difference", 0, 1), ("sum", 0, 1), ("ratio", 0, 1), ("ratio", 2, 1)])
        base.append(Measure(label="이은 값", derive=Derived(op=ops[0], of=ops[1], other=ops[2])))
    along: dict[tuple, Measure] = {}
    for n in range(c.int(1, 3)):
        of = len(base) - 1 if kind == "computed" else c.int(0, len(base) - 1)
        adds = base[of].aggregation in ("sum", "count")
        op = c.pick(["previous", "change_rate", "moving_average", *(["running_total"] * adds)])
        periods = c.int(1, 4) if op == "moving_average" else None
        derive = Derived(op=op, of=of, periods=periods)
        along[op, of, periods] = Measure(label=f"시간 순{n}", derive=derive)
    measures = [*base, *along.values()]
    grain = c.pick(["day", "week", "month"])
    when = Dimension(table=counted, column=column, label="때", time_grain=grain, fill=c.chance(0.3))
    dims = [when]
    if kind == "groups":
        dims.append(Dimension(table=PAY, column="platform", label="플랫폼"))
    filters = []
    if kind == "left_out":
        days = sorted({d for d, *_ in paid})
        near = [d + timedelta(days=n) for d in days for n in (-7, -1, 0, 1)]
        said = [d.isoformat() for d in c.subset(sorted({*near}), 1, 4)]
        op = c.pick(["!=", "!=", "not in", "not in", "in", ">=", "<=", "between"])
        value: Any = said if op in ("in", "not in") else said[0]
        if op == "between":
            value = sorted([said[0], said[-1]])
        if len(days) > 1 and c.chance(0.5):
            # Every day between two there are rows of, and those of the rows between.
            first = c.int(0, len(days) - 2)
            apart = (days[c.int(first + 1, len(days) - 1)] - days[first]).days
            if apart > 1:
                op = "not in"
                value = [(days[first] + timedelta(days=n)).isoformat() for n in range(1, apart)]
        filters.append(Condition(table=PAY, column="paid_on", op=op, value=value))
        if c.chance(0.3):
            filters.append(platform.model_copy(update={"value": "ios"}))
    spec = QuerySpec(answerable=True, measures=measures, dimensions=dims, filters=filters)
    return Example(_world_of(tables, rows, feats), spec, feats)


# A bucket of rows none of which a figure's own conditions keep (fig.own, D59): a definition's
# alone, by the date measured and by another; by another date than the period's, either way
# round; of a daily snapshot by the day it was taken and by another; of a table whose first day
# was never measured, broken down once more.
OWN_BUCKET_KINDS = ("defined", "apart", "snapshot", "unmeasured")


def own_bucket_example(c: Chooser, kind: str | None = None) -> Example:
    """Figures of some of a table's rows, by the weeks and months of them all."""
    kind = kind or c.pick(OWN_BUCKET_KINDS)
    pay, held = _event_table(c, PAY, 9)
    table, days, code, amount = PAY, ["paid_on", "shipped_on"], "platform", "amt"
    period = Period(start=date(2026, 5, 1), end=c.pick([date(2026, 7, 31), date(2026, 9, 30)]))
    spec: dict[str, Any] = {}
    if kind == "snapshot":
        table, days, code, amount = DAILY, ["base_dt", "made_on"], "state", "level"
        taken = sorted({*_some_days(c, 4)})
        first, last = _measured(c, taken)
        pay = _table(
            DAILY,
            [
                _col("base_dt", "date", "time", partition_key=True),
                _col("player_id", "string", "identifier"),
                _col("state", "string", "code"),
                _col("level", "bigint", "measure"),
                _col("made_on", "date", "time"),
            ],
            role="snapshot",
            temporal_partition_keys=["base_dt"],
            earliest_partition={"base_dt": first.isoformat()} if c.chance(0.7) else {},
            latest_partition={"base_dt": last.isoformat()},
            key_columns=["base_dt", "player_id"],
            key_verified=True,
        )
        states, made = c.pick([["aos", "ios"], ["aos", "ios", None]]), _some_days(c, 5)
        held = [
            (day, who, c.pick(states), c.pick([1, 2, 5]), c.pick([*made, None]))
            for day in taken
            for who in c.subset(PLAYER_IDS, 0, 4)
        ]
    elif kind == "unmeasured":
        pay = pay.model_copy(update={"earliest_date": None, "earliest_partition": {}})
    if kind in ("apart", "snapshot") and c.chance(0.4):
        days.reverse()
    by = days[1] if kind in ("apart", "snapshot") or c.chance(0.4) else days[0]
    own = {"filters": [Condition(table=table, column=code, op="=", value="aos")]}
    feats = {f"own_bucket.{kind}"}
    world = _world_of([pay], {table: held}, feats)
    aggregation = c.pick(["sum", "count", "avg"])
    target = {"column": amount} if aggregation != "count" else {}
    figures = [Measure(table=table, aggregation=aggregation, label="일부", **target, **own)]
    if kind == "defined":
        metric = MetricKnowledge(
            id=f"{PAY}.some",
            name="some",
            label="일부",
            table=PAY,
            aggregation=aggregation,
            target_column=target.get("column"),
            time_column=by,
            filters=[Filter(column=code, op="=", value="aos")],
        )
        world.snapshot.metrics.append(metric)
        figures = [Measure(metric=metric.id, label="일부")]
    if c.chance(0.3):
        figures.append(Measure(table=table, aggregation="count", label="모두"))
    if kind in ("defined", "unmeasured") and c.chance(0.3):
        derive = Derived(op=c.pick(["previous", "change_rate"]), of=0)
        figures.append(Measure(label="앞과", derive=derive))
    fill = kind != "apart" and c.chance(0.5)
    grain = c.pick(["day", "week", "month"])
    dims = [Dimension(table=table, column=by, label="때", time_grain=grain, fill=fill)]
    if kind == "unmeasured" or c.chance(0.15):
        dims.append(Dimension(table=table, column=code, label="플랫폼"))
        own_amount = Condition(table=table, column=amount, op=">", value="2")
        if kind != "defined":
            figures[0] = figures[0].model_copy(update={"filters": [own_amount]})
    if kind == "apart" or (kind == "snapshot" and not fill and c.chance(0.4)):
        spec["period"] = period.model_copy(
            update={"column": ColumnRef(table=table, column=days[0])}
        )
    elif kind in ("defined", "unmeasured") and c.chance(0.3):
        spec["period"] = period.model_copy(update={"column": ColumnRef(table=table, column=by)})
    if c.chance(0.2):
        spec["filters"] = [Condition(table=table, column=amount, op="<", value="10")]
    return Example(
        world, QuerySpec(answerable=True, measures=figures, dimensions=dims, **spec), feats
    )


# ======================================================================================
# One row kept of each thing (D60): a condition the code places, no word of the model's
# ======================================================================================

# Where the condition stands: on the question's rows, on one figure's, among its own conditions
# or beside them (the two are other numbers), in a tree, of the row's parent or that one's, under
# a figure made of two, in labels and in a case of the row, in an inner query, on the rows of
# another table, on each of two tables that meet, with the question read in time, as the state of
# the day its period ends, under a parent's number averaged (counted once of each parent, or
# not), and under a figure of every row of the question. `once`: always of no order, so that a
# count is of things, asked by what the rows of a thing do not share, and by what they do.
# `graded`: in every label, so that the label is the thing's (D81), mostly under a number of things.
# `state`: a day's state asked for by the question's sense of time, of the rows kept, of what things
# are graded by or of both, its day the period's last or said by conditions (D83).
ONE_ROW_KINDS = (
    "rows",
    "figure",
    "places",
    "tree",
    "parent",
    "share",
    "labels",
    "case",
    "inner",
    "elsewhere",
    "tables",
    "time",
    "as_of",
    "averaged",
    "overall",
    "once",
    "graded",
    "state",
)


def _one_row_world(c: Chooser, several: bool = False) -> World:
    """Orders written again as versions of a number, by a player of a server; logins. Rows alike
    in everything they are put in order by, keys counted or not, rows of no thing, rules of the
    counted table and of its parent. `several`: enough of them that a thing has several."""
    days = sorted(DAYS)[:6]
    pay_rule, player_rule = c.chance(0.3), c.chance(0.3)
    keyed = {"key_columns": ["row_id"], "key_verified": True} if c.chance(0.75) else {}
    servers = [(s, c.pick(["a", "b", None]), n) for n, s in enumerate(("s1", "s2")[: c.int(1, 2)])]
    players = [
        (
            p,
            c.pick(["KR", "JP", None]),
            c.pick(["N", "Y", None]) if player_rule else "N",
            c.pick(["s1", "s2", None]),
            c.pick([1, 2, 2, 5, None]),
            c.pick([*days, None]),
        )
        for p in PLAYER_IDS[: c.int(1, 5)]
    ]
    ids = [p for p, *_ in players]
    whole = c.chance(0.5)
    ids += [] if whole else ["p9", None]
    states = ["PAID", "HELD", None, *(["REFUND"] if pay_rule else [])]
    n = c.int(6, 16) if several else c.int(0, 9)
    paid = [
        (
            n - i,
            c.pick(ids),
            c.pick(["a1", "a1", "a2", None]),
            c.pick([1, 2, 2, 3, None]),
            c.pick(states),
            c.pick(["aos", "ios", None]),
            c.pick([1.0, 2.0, 5.0, 10.0, None]),
            c.pick(days),
            c.pick([*days, None]),
        )
        for i in range(n)
    ]
    n = c.int(4, 10) if several else c.int(0, 6)
    seen = [
        (n - i, c.pick(ids), c.pick(["web", "app", None]), c.pick([1, 5, 5, None]), c.pick(days))
        for i in range(n)
    ]
    rule = {"excludes_rows_when": "REFUND"} if pay_rule else {}
    tables = [
        _table(
            SERVERS,
            [
                _col("server_id", "string", "identifier"),
                _col("zone", "string", "code"),
                _col("floor", "bigint", "measure"),
            ],
            role="dimension",
            key_columns=["server_id"],
            key_verified=True,
        ),
        _table(
            PLAYERS,
            [
                _col("player_id", "string", "identifier"),
                _col("country", "string", "code"),
                _col("test_yn", "string", "code", excludes_rows_when="Y" if player_rule else None),
                _col("server_id", "string", "identifier"),
                _col("score", "bigint", "measure"),
                _col("signup_on", "date", "time"),
            ],
            role="dimension",
            key_columns=["player_id"],
            key_verified=True,
        ),
        _table(
            PAY,
            [
                _col("row_id", "bigint", "identifier"),
                _col("player_id", "string", "identifier"),
                _col("order_no", "string", "code"),
                _col("version", "bigint", "measure"),
                _col("status", "string", "code", **rule),
                _col("platform", "string", "code"),
                _col("amt", "double", "measure"),
                _col("paid_on", "date", "time"),
                _col("shipped_on", "date", "time"),
            ],
            **keyed,
        ),
        _table(
            LOGINS,
            [
                _col("row_id", "bigint", "identifier"),
                _col("player_id", "string", "identifier"),
                _col("kind", "string", "code"),
                _col("minutes", "bigint", "measure"),
                _col("login_on", "date", "time"),
            ],
            **keyed,
        ),
    ]
    w = _world_of(tables, {SERVERS: servers, PLAYERS: players, PAY: paid, LOGINS: seen}, set())
    joins = [
        _join(PAY, PLAYERS, [("player_id", "player_id")], whole),
        _join(LOGINS, PLAYERS, [("player_id", "player_id")], whole),
        _join(PLAYERS, SERVERS, [("server_id", "server_id")], False),
    ]
    snapshot = w.snapshot.model_copy(update={"joins": joins})
    return replace(w, snapshot=snapshot, pay_rule=pay_rule, player_rule=player_rule)


# What says a thing of each table, what its rows are put in order by, and the conditions of its own.
_ONE_ROW_THINGS = {
    PAY: ["order_no", "player_id", "platform", "paid_on"],
    PLAYERS: ["country", "server_id"],
    LOGINS: ["player_id", "kind", "login_on"],
}
_ONE_ROW_ORDERS = {
    PAY: ["version", "version", "shipped_on", "amt", "status"],
    PLAYERS: ["score", "score", "signup_on"],
    LOGINS: ["minutes", "minutes", "login_on"],
}


def _one_row_leaf(c: Chooser, table: str) -> Condition:
    of = {
        PAY: [
            ("status", "=", "PAID"),
            ("status", "!=", "HELD"),
            ("platform", "=", "aos"),
            ("amt", ">=", "2"),
            ("shipped_on", "is not null", None),
            ("status", "in", ["PAID", "HELD"]),
        ],
        PLAYERS: [("country", "=", "KR"), ("score", ">", "1"), ("signup_on", "is not null", None)],
        LOGINS: [("kind", "=", "web"), ("kind", "!=", "app"), ("minutes", ">", "1")],
    }
    column, op, value = c.pick(of[table])
    said = {} if value is None else {"value": value}
    return Condition(table=table, column=column, op=op, **said)


def _one_row(c: Chooser, table: str = PAY, **said: Any) -> ConditionTree:
    asked: dict[str, Any] = {"table": table, "each": c.subset(_ONE_ROW_THINGS[table], 1, 2)}
    asked |= {"by": c.pick([None, *_ONE_ROW_ORDERS[table]]), "earliest": c.chance(0.4), **said}
    if asked["by"] is None:
        asked["earliest"] = False
    elif c.chance(0.3):
        then = c.pick(_ONE_ROW_ORDERS[table])
        asked["then"] = [RowOrder(column=then, earliest=c.chance(0.5))]
    if "among" not in asked and c.chance(0.4):
        among = _one_row_leaf(c, table)
        asked["among"] = [c.pick([among, ConditionTree(none_of=[among])])]
    return ConditionTree(one_row=OneRow.model_validate(asked))


def _things_counted(c: Chooser) -> dict[str, Any]:
    """The number of things some of whose rows count once, by no order: broken down, kept and dated
    by what the rows of one do not share, or do; beside the rows, another number of them, or a
    value of the row; and what is made of two of these. Or one condition of the question's read
    both ways: the things a figure's own condition tells apart, and a value of the row kept."""
    days = sorted(DAYS)
    one = _one_row(c, by=None)
    assert one.one_row is not None
    valued = c.pick(["amt", "status", "row_id"])
    counted = Measure(table=PAY, aggregation="count", label="건수")
    others = [
        Measure(table=PAY, aggregation="count", column=valued, label="값이 있는 건수"),
        Measure(table=PAY, aggregation="count", label="조건 건수", filters=[_one_row_leaf(c, PAY)]),
        Measure(table=PAY, aggregation="count_distinct", column="player_id", label="사람"),
        Measure(table=PAY, aggregation="sum", column="amt", label="합"),
    ]
    measures = [counted, *([c.pick([*others[:2], *others])] if c.chance(0.5) else [])]
    says_it = [(PAY, name) for name in one.one_row.each]
    if c.chance(0.1):
        dims = [Dimension(table=t, column=n, label=f"나눔 {n}") for t, n in c.subset(says_it, 0, 1)]
        return {"measures": [others[1], c.pick(others[2:])], "dimensions": dims, "filters": [one]}
    plain = [(PAY, "platform"), (PAY, "status"), (PLAYERS, "country"), (SERVERS, "zone"), *says_it]
    dims = [Dimension(table=t, column=n, label=f"나눔 {n}") for t, n in c.subset(plain, 0, 2)]
    grain = None
    if c.chance(0.25):
        grain = c.pick(["day", "week", "month"])
        when = c.pick(["paid_on", "shipped_on"])
        dims = [Dimension(table=PAY, column=when, label="때", time_grain=grain), *dims[:1]]
    elif c.chance(0.2):
        rows = RowsIn(table=LOGINS, subject=PLAYERS)
        dims = [*dims[:1], Dimension(table=PAY, column="", label="접속", rows_in=rows)]
    elif c.chance(0.2):
        labels = _labels(c, lambda: _one_row_leaf(c, PAY))
        dims = [*dims[:1], Dimension(table=PAY, label="구분", labels=labels)]
    filters: list[Condition | ConditionTree] = []
    where = c.pick(["question", "question", "question", "figure", "figures", "both"])
    if where == "question":
        filters = [one]
    elif where == "both":
        # Of things said by the same columns, among other rows of theirs, or of other things.
        said = {"each": one.one_row.each} if c.chance(0.7) else {}
        filters = [one]
        measures[0] = counted.model_copy(update={"filters": [_one_row(c, by=None, **said)]})
    for i, m in enumerate(measures[: {"figure": 1, "figures": 2}.get(where, 0)]):
        measures[i] = m.model_copy(update={"filters": [one, *m.filters]})
    if c.chance(0.5):
        filters.append(_one_row_leaf(c, PAY))
    if c.chance(0.2):
        filters.append(_one_row_leaf(c, PLAYERS))
    if len(filters) > 1 and c.chance(0.2):
        filters = [ConditionTree(all_of=filters)]
    more: dict[str, Any] = {}
    if c.chance(0.3):
        read = ColumnRef(table=PAY, column=c.pick(["paid_on", "paid_on", "shipped_on"]))
        more["period"] = Period(start=days[c.int(0, 2)], end=days[c.int(2, 5)], column=read)
    if c.chance(0.25):
        there = _one_row(c, LOGINS, by=None)
        having = RowsHaving(
            aggregation="count",
            column=c.pick([None, None, "minutes"]),
            op=c.pick([">=", "<", "="]),
            value=c.pick([1, 2]),
        )
        if c.chance(0.3):
            own = [_one_row_leaf(c, LOGINS)] if c.chance(0.6) else []
            of = [
                RowsFigure(aggregation="count", filters=own),
                RowsFigure(aggregation=c.pick(["sum", "max", "count"]), column="minutes"),
            ]
            two = [FigureFormula(measure=i) for i in (0, 1)]
            made = FigureFormula(op=c.pick(["+", "-", "/"]), left=two[0], right=two[1])
            limit = {"op": having.op, "value": having.value}
            having = RowsHaving(aggregation="made", figures=of, formula=made, **limit)
        beside = [_one_row_leaf(c, LOGINS)] if c.chance(0.4) else []
        more["rows_in"] = [
            RowsIn(
                table=LOGINS,
                subject=PLAYERS,
                present=c.chance(0.7),
                filters=beside,
                kept=[there],
                having=having if c.chance(0.7) else None,
            )
        ]
    ops = ["ratio", "difference", "sum"] if len(measures) > 1 else []
    ops += ["share", "share"] if dims else []
    ops += ["running_total", "previous", "moving_average"] if grain else []
    if ops and c.chance(0.25):
        op = c.pick(ops)
        said = {"other": 1} if op in ("ratio", "difference", "sum") else {}
        said |= {"periods": 2} if op == "moving_average" else {}
        said |= {"within": 0} if op == "share" and len(dims) > 1 and c.chance(0.4) else {}
        measures.append(Measure(label="만든 수", derive=Derived(op=op, of=0, **said)))
    elif dims and not grain and c.chance(0.2):
        within = [0] if len(dims) > 1 and c.chance(0.5) else []
        over = {"label": "전체", "overall": Overall(within=within)}
        measures.append(measures[0].model_copy(update=over))
    if c.chance(0.15):
        more["compare"] = [MeasureCompare(measure=0, op=c.pick([">", "<="]), value=1)]
    return {"measures": measures, "dimensions": dims, "filters": filters, **more}


def _state_said(c: Chooser) -> dict[str, Any]:
    """A day's state asked of the newest row of each thing, named or not (D60's `as_of`, D83): of
    the rows a question keeps, of what things are graded by, or of both. Its day is the last of a
    period, the last that conditions keep of a date of the rows, or none; or it is told otherwise,
    and the question is read as it was."""
    days = [d.isoformat() for d in sorted(DAYS)[:6]]
    thing = c.pick(["player_id", "player_id", "order_no", "platform"])
    by = c.pick(["shipped_on", "shipped_on", "paid_on"])
    named = c.chance(0.2)
    one = _one_row(c, each=[thing], by=by, earliest=c.chance(0.06), as_of=named)
    where = c.pick(["graded", "graded", "graded", "kept", "both", "case"])
    things = Measure(table=PAY, aggregation="count_distinct", column=thing, label="대상 수")
    asked: dict[str, Any] = {"dimensions": [], "measures": [], "filters": []}
    if where in ("graded", "both"):
        branches = [
            LabelBranch(when=ConditionTree(all_of=[_one_row_leaf(c, PAY), one]), label=f"L{i}")
            for i in range(c.int(1, 2))
        ]
        labels = Labels(branches=branches, otherwise=c.pick([None, None, "그 외"]))
        asked["dimensions"] = [Dimension(table=PAY, label="등급", labels=labels)]
        asked["measures"] = [] if c.chance(0.1) else [things]
    if where in ("kept", "both"):
        besides = [_one_row_leaf(c, PAY)] if c.chance(0.4) else []
        asked["filters"] = [ConditionTree(all_of=[*besides, one]) if besides else one]
    if where == "case" or (where == "both" and c.chance(0.4)):
        amount = Expression(column=ColumnRef(table=PAY, column="amt"))
        case = Case(branches=[CaseBranch(when=one, then=amount)])
        scored = Measure(
            table=PAY, aggregation="max", label="점수", expression=Expression(case=case)
        )
        asked["measures"] = [*asked["measures"], scored]
    if c.chance(0.25):
        asked["filters"].append(_one_row_leaf(c, PAY))
    first, last = sorted((c.int(0, 5), c.int(0, 5)))
    on = c.pick([by, by, "shipped_on", "paid_on"])

    def says(column: str, op: str, value: Any) -> Condition:
        return Condition(table=PAY, column=column, op=op, value=value)

    otherwise = ("none", "two", "choice", "own", "listed")
    by_condition = ("up_to", "up_to", "before", "between", "since")
    told = c.pick([*(["period"] * 3), "one_day", "one_day", *by_condition, *otherwise])
    if told in ("period", "one_day"):
        start = sorted(DAYS)[last if told == "one_day" else first]
        of = c.pick([None, "paid_on", "shipped_on"])
        column = ColumnRef(table=PAY, column=of) if of else None
        asked["period"] = Period(start=start, end=sorted(DAYS)[last], column=column)
    elif told in ("up_to", "before", "since"):
        op = {"up_to": "<=", "before": "<", "since": ">="}[told]
        asked["filters"].append(says(on, op, days[last]))
    elif told == "between":
        asked["filters"].append(says(on, "between", [days[first], days[last]]))
    elif told == "two":
        asked["filters"] += [
            says("paid_on", "<=", days[first]),
            says("shipped_on", "<=", days[last]),
        ]
    elif told == "choice":
        either = [says(on, "<=", days[last]), _one_row_leaf(c, PAY)]
        asked["filters"].append(ConditionTree(any_of=either))
    elif told == "own" and asked["measures"]:
        m = asked["measures"][0]
        asked["measures"][0] = m.model_copy(update={"filters": [says(on, "<=", days[last])]})
    elif told == "listed":
        asked["stated"] = [Stated(kind="period", quote="그날")]
    asked["time_sense"] = c.pick(["day_state"] * 6 + ["unstated"]) if named else "day_state"
    return asked


def one_row_example(c: Chooser, kind: str | None = None) -> Example:
    kind = kind or c.pick(ONE_ROW_KINDS)
    w = _one_row_world(c, several=kind == "once")
    feats = {f"one_row.{kind}"}
    if kind == "once":
        return Example(w, QuerySpec(answerable=True, **_things_counted(c)), feats)
    counted = Measure(table=PAY, aggregation="count", label="건수")
    summed = Measure(table=PAY, aggregation="sum", column="amt", label="합")
    others = [
        Measure(table=PAY, aggregation="avg", column="amt", label="평균"),
        Measure(table=PAY, aggregation="count_distinct", column="player_id", label="사람"),
        Measure(table=PAY, aggregation="max", column="version", label="마지막 판"),
    ]
    measures = [counted, summed, *c.subset(others, 0, 1)]
    by = c.pick(
        [None, (PAY, "platform"), (PLAYERS, "country"), (PAY, "order_no"), (SERVERS, "zone")]
    )
    dims = [Dimension(table=by[0], column=by[1], label="나눔")] if by else []
    filters: list[Condition | ConditionTree] = []
    more: dict[str, Any] = {}
    leaf = _one_row_leaf(c, PAY)

    def own(m: Measure, *conditions: Condition | ConditionTree) -> Measure:
        return m.model_copy(update={"filters": [*conditions], "label": f"{m.label} 한 행"})

    if kind == "rows":
        filters = [_one_row(c), *([leaf] if c.chance(0.4) else [])]
    elif kind == "figure":
        measures = [counted, own(c.pick([counted, summed, *others]), _one_row(c))]
        filters = [leaf] if c.chance(0.4) else []
    elif kind == "places":
        one = _one_row(c, among=[])
        assert one.one_row is not None
        inside = one.model_copy(
            update={"one_row": one.one_row.model_copy(update={"among": [leaf]})}
        )
        measures = [own(counted, inside), own(summed, one, leaf)]
    elif kind == "tree":
        parts = [_one_row(c), leaf, *([_one_row(c)] if c.chance(0.3) else [])]
        if c.chance(0.3):
            parts[0] = ConditionTree(none_of=[parts[0]])
        tree = ConditionTree.model_validate({c.pick(["all_of", "any_of", "none_of"]): parts})
        if c.chance(0.3):
            tree = ConditionTree.model_validate(
                {c.pick(["any_of", "none_of"]): [tree, _one_row_leaf(c, PAY)]}
            )
        if c.chance(0.5):
            filters = [tree]
        else:
            measures = [counted, own(summed, tree)]
    elif kind == "parent":
        one = _one_row(c, PLAYERS)
        if c.chance(0.4):
            one = ConditionTree.model_validate({c.pick(["none_of", "any_of"]): [one, leaf]})
        if c.chance(0.5):
            filters = [one, *([_one_row(c)] if c.chance(0.3) else [])]
        else:
            measures = [counted, own(c.pick([counted, summed]), one)]
    elif kind == "share":
        op = c.pick(["ratio", "difference", "ratio"])
        measures = [
            own(counted, _one_row(c)),
            c.pick([counted, summed, own(summed, _one_row(c))]),
            Measure(label="둘로", derive=Derived(op=op, of=0, other=1)),
        ]
    elif kind == "labels":
        when = lambda: c.pick([_one_row(c), leaf, ConditionTree(all_of=[_one_row(c), leaf])])  # noqa: E731
        dims = [Dimension(table=PAY, label="구분", labels=_labels(c, when))]
    elif kind == "graded":
        thing = c.pick(["player_id", "player_id", "order_no", "platform"])
        said = {} if c.chance(0.8) else {"by": None}
        one = _one_row(c, each=[thing], **said)
        others = _one_row(c, each=[thing]) if c.chance(0.15) else one
        ask = c.pick(["with", "with", "alone", "choice"])
        branches = []
        for i, row in enumerate([one, others][: c.int(1, 2)]):
            besides = _one_row_leaf(c, PAY)
            when = {
                "with": ConditionTree(all_of=[besides, row]),
                "alone": row,
                "choice": ConditionTree(any_of=[besides, row]),
            }[ask]
            branches.append(LabelBranch(when=when, label=f"L{i}"))
        labels = Labels(branches=branches, otherwise=c.pick([None, None, "그 외"]))
        dims = [Dimension(table=PAY, label="등급", labels=labels)]
        if c.chance(0.4):
            of_players = Dimension(table=PLAYERS, column="country", label="나라")
            of_months = Dimension(table=PAY, column="paid_on", time_grain="month", label="달")
            beside = [
                Dimension(table=PAY, column="platform", label="플랫폼"),
                of_players,
                of_months,
            ]
            dims.append(c.pick(beside).model_copy(update={"fill": c.chance(0.4)}))
        things = Measure(table=PAY, aggregation="count_distinct", column=thing, label="대상 수")
        measures = [own(things, _one_row_leaf(c, PAY)) if c.chance(0.2) else things]
        if c.chance(0.2):
            every = MetricKnowledge(
                id=f"{PAY}.things",
                name="things",
                label="모든 대상",
                table=PAY,
                aggregation="count_distinct",
                target_column=thing,
                time_column=None,
            )
            w.snapshot.metrics.append(every)
            measures = [m.model_copy(update={"divide_by": every.id}) for m in measures]
        if c.chance(0.2):
            measures.append(c.pick([things.model_copy(update={"label": "또"}), counted, summed]))
        filters = [leaf] if c.chance(0.3) else []
    elif kind == "state":
        said = _state_said(c)
        dims = [*said.pop("dimensions"), *(dims if c.chance(0.3) else [])]
        measures = said.pop("measures") or [counted, *([summed] if c.chance(0.5) else [])]
        filters, more = said.pop("filters"), said
    elif kind == "case":
        amount = Expression(column=ColumnRef(table=PAY, column="amt"))
        when_one = _one_row(c)
        if c.chance(0.4):
            when_one = ConditionTree(all_of=[when_one, leaf])
        case = Case(
            branches=[CaseBranch(when=when_one, then=c.pick([amount, Expression(number=2)]))],
            otherwise=c.pick([None, Expression(number=0), Expression(number=1)]),
        )
        made = Expression(case=case)
        agg = c.pick(["sum", "max", "avg"])
        measures = [counted, Measure(table=PAY, aggregation=agg, label="점수", expression=made)]
    elif kind == "inner":
        thing = Dimension(
            table=PAY, column=c.pick(["player_id", "order_no", "platform"]), label="대상"
        )
        inner: dict[str, Any] = {"measures": [c.pick([counted, summed])], "dimensions": [thing]}
        if c.chance(0.5):
            inner["filters"] = [_one_row(c)]
        else:
            inner["measures"] = [own(c.pick([counted, summed]), _one_row(c))]
        more["over"] = InnerQuery(**inner)
        dims = []
        measures = [
            Measure(table="over", aggregation="count", label="대상 수"),
            Measure(table="over", aggregation=c.pick(["avg", "max"]), column="m0", label="값"),
        ]
    elif kind == "elsewhere":
        kept: list[ConditionTree] = [_one_row(c, LOGINS)]
        if c.chance(0.3):
            kept = [ConditionTree(all_of=[kept[0], _one_row_leaf(c, LOGINS)])]
        said: dict[str, Any] = {"table": LOGINS, "subject": PLAYERS, "present": c.chance(0.6)}
        said["filters"] = [_one_row_leaf(c, LOGINS)] if c.chance(0.4) else []
        if c.chance(0.3):
            column = c.pick([None, "minutes"])
            agg = "count" if column is None else c.pick(["sum", "max"])
            said["having"] = RowsHaving(
                aggregation=agg, column=column, op=c.pick([">=", "<"]), value=c.pick([1, 2, 5])
            )
        if c.chance(0.3):
            said["period"] = Period(start=sorted(DAYS)[1], end=sorted(DAYS)[4])
        more["rows_in"] = [RowsIn(**said, kept=kept)]
        filters = [_one_row(c)] if c.chance(0.3) else []
    elif kind == "tables":
        logins = Measure(table=LOGINS, aggregation="count", label="접속")
        minutes = Measure(table=LOGINS, aggregation="sum", column="minutes", label="접속 분")
        measures = [
            own(c.pick([counted, summed]), _one_row(c)),
            c.pick([logins, own(minutes, _one_row(c, LOGINS)), own(logins, _one_row(c, LOGINS))]),
        ]
        dims = [Dimension(table=PLAYERS, column=c.pick(["country", "player_id"]), label="나눔")]
        filters = [_one_row(c, PLAYERS)] if c.chance(0.3) else []
    elif kind == "time":
        by_date = c.pick(["version", "version", "shipped_on", "paid_on", None])
        one = _one_row(c, by=by_date)
        date_read = ColumnRef(table=PAY, column=c.pick(["paid_on", "shipped_on"]))
        if c.chance(0.6):
            more["period"] = Period(start=sorted(DAYS)[1], end=sorted(DAYS)[4], column=date_read)
        if c.chance(0.6) or "period" not in more:
            grain = c.pick(["day", "week", "month"])
            dims = [
                Dimension(table=PAY, column=date_read.column, label="때", time_grain=grain),
                *(dims if c.chance(0.3) else []),
            ]
        if c.chance(0.5):
            filters = [one]
        else:
            measures = [counted, own(summed, one)]
    elif kind == "as_of":
        state = _one_row(c, by=c.pick(["shipped_on", "shipped_on", "paid_on"]), as_of=True)
        days = sorted(DAYS)[:6]
        if c.chance(0.85):
            read = c.pick([None, "paid_on", "shipped_on"])
            first = c.int(0, 5)
            of_day = ColumnRef(table=PAY, column=read) if read else None
            more["period"] = Period(start=days[first], end=days[c.int(first, 5)], column=of_day)
        if c.chance(0.55):
            filters = [ConditionTree(all_of=[state, leaf]) if c.chance(0.3) else state]
            filters += [leaf] if c.chance(0.4) else []
        else:
            # Each figure of the state, but where the last is of every row.
            whole = [own(m, state, *([leaf] if c.chance(0.4) else [])) for m in (counted, summed)]
            measures = [whole[0], summed if c.chance(0.15) else whole[1]]
        if c.chance(0.1):
            when = Dimension(table=PAY, column="paid_on", label="때", time_grain="month")
            dims = [when]
    elif kind == "averaged":
        each = c.pick(
            [["player_id"], ["player_id"], ["player_id", "paid_on"], ["order_no"], ["paid_on"]]
        )
        score = Measure(table=PAY, aggregation="avg", label="점수 평균")
        scored = (PLAYERS, "score")
        of = c.pick([scored, scored, scored, (SERVERS, "floor")])
        number = Expression(column=ColumnRef(table=of[0], column=of[1]))
        measures = [counted, score.model_copy(update={"expression": number})]
        filters = [_one_row(c, each=each), *([leaf] if c.chance(0.4) else [])]
        dims = c.pick([[], [], [Dimension(table=PAY, column="platform", label="나눔")]])
    elif kind == "overall":
        # Each group's beside the same of every row: either, both or neither of the rows kept.
        figure = c.pick([counted, summed])
        measures = [figure, figure.model_copy(update={"label": "전체", "overall": Overall()})]
        for i in c.subset([0, 1], 0, 2):
            measures[i] = own(measures[i], _one_row(c), *([leaf] if c.chance(0.3) else []))
        dims = dims or [Dimension(table=PAY, column="platform", label="나눔")]
        if c.chance(0.4):
            labels = _labels(c, lambda: c.pick([_one_row(c), leaf]))
            dims = [Dimension(table=PAY, label="구분", labels=labels)]
        filters = [_one_row(c)] if c.chance(0.3) else []
    if kind in ("graded", "state") and c.chance(0.15):
        # The grades are what is asked about, each by how many are of it: an inner question.
        more["over"] = InnerQuery(measures=measures, dimensions=dims, filters=filters)
        agg = c.pick(["max", "avg", "sum"])
        of_grades = Measure(table="over", aggregation="count", label="등급 수")
        value = Measure(table="over", aggregation=agg, column="m0", label="값")
        measures, dims, filters = [of_grades, value], [], []
    spec = QuerySpec(answerable=True, measures=measures, dimensions=dims, filters=filters, **more)
    return Example(w, spec, feats)


# ======================================================================================
# Definitions the person gave, held (core.query.held): a spec refers to them by id
# ======================================================================================

# The kinds drawn: a weighted figure, a case, a column's values read as numbers, a threshold
# on a column (every CompareOp), a threshold on a held figure (a condition referring to a
# figure), a held condition under a none_of of the question's own, a breakdown by the classes
# a document names and the rows of one or two of them (core.query.class_rows); and three of the
# time from one moment of the purchase to another (D48): how long it took, a limit on it, the
# bands of it.
HELD_KINDS = (
    "weights",
    "case",
    "mapped",
    "threshold",
    "on_figure",
    "complement",
    "classes",
    "class_rows",
    "elapsed",
    "elapsed_limit",
    "elapsed_classes",
)
HELD_SOURCE = "conversation:oracle"


def held_definition(term: str, *, figure=None, condition=None, labels=None) -> Any:
    """A definition held whole of `term`, built as the mint holds one (no words read)."""
    from core.query.held import HeldDefinition, held_id

    kind = "figure" if figure is not None else "condition" if labels is None else "classes"
    return HeldDefinition(
        id=held_id(HELD_SOURCE, term),
        term=term,
        kind=kind,
        table=PAY,
        figure=figure,
        condition=condition,
        labels=labels,
        words=term,
        whole=True,
    )


def _classes(c: Chooser, w: World) -> Labels:
    """The classes a document puts a purchase in: bands of one number of it, in any order,
    open or closed, maybe over one another; or rows of any conditions. One name maybe of two
    of them, and what is left maybe unnamed."""
    on = c.pick(["amt", "qty", "price"])

    def band() -> Condition | ConditionTree:
        cuts = ["-1", "0", "1", "1.25", "3", "5"]
        low, high = sorted((c.pick(cuts), c.pick(cuts)), key=Decimal)
        above = Condition(table=PAY, column=on, op=c.pick([">", ">="]), value=low)
        below = Condition(table=PAY, column=on, op=c.pick(["<", "<="]), value=high)
        both = Condition(table=PAY, column=on, op="between", value=[low, high])
        return c.pick([above, below, both, ConditionTree(all_of=[above, below])])

    def rows() -> Condition | ConditionTree:
        return c.pick([_leaf(c, w), _across(c, w), _compared(c)])

    when = band if c.chance(0.6) else rows
    names = ["높음", "보통", "Low", "LOW"]
    return Labels(
        branches=[LabelBranch(when=when(), label=c.pick(names)) for _ in range(c.int(1, 4))],
        otherwise=c.pick([None, "그 밖", "보통"]),
    )


def _elapsed_classes(c: Chooser, e: ElapsedTime) -> Labels:
    """The classes a purchase is put in by how long it took: limits of one length, in any
    order, open or closed, the rest maybe unnamed."""

    def limit(ops: Sequence[str]) -> ConditionTree:
        length = NumbersCompared(
            expression=Expression(elapsed=e), op=c.pick(ops), value=c.pick(_LENGTHS[e.unit])
        )
        return ConditionTree(compared=length)

    def band() -> ConditionTree:
        above, below = limit([">", ">="]), limit(["<", "<="])
        return c.pick([above, below, ConditionTree(all_of=[above, below])])

    return Labels(
        branches=[
            LabelBranch(when=band(), label=c.pick(["높음", "보통", "Low"]))
            for _ in range(c.int(1, 3))
        ],
        otherwise=c.pick([None, "그 밖", "보통"]),
    )


def _weights(c: Chooser) -> Expression:
    """Two of the purchase's numbers, each weighted by its own number (distinct weights)."""
    first, second = c.pick([("amt", "qty"), ("amt", "price"), ("qty", "price")])
    one, other = c.pick([(0.6, 0.4), (2, 0.5), (1.25, -3), (10, 0.1)])
    own = lambda name: Expression(column=ColumnRef(table=PAY, column=name))  # noqa: E731
    return Expression(
        op="+",
        left=Expression(op="*", left=Expression(number=one), right=own(first)),
        right=Expression(op="*", left=Expression(number=other), right=own(second)),
    )


def held_example(c: Chooser, kind: str | None = None) -> tuple[Example, dict[str, Any]]:
    """A question of purchases that refers to definitions held by id, and those definitions
    by id: what the interpreter substitutes on its own and the compiler is given placed."""
    kind = kind or c.pick(HELD_KINDS)
    w = elapsed_world(c) if kind.startswith("elapsed") else expression_world(c)
    feats = set(w.features) | {f"held.{kind}"}
    held: dict[str, Any] = {}

    def hold(d: Any) -> Expression | ConditionTree:
        held[d.id] = d
        if d.kind == "figure":
            return Expression(definition=d.id)
        return ConditionTree(definition=d.id)

    figure: Expression | None = None
    filters: list[Condition | ConditionTree] = []
    measures: list[Measure] = []
    by_class: list[Dimension] = []
    if kind == "weights":
        figure = _weights(c)
    elif kind == "case":
        figure = _case(c, w)
    elif kind == "mapped":
        figure = _combined(c, _tier(c), _number(c), "*+")
    elif kind == "threshold":
        on = c.pick(["amt", "qty", "price"])
        op = c.pick(["=", "!=", ">", ">=", "<", "<="])
        value = c.pick(["0", "1", "1.25", "3", "-2.5"])
        filters.append(
            hold(
                held_definition(
                    "high", condition=Condition(table=PAY, column=on, op=op, value=value)
                )
            )
        )
    elif kind == "on_figure":
        figure = _weights(c)
    elif kind == "elapsed":
        figure = Expression(elapsed=_elapsed_time(c, c.pick(["times", "days", "chosen", "today"])))
        if c.chance(0.3):
            figure = _combined(c, figure, _own_number(c), "*+-")
    elif kind == "elapsed_limit":
        limit = _so_long(c, _elapsed_time(c, c.pick(["times", "days", "chosen"])))
        kept = hold(held_definition("in time", condition=limit))
        assert isinstance(kept, ConditionTree)
        if c.chance(0.4):  # a share of the purchases kept so
            measures.append(Measure(table=PAY, aggregation="count", label="n", filters=[kept]))
        else:
            filters.append(ConditionTree(none_of=[kept]) if c.chance(0.4) else kept)
    elif kind in ("classes", "class_rows", "elapsed_classes"):
        from core.query.class_rows import each_class, number_places

        labels = (
            _elapsed_classes(c, _elapsed_time(c, c.pick(["times", "days"])))
            if kind == "elapsed_classes"
            else _classes(c, w)
        )
        of = held_definition("level", labels=labels)
        each = each_class(of, number_places(w.snapshot))
        held |= {d.id: d for d in [of, *each]}
        whole = kind == "classes" or (kind == "elapsed_classes" and c.chance(0.5))
        if whole or not each:
            by_class.append(Dimension(table=PAY, label="등급", definition=of.id))
        else:
            one, other = (ConditionTree(definition=c.pick(each).id) for _ in range(2))
            rows = c.pick([one, ConditionTree(none_of=[one]), ConditionTree(any_of=[one, other])])
            if c.chance(0.4):
                measures.append(Measure(table=PAY, aggregation="count", label="n", filters=[rows]))
            else:
                filters.append(rows)
    else:  # complement
        filters.append(
            ConditionTree(none_of=[hold(held_definition("kept", condition=_across(c, w)))])
        )
    if figure is not None:
        reference = hold(held_definition("score", figure=figure))
        assert isinstance(reference, Expression)
        if c.chance(0.3):
            reference = Expression(op="*", left=reference, right=_number(c))
        measures.append(
            Measure(
                table=PAY,
                aggregation=c.pick(["sum", "avg", "min", "max"]),
                label="점수",
                expression=reference,
            )
        )
    if kind == "on_figure":
        score = next(iter(held.values()))
        compared = ConditionTree(
            compared=NumbersCompared(
                expression=Expression(definition=score.id),
                op=c.pick(["=", "!=", ">", ">=", "<", "<="]),
                value=c.pick([0, 1, 2.5, 10]),
            )
        )
        filters.append(hold(held_definition("high score", condition=compared)))
    if not measures or c.chance(0.3):
        measures.append(Measure(table=PAY, aggregation="count", label="건수"))
    spec: dict[str, Any] = {"measures": measures, "filters": filters}
    if c.chance(0.5):
        by = c.pick([(PAY, "platform"), (PLAYERS, "country"), (PAY, "player_id"), (PAY, "tier")])
        by_class.append(Dimension(table=by[0], column=by[1], label="기준"))
    spec["dimensions"] = by_class
    if c.chance(0.3):
        spec["sort"] = Sort(measure=0, lowest=c.chance(0.5))
    return Example(w, QuerySpec(answerable=True, **spec), feats), held


# ======================================================================================
# A document's calculation over many rows, held, and the rows its reference says
# ======================================================================================

# What the calculation is: one figure, a rate of some of its rows, one of two columns, a
# difference, one of two tables' rows.
CALCULATIONS = ("one", "rate", "per", "difference", "apart")
# What is said beside its id: nothing, conditions of its rows, rows elsewhere, a window,
# another period, a field of another number; or conditions drawn by its own (each again, by
# another writing, another of its column, any), beside the id or of the whole question.
CALCULATION_ROWS = (
    "none",
    "filters",
    "rows_in",
    "window",
    "period_shift",
    "altered",
    "again",
    "asked",
)
# The values the conditions call: a column's own and one it does not hold, and numbers written
# to one place or more.
_CALLED = {
    "platform": ["aos", "ios", "web"],
    "status": ["PAID", "REFUND", "HELD"],
    "tier": ["gold", "silver", "tin"],
    "country": ["KR", "JP", "US"],
    "test_yn": ["N", "Y"],
    "amt": ["1", "2", "2.5", "4.99", "5", "9"],
    "qty": ["0", "1", "2", "3"],
    "price": ["-2.5", "0", "0.1", "0.11", "1.25"],
}


def _known_values(c: Chooser, w: World) -> None:
    """How much the knowledge says of the values the conditions call: a column's listed, or
    not; of a table the profile read whole, read in part, or did not."""
    listed = {name: _CALLED[name][:2] for name in ("status", "country", "test_yn")}
    tables = []
    for t in w.snapshot.tables:
        if t.id in (PAY, PLAYERS):
            columns = [
                col.model_copy(update={"values": listed[col.name]})
                if col.name in listed and c.chance(0.5)
                else col
                for col in t.columns
            ]
            t = t.model_copy(update={"columns": columns, "rows": c.pick([None, 100, 90_000])})
        tables.append(t)
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})


def _of_column(c: Chooser, table: str, column: str) -> Condition:
    """A condition on a column of the row's, any of the values called."""
    own, called = {"table": table, "column": column}, _CALLED[column]
    if column in ("amt", "qty", "price"):
        op = c.pick(["=", "!=", ">", ">=", "<", "<=", "between", "is null", "is not null"])
        if op == "between":
            low = c.int(0, len(called) - 1)
            high = c.int(low, len(called) - 1)
            return Condition(**own, op=op, value=[called[low], called[high]])
        return Condition(**own, op=op, value="" if "null" in op else c.pick(called))
    op = c.pick(["=", "=", "in", "!=", "not in", "like", "not like", "is null", "is not null"])
    if op in ("in", "not in"):
        return Condition(**own, op=op, value=c.subset(called, 1, 2))
    if "null" in op:
        return Condition(**own, op=op, value="")
    value = c.pick(called)
    if "like" in op:  # by its first letter or its last, begun so, a word of it, or written whole
        value = c.pick([f"{value[0]}%", f"%{value[-1]}", f"{value}%", f"%{value}%", value])
    return Condition(**own, op=op, value=value)


def _of_a_row(c: Chooser, *, players: bool = False) -> Condition | ConditionTree:
    """A condition on a purchase, of its own or its player's (`players`: theirs alone), or two
    in a tree."""
    columns = [(PLAYERS, "country"), (PLAYERS, "test_yn")]
    if not players:
        columns += [(PAY, name) for name in ("platform", "status", "tier", "amt", "qty", "price")]
    one = _of_column(c, *c.pick(columns))
    if players or c.chance(0.8):
        return one  # figures of two tables: no tree is planned for them
    group = c.pick(["any_of", "none_of"])
    return ConditionTree(**{group: [one, _of_column(c, *c.pick(columns))]})


def _written_again(c: Chooser, x: Condition | ConditionTree) -> Condition | ConditionTree:
    """`x` by another writing, of the same rows whatever a row holds."""
    if isinstance(x, ConditionTree) or c.chance(0.2):
        twice = ConditionTree(none_of=[ConditionTree(none_of=[x])])
        return c.pick([x, twice, ConditionTree(any_of=[x, x]), ConditionTree(all_of=[x])])
    values = x.value if isinstance(x.value, list) else [x.value]
    if x.op in ("=", "in", "!=", "not in"):
        positive = x.op in ("=", "in")
        if c.chance(0.3) and not positive:
            same = x.model_copy(update={"op": "in", "value": values})
            return ConditionTree(none_of=[same])
        if len(values) == 1 and c.chance(0.4):
            return x.model_copy(update={"op": "=" if positive else "!=", "value": values[0]})
        op = "in" if positive else "not in"
        return x.model_copy(update={"op": op, "value": values[::-1]})
    if x.op == "between":
        bounds = zip((">=", "<="), values, strict=True)
        return ConditionTree(
            all_of=[x.model_copy(update={"op": op, "value": value}) for op, value in bounds]
        )
    if x.column in ("amt", "price") and "null" not in x.op:
        return x.model_copy(update={"value": f"{Decimal(values[0]):.2f}"})
    return x


def _by_its_own(
    c: Chooser, own: Sequence[Condition | ConditionTree], *, players: bool
) -> list[Condition | ConditionTree]:
    """One to three conditions said beside a calculation counted on `own`: one of these again,
    another of its column, or any."""
    found: list[Condition | ConditionTree] = []
    for _ in range(c.pick([1, 1, 1, 2, 2, 3])):
        x = c.pick(own) if own else None
        if x is not None and c.chance(0.5):
            found.append(_written_again(c, x))
        elif isinstance(x, Condition) and c.chance(0.6):
            found.append(_of_column(c, x.table, x.column))
        else:
            found.append(_of_a_row(c, players=players))
    if len(found) > 1 and c.chance(0.2):
        return [ConditionTree(all_of=found)]
    return found


def _elsewhere(c: Chooser) -> RowsIn:
    """That the purchase's player has, or has no, rows of another table."""
    graded = Condition(table=DAILY, column="grade", op="=", value="VIP")
    at = c.pick([{"table": LOGINS}, {"table": DAILY}, {"table": DAILY, "filters": [graded]}])
    return RowsIn(**at, present=c.chance(0.7), within="ever")


def _calculation(c: Chooser, kind: str) -> list[Measure]:
    """The measures a document's calculation is held as, its number last: each figure on rows
    of its own, or of both, or on every row."""

    def on(p: float, *also: Condition | ConditionTree) -> dict[str, Any]:
        own = [_of_a_row(c, players=kind == "apart")] if c.chance(p) else []
        return {"filters": [*own, *also]}

    amount = Measure(table=PAY, aggregation="sum", column="amt", label="금액")
    rows = Measure(table=PAY, aggregation="count", label="건수")
    if kind == "one":
        aggregation, column = c.pick(
            [
                ("sum", "amt"),
                ("avg", "price"),
                ("max", "qty"),
                ("min", "amt"),
                ("count", None),
                ("count_distinct", "player_id"),
            ]
        )
        figure = {"aggregation": aggregation, "column": column} | on(0.4)
        return [amount.model_copy(update=figure)]
    if kind == "rate":
        both = on(0.3)["filters"]
        some = on(1, *both) if c.chance(0.9) else {"rows_in": [_elsewhere(c)], "filters": both}
        if c.chance(0.25):
            some["filters"] = [_of_a_row(c), *some["filters"]]
        parts = [rows.model_copy(update=some), rows.model_copy(update={"filters": both})]
        if c.chance(0.15):
            parts.reverse()  # the repairs for each rework
    elif kind == "per":
        payers = Measure(table=PAY, aggregation="count_distinct", column="player_id", label="인원")
        parts = [amount.model_copy(update=on(0.5)), payers.model_copy(update=on(0.3))]
    elif kind == "difference":
        other = amount.model_copy(update={"column": c.pick(["amt", "qty"])} | on(0.3))
        parts = [amount.model_copy(update=on(1)), other]
    else:
        logins = Measure(table=LOGINS, aggregation="count", label="접속")
        parts = [amount.model_copy(update=on(0.4)), logins]
    op = "difference" if kind == "difference" else "ratio"
    derive = _times_a_number(c, op) if c.chance(0.4) else Derived(op=op, of=0, other=1)
    return [*parts, Measure(label="값", derive=derive)]


def _times_a_number(c: Chooser, op: str) -> Derived:
    """The ratio or the difference of two figures as a document may write it: a formula of
    them, so many times over (a rate times 100), the number anywhere it scales the whole."""
    one, other = FigureFormula(measure=0), FigureFormula(measure=1)

    def by(sign: str, left: FigureFormula, right: FigureFormula) -> FigureFormula:
        return FigureFormula(op=sign, left=left, right=right)

    def number(value: float) -> FigureFormula:
        return FigureFormula(number=value)

    n = c.pick([100, 0.5, -1, 1])
    if op == "ratio":
        plain = by("/", one, other)
        ways = [by("/", by("*", one, number(n)), other), by("/", one, by("/", other, number(n)))]
    else:
        plain = by("-", one, other)
        ways = [by("-", by("*", one, number(n)), by("*", number(n), other))]
    ways += [by("*", plain, number(n)), by("*", number(n), plain), by("/", plain, number(n))]
    made = c.pick([*ways, by("+", ways[-1], number(0)), by("-", number(0), ways[-1])])
    return Derived(op="formula", of=made.reads()[0], formula=made)


def calculation_example(
    c: Chooser, kind: str | None = None, said: str | None = None
) -> tuple[Example, dict[str, Any]]:
    """A question asking a document's calculation, on the rows said beside its id or of the whole
    question, maybe beside the same one of every row, another document's, a figure it is made
    of or any, or each group's counted again; and the definitions held."""
    from core.query.held import HeldDefinition

    w = expression_world(c)
    kind, said = kind or c.pick(CALCULATIONS), said or c.pick(CALCULATION_ROWS)
    feats = set(w.features) | {f"calculation.{kind}", f"calculation.rows.{said}"}

    def hold(name: str, term: str, measures: list[Measure]) -> HeldDefinition:
        return HeldDefinition(
            id=f"doc:{name}",
            term=term,
            kind="measures",
            table=PAY,
            measures=measures,
            words=term,
            whole=True,
        )

    figures = _calculation(c, kind)
    d = hold("0a1b2c3d", "값", figures)
    held = {d.id: d}
    own = [x for m in figures for x in m.filters]
    asked: list[Condition | ConditionTree] = []
    rows: dict[str, Any] = {}
    if said == "filters":
        players = kind == "apart" and c.chance(0.8)  # what both tables' rows reach
        rows = {"filters": [_of_a_row(c, players=players) for _ in range(c.int(1, 2))]}
    elif said == "rows_in":
        rows = {"rows_in": [_rows_in(c, w, PAY, feats)]}
    elif said == "window":
        on = ColumnRef(table=PAY, column=_time_column(w, PAY))
        signup = ColumnRef(table=PLAYERS, column="signup_on")
        rows = {"window": Window(column=on, anchor=signup, start_days=0, end_days=c.pick([7, 30]))}
    elif said == "period_shift":
        rows = _moved(c)
    elif said in ("again", "asked"):
        _known_values(c, w)
        beside = _by_its_own(c, own, players=kind == "apart")
        if said == "asked":
            asked, beside = beside, []
            if c.chance(0.2):
                beside = _by_its_own(c, own, players=kind == "apart")
        rows = {"filters": beside} if beside else {}
        own_rows = [x for m in figures for x in m.rows_in]
        if own_rows and c.chance(0.6):
            rows["rows_in"] = [c.pick([*own_rows, _elsewhere(c)])]
    elif said == "altered":
        rows = c.pick([{"overall": Overall()}, {"aggregation": "median"}, {"table": LOGINS}])
        if kind == "apart":
            rows = {"overall": Overall()}  # its other table is one of its own
    reference = Measure(definition=d.id, label="그 값", **rows)
    measures = [reference]
    if rows and c.chance(0.3):
        measures.append(Measure(definition=d.id, label="전체 값"))
        feats.add("calculation.beside_all")
    if said == "asked" and c.chance(0.3):
        other = hold("4e5f6a7b", "다른 값", _calculation(c, kind))
        held[other.id] = other
        measures.append(Measure(definition=other.id, label="다른 값"))
        feats.add("calculation.beside_another")
    if kind != "one" and c.chance(0.4):
        # A figure it is made of, of the same rows or of every row: that one, not a second.
        beside_it = c.pick([m for m in figures if m.derive is None])
        if said == "filters" and c.chance(0.6):
            more = [*beside_it.filters, *rows["filters"]]
            beside_it = beside_it.model_copy(update={"filters": more})
        measures.insert(c.int(0, 1), beside_it.model_copy(update={"label": "따로"}))
        feats.add("calculation.beside_a_figure")
    elif said == "asked" and c.chance(0.6):
        largest = Measure(table=PAY, aggregation="max", column="price", label="따로")
        measures.insert(c.int(0, 1), largest)
        feats.add("calculation.beside_a_figure")
    spec: dict[str, Any] = {"measures": measures, "filters": asked}
    if said == "period_shift" or c.chance(0.3):
        start, end = c.pick(PERIODS[:5])
        spec["period"] = Period(start=start, end=end)
    if c.chance(0.4):
        by = (
            [(PLAYERS, "country")] if kind == "apart" else [(PAY, "platform"), (PLAYERS, "country")]
        )
        at, column = c.pick(by)
        spec["dimensions"] = [Dimension(table=at, column=column, label="기준")]
    if said != "period_shift" and c.chance(0.3):
        spec["sort"] = Sort(measure=c.int(0, len(measures) - 1), lowest=c.chance(0.5))
    written = [*own, *asked, *(x for m in measures for x in m.filters)]
    if c.chance(0.25) and all(isinstance(x, Condition) for x in written):
        # Each group's, counted again: the inner query's measures say it, and no tree.
        spec.pop("sort", None)
        subject = Dimension(
            table=PLAYERS if kind == "apart" else PAY, column="player_id", label="대상"
        )
        inner = InnerQuery(**{"dimensions": [subject]} | spec)
        again = Measure(
            table="over",
            aggregation=c.pick(["max", "min", "sum"]),
            column=f"m{measures.index(reference)}",
            label="다시",
        )
        spec = {"over": inner, "measures": [again]}
        feats.add("calculation.over")
    return Example(w, QuerySpec(answerable=True, **spec), feats), held


def _in_its_number(c: Chooser, w: World, m: Measure) -> Measure | None:
    """A figure counted on conditions of its own, some of them in its number: the sum of 1, or
    of so many taken off after, where they hold for a count, the value there for any other, or
    1 there times the value; None of one that has none, or whose number is no row's."""
    if not m.filters or m.aggregation not in ("count", "sum", "avg", "min", "max"):
        return None
    some, times = c.subset(m.filters, 1, len(m.filters)), c.pick([1, 1, 100])
    counted, only = m.aggregation == "count", some[0]
    column = {"column": {"table": m.table, "column": m.column}}
    flagged = not counted and c.chance(0.5)
    then = {"number": times} if counted or flagged else column
    if not (counted or flagged) and times != 1:
        then = {"op": "*", "left": column, "right": {"number": times}}
    number: dict[str, Any] = {}
    other = {"otherwise": {"number": 0}} if m.aggregation in ("count", "sum") else {}
    mapped = (counted or flagged) and len(some) == 1 and isinstance(only, Condition)
    if mapped and only.op in ("=", "in"):
        values = only.value if isinstance(only.value, list) else [only.value]
        known = next(x for x in w.snapshot.table(only.table).columns if x.name == only.column)
        if c.chance(0.5) and {*values} <= {*known.values}:
            read = [{"value": v, "number": times} for v in values]
            number = {"mapped": {"table": only.table, "column": only.column, "numbers": read}}
            number["mapped"] |= {"otherwise": 0} if other and c.chance(0.5) else {}
    if not number:
        when = only if len(some) == 1 else ConditionTree(all_of=some)
        branch = {"when": when.model_dump(mode="json", exclude_defaults=True), "then": then}
        number = {"case": {"branches": [branch]} | (other if c.chance(0.5) else {})}
    if flagged:
        left, right = c.pick([(number, column), (column, number)])
        number = {"op": "*", "left": left, "right": right}
    if times != 1:
        number = {"op": "/", "left": number, "right": {"number": times}}
    return Measure(
        table=m.table,
        aggregation="sum" if counted else m.aggregation,
        expression=Expression.model_validate(number),
        label=m.label,
        filters=[x for x in m.filters if x not in some],
        rows_in=m.rows_in,
    )


def in_its_numbers(c: Chooser, w: World, figures: list[Measure]) -> list[Measure] | None:
    """A document's calculation with the conditions of its figures written in their numbers:
    each figure's, or a rate the average of 1 where a row is of its numerator, else 0."""
    parts = [m for m in figures if m.derive is None]
    if len(parts) == 2 and all(m.aggregation == "count" and not m.rows_in for m in parts):
        some, every = (m.filters for m in parts)
        own = [x for x in some if x not in every]
        if own and all(x in some for x in every) and c.chance(0.5):
            when = own[0] if len(own) == 1 else ConditionTree(all_of=own)
            branch = {"when": when.model_dump(mode="json", exclude_defaults=True)}
            number = {"branches": [branch | {"then": {"number": 1}}], "otherwise": {"number": 0}}
            rate = Measure(table=PAY, aggregation="avg", label=figures[-1].label, filters=every)
            rate = rate.model_copy(
                update={"expression": Expression.model_validate({"case": number})}
            )
            return [rate, *_so_many_times(figures[-1])]
    written = [_in_its_number(c, w, m) for m in parts]
    if not any(written):
        return None
    made = [x or m for x, m in zip(written, parts, strict=True)]
    return [*made, *(m for m in figures if m.derive is not None)]


def _so_many_times(share: Measure) -> list[Measure]:
    """What a share is times, where it is a formula of its two figures: of the one figure that
    is the share itself."""
    from oracle.said_rows import formula_of

    if share.derive is None or share.derive.formula is None:
        return []
    times = formula_of(share.derive.formula, (Fraction(1), Fraction(1)))
    of = {"left": FigureFormula(measure=0), "right": FigureFormula(number=float(times))}
    made = Derived(op="formula", of=0, formula=FigureFormula(op="*", **of))
    return [Measure(label=share.label, derive=made)]


# ======================================================================================
# A document's definition of the many rows of each thing, held (definition table held.things)
# ======================================================================================

# A condition on the players by what their rows come to: of the question's players, with one of
# their own, left out by it, of one figure, beside a calculation over many rows, in a question
# of days; and a number made of each player's own: in groups, of days, on the rows said beside
# its id.
THINGS = (
    "kept",
    "own_too",
    "others",
    "figure",
    "beside",
    "days",
    "each",
    "each_days",
    "each_said",
)


def _held_of_things(name: str, term: str, **parts: Any) -> Any:
    from core.query.held import HeldDefinition

    return HeldDefinition(id=f"doc:{name}", term=term, words=term, whole=True, **parts)


def _rows_of_each(c: Chooser, *besides: str) -> RowsIn:
    """That a player has, or has none of, the rows of one table (of none of `besides`); or
    what those come to."""
    other = c.pick([t for t in (PAY, PAY, PAY, LOGINS, DAILY) if t not in besides])
    some: list[Condition] = []
    if other == PAY and c.chance(0.4):
        some = [_of_column(c, PAY, c.pick(["platform", "status", "tier", "qty"]))]
    elif other == DAILY and c.chance(0.4):
        some = [Condition(table=DAILY, column="grade", op="=", value="VIP")]
    days = c.pick(["question", "question", "question", "ever"])
    said = {"table": other, "filters": some, "within": days, "subject": c.pick([None, PLAYERS])}
    if c.chance(0.25):
        return RowsIn.model_validate(said | {"present": c.chance(0.5)})
    aggregation, column = c.pick(HAVING_FIGURES[other])
    having = RowsHaving(
        aggregation=aggregation,  # type: ignore[arg-type]
        column=column,
        op=c.pick([">=", ">", "<", "<=", "=", "!="]),
        value=float(c.pick([1, 2, 3, 5, 10])),
    )
    return RowsIn.model_validate(said | {"having": having, "present": c.chance(0.85)})


def _things_kept(c: Chooser, *, alone: bool) -> Any:
    """The players a document calls by a word, by their rows and maybe a condition of their
    own (`alone`: by the rows of one table and nothing else)."""
    rows = [_rows_of_each(c)]
    own = None
    if not alone:
        own = _of_a_row(c, players=True)
        rows += [_rows_of_each(c, rows[0].table)] if c.chance(0.3) else []
    return _held_of_things(
        "5e6f7a8b", "단골", kind="condition", table=PLAYERS, condition=own, rows_in=rows
    )


def _figure_of(c: Chooser, table: str) -> Measure:
    options: list[tuple[str, str | None]] = [("count", None)]
    if table == PAY:
        options += [("sum", "amt"), ("avg", "price"), ("count_distinct", "player_id")]
        options += [("max", "qty"), ("min", "amt")]
    aggregation, column = c.pick(options)
    return Measure(table=table, aggregation=aggregation, column=column, label="수치")


def _made_of_each(c: Chooser) -> tuple[Any, str]:
    """A number made of each player's own, one or two of a player's figures counted again; and
    the table whose rows those are of."""
    table = c.pick([PAY, PAY, PAY, LOGINS])
    figures = [_figure_of(c, table) for _ in range(c.pick([1, 1, 1, 2]))]
    figures = [m.model_copy(update={"label": f"각 {i}"}) for i, m in enumerate(figures)]
    if table == PAY and c.chance(0.25):
        own = [_of_column(c, PAY, c.pick(["status", "platform", "qty"]))]
        figures = [m.model_copy(update={"filters": own}) for m in figures]

    def again(i: int) -> Measure:
        how = c.pick(["avg", "sum", "max", "min", "count"])
        return Measure(table="over", aggregation=how, column=f"m{i}", label=f"다시 {i}")

    measures = [again(0)]
    if len(figures) > 1 or c.chance(0.3):
        measures.append(again(len(figures) - 1))
        op = c.pick(["ratio", "difference", "sum"])
        measures.append(Measure(label="값", derive=Derived(op=op, of=0, other=1)))
    of = c.pick([table, table, PLAYERS])  # by the key its rows hold, or the players' own
    whose = Condition(table=of, column="player_id", op="is not null", value="")
    query = InnerQuery(
        dimensions=[Dimension(table=of, column="player_id", label="대상")],
        measures=figures,
        filters=[whose] if c.chance(0.7) else [],
    )
    d = _held_of_things(
        "9a8b7c6d", "사람마다", kind="measures", table=table, measures=measures, over=query
    )
    return d, table


def things_example(c: Chooser, kind: str | None = None) -> tuple[Example, dict[str, Any]]:
    """A question by a document's definition of the many rows of each player (`kind`, of
    THINGS), and the definitions held."""
    kind = kind or c.pick(THINGS)
    w = expression_world(c)
    feats = set(w.features) | {f"things.{kind}"}
    if kind.startswith("each"):
        return _asked_of_each(c, w, kind, feats)
    d = _things_kept(c, alone=kind == "others" or (kind != "own_too" and c.chance(0.7)))
    held = {d.id: d}
    counted = PAY if kind == "beside" else c.pick([PAY, PAY, PLAYERS, LOGINS])
    figure = _figure_of(c, counted)
    spec: dict[str, Any] = {}
    if c.chance(0.4):
        by = (PAY, "platform") if counted == PAY and c.chance(0.5) else (PLAYERS, "country")
        spec["dimensions"] = [Dimension(table=by[0], column=by[1], label="기준")]
    said: dict[str, Any] = {}
    beside: list[Condition | ConditionTree] = []
    if kind == "days" or c.chance(0.1):
        ways = ["period", "period", "month", *([] if kind == "beside" else ["since"])]
        named = c.pick(ways) if counted != PLAYERS else "since"
        if named == "period":
            start, end = c.pick(PERIODS)
            spec["period"] = Period(start=start, end=end)
        elif named == "month":
            on = _time_column(w, counted)
            month = Dimension(table=counted, column=on, label="달", time_grain="month")
            spec["dimensions"] = [*spec.get("dimensions", []), month]
        else:
            since = c.pick(["2026-01-01", "2025-06-01", "2026-06-15"])
            beside.append(Condition(table=PLAYERS, column="signup_on", op=">=", value=since))
        feats.add(f"things.names.{named}")
        if d.undated and c.chance(0.85):
            said["within"] = c.pick(["question", "ever"])
    reference = ConditionTree(definition=d.id, **said)
    if kind == "others":
        reference = ConditionTree(none_of=[reference])
    if c.chance(0.4):
        beside.append(_of_a_row(c, players=counted != PAY))
    asked = [*beside, reference]
    if c.chance(0.4):
        asked.reverse()
    if len(asked) > 1 and c.chance(0.3):
        asked = [ConditionTree(all_of=asked)]
    if kind == "figure":
        only = figure.model_copy(update={"filters": asked, "label": "그중"})
        spec["measures"] = [figure, only] if c.chance(0.7) else [only]
    elif kind == "beside":
        figures = _calculation(c, c.pick(["one", "rate", "per"]))
        of = _held_of_things("1f2e3d4c", "비율", kind="measures", table=PAY, measures=figures)
        held[of.id] = of
        spec["measures"] = [Measure(definition=of.id, label="그 값", filters=asked)]
        if c.chance(0.4):
            spec["measures"].append(Measure(definition=of.id, label="전체 값"))
    else:
        spec |= {"measures": [figure], "filters": asked}
    return Example(w, QuerySpec(answerable=True, **spec), feats), held


def _asked_of_each(
    c: Chooser, w: World, kind: str, feats: set[str]
) -> tuple[Example, dict[str, Any]]:
    """A question asking a number made of each player's own (things_example)."""
    d, table = _made_of_each(c)
    held = {d.id: d}
    columns = [("status", "qty", "platform"), ()][table == LOGINS]

    def on_rows() -> Condition:
        if not columns or c.chance(0.4):
            return _of_column(c, PLAYERS, c.pick(["country", "test_yn"]))
        return _of_column(c, PAY, c.pick(columns))

    said: dict[str, Any] = {}
    if kind == "each_said":
        said = {"filters": [on_rows() for _ in range(c.int(1, 2))]}
        if c.chance(0.4):
            said["rows_in"] = [_elsewhere(c)]
    spec: dict[str, Any] = {"measures": [Measure(definition=d.id, label="그 값", **said)]}
    if c.chance(0.4):
        spec["filters"] = [on_rows() for _ in range(c.int(1, 2))]
    if "rows_in" not in said and c.chance(0.2):
        spec["rows_in"] = [_elsewhere(c)]
    elif "rows_in" not in said and c.chance(0.25):
        kept = _things_kept(c, alone=c.chance(0.6))
        held[kept.id] = kept
        within = {"within": c.pick(["question", "ever"])} if kept.undated else {}
        reference = ConditionTree(definition=kept.id, **within)
        spec["filters"] = [*spec.get("filters", []), reference]
        feats.add("things.each_of_kept")
    groups = [(PLAYERS, "country"), (table, "player_id")]
    groups += [(PAY, "platform")] if table == PAY else []
    dimensions = [
        Dimension(table=at, column=column, label=f"기준 {i}")
        for i, (at, column) in enumerate(c.subset(groups, 0, 2))
    ]
    if kind == "each_days":
        if c.chance(0.6):
            start, end = c.pick(PERIODS)
            spec["period"] = Period(start=start, end=end)
        if "period" not in spec or c.chance(0.4):
            on, grain = _time_column(w, table), c.pick(["month", "year"])
            dimensions.append(Dimension(table=table, column=on, label="달", time_grain=grain))
    spec["dimensions"] = dimensions
    if dimensions and kind != "each_days" and c.chance(0.3):
        if c.chance(0.5):
            spec["top"] = Top(n=c.int(1, 3), measure=0)
        else:
            spec["sort"] = Sort(measure=0, lowest=c.chance(0.5))
    return Example(w, QuerySpec(answerable=True, **spec), feats), held


# A concept people defined, by its word: said in the names of calculations and of figures.
WORD = "우대"
# The rows it is of, by other words: only the one who asks knows that they are.
OTHER_WORDS = "챙겨 주는 손님 것만 놓고"
# How the calculation is written that one's word is in the name of, and how a question says it.
NAMED = (
    "named.of_every_row",  # a count of all there are is called by the word
    "named.spoken_of",  # or a label of one only speaks of it
    "named.conceived",  # the knowledge calls by the word what the person's are some of
    "named.of_others",  # or what they are not
    "named.each_of_some",  # every figure is, each on a condition of its own or of them all
    "named.alone",  # one counted on a condition is called by the word and "count" alone
    "named.in_its_number",  # its conditions are in what it adds up
    "named.average",  # a share is the average of one number
    "named.counted",  # its name is these alone, and it is one figure
    "named.by_name",  # the question says the word in the names alone
    "named.beside",  # or in the label of a figure beside too
    "named.of_the_rows",  # or of the rows, apart from the names
    "named.other_words",  # or the rows by other words, the word in the names alone
    "named.after",  # it names no calculation
    "named.written_out",  # the concept's condition is written beside its word
)


def _own(m: Measure) -> list[Any]:
    return [*m.filters, *m.rows_in]


def named_example(c: Chooser) -> tuple[Example, dict[str, Any], Any, str]:
    """A question that says a concept by its word in the name of a document's calculation, of a
    figure beside it, or of the rows it asks about, or those by other words, or one asked after
    another, that names no calculation: and what the one who asks means by it, by how a person
    says each, or either where the words do not tell. The spec writes the concept beside the
    calculation, of a figure beside or of the whole question, whichever is meant. The example, the
    definitions held, what is meant (said_rows.Named), and the question's words."""
    from core.knowledge.model import (
        Concept,
        ConceptBinding,
        DefinitionCondition,
        DefinitionStructure,
        TermKnowledge,
    )
    from oracle.said_rows import Named, counted_of, no_row, one_whatever, written_on

    kinds = [k for k in CALCULATIONS if k != "apart"]
    # A share, the concept what it is a share of, said of the whole question: a figure beside it
    # may be of those rows, or of all.
    its_share = c.chance(0.1)
    while True:
        ex, held = calculation_example(c, "rate" if its_share else c.pick(kinds), "none")
        if ex.spec.over is None:
            break
    w = ex.world
    _known_values(c, w)
    feats = set(ex.features)
    beside: dict[str, Any] = {}
    counted = f"{WORD} 건수"

    def called(what: str, p: float) -> str:
        return f"{WORD} {what}" if c.chance(p) else what

    def label_of(m: Measure, name: str) -> str:
        """What a document calls a figure: by the word and "count" alone, or after a word more,
        or by a word more before what it is; by a bracket that speaks of it; by the name."""
        ways = [counted, f"전체 {WORD}", f"{m.label}({WORD} 포함)", called(m.label, 0.5), name]
        return c.pick([*ways, *ways[3:], *ways[3:]])

    def written(d: Any, name: str) -> Any:
        """The definition by this name, its figures called by the word, by the word and "count"
        alone, by the name or by none, and maybe the amount for each payer of the same rows;
        `beside`: the same, their conditions beside them all."""
        same = {}
        if "인원" in [m.label for m in d.measures] and c.chance(0.4):
            same = {"filters": [_of_a_row(c)]}
        measures = []
        for m in d.measures:
            label = {"label": label_of(m, name)}
            measures.append(m.model_copy(update=label | (same if not m.derive else {})))
        beside[d.id] = d.model_copy(update={"measures": measures, "term": name})
        parts = [m for m in measures if m.derive is None]
        by_word = [m for m in parts if WORD in m.label.replace(name, "")]
        for m in by_word:
            if not _own(m) and m.aggregation.startswith("count"):
                spoken = m.label.endswith(")")
                feats.add("named.spoken_of" if spoken else "named.of_every_row")
        if len(parts) > 1 and by_word == parts and all(map(_own, parts)):
            feats.add("named.each_of_some")
        if len(parts) > 1 and any(m.label == counted for m in parts if _own(m)):
            feats.add("named.alone")
        if c.chance(0.4) and (made := in_its_numbers(c, w, measures)):
            feats.add("named.average" if len(made) < len(measures) else "named.in_its_number")
            measures = made
        return beside[d.id].model_copy(update={"measures": measures})

    [d] = held.values()
    only = len(d.measures) == 1 and c.chance(0.5)
    held = {d.id: written(d, counted if only else called("지표", 0.85))}
    if only:
        feats.add("named.counted")
    measures = list(ex.spec.measures)
    if c.chance(0.3):
        other = d.model_copy(
            update={"id": "doc:4e5f6a7b", "measures": _calculation(c, c.pick(kinds))}
        )
        held[other.id] = written(other, called("지수", 0.5))
        measures.append(Measure(definition=other.id, label="다른 값"))
    if all(m.definition for m in measures) and (its_share or c.chance(0.3)):
        measures.append(Measure(table=PAY, aggregation="max", column="price", label="따로"))
    for i, m in enumerate(measures):
        name = held[m.definition].term if m.definition and c.chance(0.4) else called(m.label, 0.4)
        measures[i] = m.model_copy(update={"label": name})

    own = [x for m in d.measures for x in m.filters if isinstance(x, Condition)]
    said: list[Condition] = []
    if its_share and own:
        said = own[:1]
    for _ in range(0 if said else c.pick([1, 1, 2])):
        x = c.pick(own) if own and c.chance(0.75) else None
        if x is None or c.chance(0.3):
            at = (x.table, x.column) if x is not None else c.pick(_TOLD_BY)
            x = _of_column(c, *at)
        said.append(x)
    if no_row(w.snapshot, beside[d.id], [*said]):
        said = said[:1]  # a concept is of some rows
    # Its conditions are one thing said, never a part of them alone.
    every = ConditionTree(all_of=said)
    concept = ConditionTree(any_of=[every, every])

    def counted_so(i: int) -> str:
        """How many figures of a measure count the concept's rows alone by what it says itself:
        "all", "some" or "none"."""
        m = measures[i]
        of = beside[m.definition] if m.definition else d.model_copy(update={"measures": [m]})
        return counted_of(w.snapshot, of, concept)

    # Where the spec writes the word: at the calculation or of the whole question, and of a
    # figure beside; and its condition, instead of the word there, or with it.
    at = next(i for i, m in enumerate(measures) if m.definition == d.id)
    every_one = {*range(len(measures))}
    whole = its_share or c.chance(0.6)
    words = {i for i in every_one if (not whole if i == at else c.chance(0.3))}
    out = {i for i in every_one - words if not measures[i].definition and c.chance(0.3)}
    everywhere = False
    if len(said) == 1 and c.chance(0.4):
        feats.add("named.written_out")
        everywhere = c.chance(0.5)
        out |= set() if everywhere else {at}
    reached = every_one if whole or everywhere else words | out

    # How the question says it: of the rows it asks about, where no figure beside is called by
    # it (which of the two is meant so, the words do not tell).
    called_so = [
        i
        for i in every_one
        if WORD in measures[i].label and measures[i].label not in {x.term for x in held.values()}
    ]
    front = c.chance(0.4) and not any(
        i in called_so or i in words | out or counted_so(i) == "all" for i in every_one - {at}
    )
    # Or of those rows by other words, whatever a figure beside is called: of every figure then.
    in_others = not front and c.chance(0.3)
    naming = [] if c.chance(0.3) else [x for x in held.values() if c.chance(0.9)]
    spoken = [i for i in called_so if not measures[i].definition and c.chance(0.7)]
    names = [x.term for x in naming] + [measures[i].label for i in spoken]
    rows_said = [f"{WORD} 건의"] if front else [OTHER_WORDS] if in_others else []
    question = " ".join([*rows_said, *names, "그 값은?"])
    if front or spoken:
        # One said by its name without the count it ends with: the word is that name then.
        short = [x for x in held.values() if x.term == counted and x not in naming]
        naming, front, spoken = [*naming, *short], front and not short, [] if short else spoken
    aside = front or bool(spoken)

    # What is meant.
    def of_the_rows(i: int) -> bool:
        """Whether a calculation is asked on the concept's rows, as a person says it: of the
        rows the question asks about, and not by its own name, or by a figure's beside. Never
        where it would be one number whatever the data hold: that is no question."""
        of = held[measures[i].definition]
        if counted_so(i) == "all":
            return True  # of its rows as defined
        meant = front or in_others or (aside and WORD not in of.term)
        meant = meant or (of not in naming and c.chance(0.5))
        if i in out or everywhere:
            written = written_on(
                w.snapshot, beside[of.id], *((said, []) if i in out else ([], said))
            )
            meant = meant if written is None else written
        return meant and not one_whatever(w.snapshot, beside[of.id], [concept])

    # What the spec says of the whole question is of a figure beside as it is written: or either,
    # where it may be said for a calculation's name alone, and the figure is not called so.
    unsure = not (front or in_others or everywhere) and any(
        (WORD in held[measures[i].definition].term or not aside)
        and i not in out
        and counted_so(i) != "all"
        for i in reached
        if measures[i].definition
    )
    rows = {
        i
        for i in reached
        if (
            of_the_rows(i)
            if measures[i].definition
            else not unsure or i in {*words, *out, *called_so} or c.chance(0.5)
        )
    }

    def saying(holds: dict[int, dict[str, Any]], **of_all: Any) -> QuerySpec:
        """The question's spec, each of its figures with what is said of its rows, and all."""
        said_of = [m.model_copy(update=holds.get(i, {})) for i, m in enumerate(measures)]
        return ex.spec.model_copy(update={"measures": said_of, **of_all})

    term_said, filters = {"used_terms": [WORD]}, ex.spec.filters
    first = saying(
        {
            i: (term_said if i in words else {})
            | ({"filters": [*measures[i].filters, *said]} if i in out else {})
            for i in every_one
        },
        **(term_said if whole else {}),
        filters=[*filters, *(said if everywhere else [])],
    )
    # Told, the writer writes what is meant: as it wrote it, where that is all it wrote.
    told = first if rows == reached else saying(dict.fromkeys(rows, term_said))
    meant = [saying({i: {"filters": [*measures[i].filters, concept]} for i in rows})]
    if rows == every_one and (whole or everywhere):
        meant.insert(0, saying({}, filters=[*filters, concept]))
    of = PLAYERS if all(x.table == PLAYERS for x in said) and c.chance(0.7) else PAY
    structure = DefinitionStructure(
        table=of,
        conditions=[
            DefinitionCondition(table=x.table, column=x.column, op=x.op, value=x.value)
            for x in said
        ],
    )
    term = TermKnowledge(
        term=WORD,
        meaning=WORD,
        source="u",
        added_by="u",
        added_at=datetime(2026, 7, 1, tzinfo=UTC),
        structure=structure,
    )
    # What the knowledge calls by the word: a purchase, or a player, and a purchase's player.
    concepts = []
    if c.chance(0.5):
        table, key = c.pick([(of, None), (PAY, "pay_id"), (PLAYERS, None)])
        key = key or ("pay_id" if table == PAY else "player_id")
        bindings = [ConceptBinding(table=table, columns=[key], identity=True)]
        if table == PLAYERS and c.chance(0.7):
            bindings.append(ConceptBinding(table=PAY, columns=["player_id"]))
        concepts = [Concept(name="favoured", label=WORD, bindings=bindings)]
        feats.add("named.conceived" if of == table else "named.of_others")
    w.snapshot = w.snapshot.model_copy(update={"terms": [term], "concepts": concepts})
    if not naming:
        feats.add("named.after")
    elif not aside:
        feats.add("named.by_name")
    if aside:
        feats.add("named.of_the_rows" if front else "named.beside")
    if in_others and any(WORD in x.term for x in naming):
        feats.add("named.other_words")
    return replace(ex, spec=first, features=feats), held, Named(meant, told, beside), question


_TOLD_BY = [
    (PLAYERS, "country"),
    (PLAYERS, "test_yn"),
    *((PAY, name) for name in ("platform", "status", "tier", "amt", "qty", "price")),
]


# ======================================================================================
# The middle of a figure's values (definition table agg.median, D70)
# ======================================================================================

# The kinds drawn, each the questions of the grammars above with medians for most of the figures
# that read a value of each row: the main grammar's; of a column of every type; of values far from
# 0 and close together; of a number computed on each row; of the time between two dates, or from
# one moment to another; made into others; beside the same of every row; unknown where a value is
# missing; along a calendar and read back in it; of an inner query's figures, or one of those; of
# a calculation in steps; beside another table's; of a subject's rows elsewhere; of a daily
# snapshot; of the one row kept of each thing; and put in order, or made of others in turn.
MEDIAN_KINDS = (
    *("drawn", "typed", "near", "row", "between", "made", "whole", "unknown", "along", "over"),
    *("steps", "tables", "subjects", "days", "one_row", "places"),
)
_HAVE_A_MIDDLE = frozenset({"sum", "avg", "min", "max", *_SPREAD_AGGS})


def _middle_drawn(c: Chooser, kind: str) -> Example:
    """A question whose figures are to be medians."""

    def spread(*of: str) -> Example:
        return spread_example(c, c.pick(of))

    ways: dict[str, list[Callable[[], Example]]] = {
        "drawn": [lambda: example(c)],
        "typed": [lambda: typed_example(c)],
        "near": [lambda: spread("near")],
        "row": [
            lambda: spread("row"),
            lambda: expression_example(c, c.pick(["sum", "mapped", "parent", "quotient"])),
            lambda: rounded_example(c),
        ],
        "between": [
            lambda: spread("between"),
            lambda: elapsed_example(c, c.pick([k for k in ELAPSED_KINDS if k != "refused"])),
        ],
        "made": [lambda: spread("made"), lambda: formula_example(c)],
        "whole": [lambda: spread("whole"), lambda: overall_example(c)],
        "unknown": [
            lambda: when_missing_example(
                c, c.pick([k for k in WHEN_MISSING_KINDS if k != "refused"])
            )
        ],
        "along": [lambda: spread("bucket"), lambda: beyond_example(c)],
        "over": [
            lambda: spread("over"),
            lambda: over_example(c),
            lambda: inner_example(c, c.pick([k for k in INNER_KINDS if k != "along"])),
        ],
        "steps": [
            lambda: step_example(c, c.pick([k for k in STEP_KINDS if k != "refused"])),
            lambda: over_condition_example(c),
        ],
        "tables": [
            lambda: spread("tables"),
            lambda: across_example(c, c.pick([k for k in ACROSS_KINDS if k != "refused"])),
        ],
        "subjects": [lambda: made_example(c, c.pick([k for k in MADE_KINDS if k != "refused"]))],
        "days": [
            lambda: snapshot_day_example(c),
            lambda: day_sense_example(c),
            lambda: joined_day_example(c),
        ],
        "one_row": [
            lambda: one_row_example(c, c.pick([k for k in ONE_ROW_KINDS if k != "refused"])),
            lambda: row_pick_example(c),
        ],
        "places": [
            lambda: rank_example(c, c.pick([k for k in RANK_KINDS if k != "refused"])),
            lambda: chain_example(c, c.pick([k for k in CHAIN_KINDS if k != "refused"])),
        ],
    }
    return c.pick(ways[kind])()


def _with_middles(c: Chooser, w: World, spec: QuerySpec, often: float) -> QuerySpec:
    """The question, this often a figure that reads a value of each row made the middle of those
    values: its own, those of its first question and of a subject's rows elsewhere. (The first of
    some days, or two figures of one column, now and then: both sides refuse their middle.)"""
    days = {
        (t.id, x.name)
        for t in w.snapshot.tables
        for x in t.columns
        if x.type.startswith(("date", "timestamp", "varchar", "boolean"))
    }

    def middles(measures: list[Measure]) -> list[Measure]:
        made: list[Measure] = []
        for m in measures:
            read = m.column or m.expression is not None or m.between is not None
            known = m.metric is None and m.aggregation in _HAVE_A_MIDDLE and read
            if known and not m.denominator_scope and not m.repeats and c.chance(often):
                middle = m.model_copy(update={"aggregation": "median"})
                alike = any(middle.model_copy(update={"label": x.label}) == x for x in made)
                if not (alike or (m.table, m.column) in days) or c.chance(0.05):
                    m = middle
            made.append(m)
        return made

    def theirs(r: RowsIn) -> RowsIn:
        if r.having is None or not r.having.figures:
            return r
        figures = [
            f.model_copy(update={"aggregation": "median"})
            if f.aggregation in _HAVE_A_MIDDLE and c.chance(often)
            else f
            for f in r.having.figures
        ]
        return r.model_copy(update={"having": r.having.model_copy(update={"figures": figures})})

    def within(asked: QuerySpec | InnerQuery) -> dict[str, Any]:
        measures = [
            m.model_copy(update={"rows_in": [theirs(r) for r in m.rows_in]})
            for m in middles(asked.measures)
        ]
        dimensions = [
            d.model_copy(update={"rows_in": theirs(d.rows_in)}) if d.rows_in is not None else d
            for d in asked.dimensions
        ]
        rows = [theirs(r) for r in asked.rows_in]
        return {"measures": measures, "dimensions": dimensions, "rows_in": rows}

    update = within(spec)
    if isinstance(spec.over, InnerQuery):
        update["over"] = spec.over.model_copy(update=within(spec.over))
    return spec.model_copy(update=update)


def median_example(c: Chooser, kind: str | None = None) -> Example:
    """A question of another grammar with the middle of the values for most of its figures; drawn
    again where none of them reads a value of each row."""
    kind = kind or c.pick(MEDIAN_KINDS)
    for _ in range(12):
        ex = _middle_drawn(c, kind)
        spec = _with_middles(c, ex.world, ex.spec, 0.7)
        if spec == ex.spec:
            spec = _with_middles(c, ex.world, ex.spec, 1)
        if spec != ex.spec:
            break
    return Example(ex.world, spec, ex.features | {f"agg.median.{kind}"})


# ======================================================================================
# Numbers kept in one unit and given in another (definition table measure.given_in, D75)
# ======================================================================================

# The kinds drawn, each the questions of the grammars above with some of the columns their figures
# are made of, or are broken down by, given in another unit than they are kept in: as for the
# middle of the values, and by a column of numbers or its ranges. `refused`: what has none.
GIVEN_KINDS = (*(k for k in MEDIAN_KINDS if k != "subjects"), "broken_down", "refused")
# Ten or a hundred to one, a thousand, and one no decimal holds a part of exactly; the other way.
_TURNS: tuple[tuple[Any, int], ...] = (("/", 100), ("/", 10), ("/", 1000), ("/", 60), ("*", 1000))
_READS_A_NUMBER = frozenset({*_HAVE_A_MIDDLE, "median", "first", "last"})


def _numbers_of(w: World) -> set[tuple[str, str]]:
    kinds = ("tinyint", "smallint", "int", "bigint", "double", "float", "real", "decimal")
    return {
        (t.id, c.name) for t in w.snapshot.tables for c in t.columns if c.type.startswith(kinds)
    }


def _made_of_columns(e: Expression | None) -> list[tuple[str, str]]:
    """The columns a number of the row is made of the values of."""
    if e is None:
        return []
    if e.column is not None:
        return [(e.column.table, e.column.column)]
    case = [*(b.then for b in e.case.branches), e.case.otherwise] if e.case is not None else []
    of = [e.applied.of] if e.applied is not None else []
    of += [e.rounded.of] if e.rounded is not None else []
    return [c for x in (e.left, e.right, e.sqrt, *case, *of) for c in _made_of_columns(x)]


def _with_units(c: Chooser, w: World, spec: QuerySpec, often: float) -> QuerySpec:
    """The question, this often a figure of it or of its first question, or a breakdown by a
    number, given its values in another unit: of one column it reads, or of each in its own."""
    numbers = _numbers_of(w)
    metrics = {m.id: m for m in w.snapshot.metrics}

    def turned(columns: list[tuple[str, str]]) -> list[GivenIn]:
        kept = c.subset(columns, 1, len(columns)) if len(columns) > 1 else columns
        op, by = c.pick(_TURNS)
        if len(kept) > 1 and c.chance(0.5):
            other = c.pick(_TURNS)
            ways = [(op, by) if i % 2 else other for i in range(len(kept))]
        else:
            ways = [(op, by)] * len(kept)
        of = [GivenColumn(table=t, column=name) for t, name in kept]
        among = [
            (way, [x for x, its in zip(of, ways, strict=True) if its == way])
            for way in dict.fromkeys(ways)
        ]
        return [GivenIn(columns=columns, op=op, by=by) for (op, by), columns in among]

    def figures(measures: list[Measure]) -> list[Measure]:
        made = []
        for m in measures:
            metric = metrics.get(m.metric or "")
            how = metric.aggregation if metric else m.aggregation
            table, column = (metric.table, metric.target_column) if metric else (m.table, m.column)
            reads = _made_of_columns(m.expression) or (
                [(table, column)] if table and column else []
            )
            reads = [x for x in dict.fromkeys(reads) if x in numbers]
            if how in _READS_A_NUMBER and reads and not m.gap and not m.between and c.chance(often):
                m = m.model_copy(update={"given_in": turned(reads)})
            made.append(m)
        return made

    def broken(dimensions: list[Dimension]) -> list[Dimension]:
        return [
            d.model_copy(update={"given_in": turned([(d.table, d.column)])[0]})
            if (d.table, d.column) in numbers
            and not (d.rows_in or d.labels or d.time_grain or d.fill or d.membership)
            and c.chance(often)
            else d
            for d in dimensions
        ]

    update: dict[str, Any] = {
        "measures": figures(spec.measures),
        "dimensions": broken(spec.dimensions),
    }
    if isinstance(spec.over, InnerQuery):
        inner = {
            "measures": figures(spec.over.measures),
            "dimensions": broken(spec.over.dimensions),
        }
        update["over"] = spec.over.model_copy(update=inner)
    return spec.model_copy(update=update)


def _broken_down_by_a_number(c: Chooser) -> Example:
    """Purchases by what they came to, or by its ranges, beside figures of it."""
    w = expression_world(c)
    name = c.pick(["amt", "qty", "price"])
    edges = sorted(
        {c.pick([0.5, 1, 2, 5, 10, 20, 50, 100, 1000]) for _ in range(c.pick([1, 2, 3]))}
    )
    by = Dimension(table=PAY, column=name, label="얼마", bins=edges if c.chance(0.6) else None)
    others = [Dimension(table=PLAYERS, column="country", label="국가")] if c.chance(0.4) else []
    measures = [Measure(table=PAY, aggregation="count", label="건수")]
    if c.chance(0.7):
        how = c.pick(["sum", "avg", "min", "max"])
        measures.append(Measure(table=PAY, aggregation=how, column=name, label="값"))
    given = {"filters": [_cond(c, *c.pick(_conditions_for(w, PAY)))]} if c.chance(0.4) else {}
    spec = QuerySpec(answerable=True, measures=measures, dimensions=[by, *others], **given)
    return Example(w, spec, set(w.features))


def _refused_unit(c: Chooser, ex: Example) -> QuerySpec:
    """One of its figures said to give in another unit what it has no number of."""
    turn = GivenIn(columns=[GivenColumn(table=PAY, column="amt")], op="/", by=100)
    which = c.pick(["count", "list", "unread", "twice", "text"])
    m: dict[str, Any] = {"table": PAY, "aggregation": "sum", "column": "amt", "label": "값"}
    if which == "count":
        m |= {"aggregation": c.pick(["count", "count_distinct"])}
    elif which == "list":
        m |= {"aggregation": "list", "column": "qty"}
        turn = turn.model_copy(update={"columns": [ColumnRef(table=PAY, column="qty")]})
    elif which == "unread":
        m |= {"column": "qty"}
    elif which == "text":
        m |= {"aggregation": "max", "column": "platform"}
        turn = turn.model_copy(update={"columns": [ColumnRef(table=PAY, column="platform")]})
    given = [turn, turn.model_copy(update={"by": 10})] if which == "twice" else [turn]
    return QuerySpec(answerable=True, measures=[Measure(**m, given_in=given)])


def given_example(c: Chooser, kind: str | None = None) -> Example:
    """A question of another grammar whose numbers are given in another unit than they are kept
    in; drawn again where none of its figures, nor its breakdowns, is made of a number."""
    kind = kind or c.pick(GIVEN_KINDS)
    for _ in range(12):
        drawn = "drawn" if kind == "refused" else kind
        ex = _broken_down_by_a_number(c) if kind == "broken_down" else _middle_drawn(c, drawn)
        if kind == "refused":
            ex = replace(ex, world=expression_world(c))
            spec = _refused_unit(c, ex)
            break
        spec = _with_units(c, ex.world, ex.spec, 0.7)
        if spec == ex.spec:
            spec = _with_units(c, ex.world, ex.spec, 1)
        if spec != ex.spec:
            break
    return Example(ex.world, spec, ex.features | {f"measure.given_in.{kind}"})


# ======================================================================================
# Two numbers compared as what they come to (definition table compare.digits, D72)
# ======================================================================================

# The kinds drawn: a group's place; the first n, or what is after them, and those of each group;
# what orders groups tied next; a group kept, or labelled, by its figure beside a number or
# another figure; a number of a row beside one, or another; an inner query's figure the outer
# question asks, its first subjects, and the top share of them; and what a subject's rows
# elsewhere come to.
DIGITS_KINDS = (
    *("place", "first", "each", "next", "kept", "beside", "label"),
    *("row", "inner", "subjects", "share", "elsewhere"),
)
# So many tenths, each added up in one way or another: no double holds a tenth, and the sums are
# apart in their last digits (0.1 + 0.2, 0.3).
_TENTHS = (
    ((0.3,), (0.1, 0.2)),
    ((0.6,), (0.1, 0.2, 0.3), (0.2, 0.2, 0.2)),
    ((0.8,), (0.7, 0.1)),
    ((0.9,), (0.3, 0.3, 0.3)),
)
_PAST = (0.3, 0.3, 0.6, 0.8, 0.9, 0.2)
_PAST_OPS = (">", ">=", "<", "<=", "=", "!=")


def tenths_world(c: Chooser) -> World:
    """`world` of a few who paid, each one's purchases of one day and coming to so many tenths,
    many as another's: as doubles in one way (`amt`) and another (`fee`), and as a decimal
    (`cost`)."""
    for _ in range(12):
        w = world(c)
        pay, drawn = w.snapshot.table(PAY), w.rows[PAY]
        whose, at = ([x.name for x in pay.columns].index(x) for x in ("player_id", "amt"))
        players = dict.fromkeys(r[whose] for r in drawn)
        if len(players) > 2:
            break
    asked, rows = c.subset(_TENTHS, 1, 2), []
    for n, player in enumerate(players):
        of = max(drawn, key=lambda r: str(r[0])) if c.chance(0.8) else c.pick(drawn)
        ways = c.pick(asked)
        amounts, fees = ways[n % len(ways)], c.pick(ways)[:: c.pick([1, -1])]
        costs = [Decimal(repr(ways[0][0]))]
        for amt, fee, cost in zip_longest(amounts, fees, costs):
            row = [*of, fee, cost]
            row[whose], row[at] = player, amt
            rows.append(tuple(row))
    w.rows[PAY] = rows
    more = [_col("fee", "double", "measure"), _col("cost", "decimal(6,2)", "measure")]
    held = pay.model_copy(update={"columns": [*pay.columns, *more]})
    tables = [held if t.id == PAY else t for t in w.snapshot.tables]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    return w


def _tenths_together(c: Chooser) -> Expression:
    amt, fee, cost = (
        Expression(column=ColumnRef(table=PAY, column=x)) for x in ("amt", "fee", "cost")
    )
    return Expression(op=c.pick("++-*"), left=amt, right=c.pick([fee, fee, cost]))


def _tenths_figure(c: Chooser, label: str = "합") -> Measure:
    if c.chance(0.2):
        return Measure(table=PAY, aggregation="sum", expression=_tenths_together(c), label=label)
    how, column = c.pick(
        [
            *[("sum", "amt")] * 4,
            *(("sum", "fee"), ("sum", "cost"), ("avg", "amt"), ("avg", "cost")),
            *(("median", "amt"), ("max", "amt"), ("min", "fee")),
        ]
    )
    return Measure(table=PAY, aggregation=how, column=column, label=label)


def digits_example(c: Chooser, kind: str | None = None) -> Example:
    """Purchases of so many tenths, by one breakdown or two, a figure of theirs ranked, cut,
    ordered or compared."""
    kind = kind or c.pick(DIGITS_KINDS)
    w = tenths_world(c)
    feats = set(w.features) | {"digits", f"digits.{kind}"}
    player = Dimension(table=PAY, column="player_id", label="대상")
    platform = Dimension(table=PAY, column="platform", label="플랫폼")
    country = Dimension(table=PLAYERS, column="country", label="국가")
    dims = [c.pick([player, player, platform, country])]
    if dims == [player] and c.chance(0.4):
        dims.append(platform)
    figures = [_tenths_figure(c)]
    if c.chance(0.2):
        # Seven tenths of a hundred, and what so many of them are of one another.
        hundred = FigureFormula(
            op="*", left=FigureFormula(measure=0), right=FigureFormula(number=c.pick([10, 100, 3]))
        )
        figures.append(Measure(label="배", derive=Derived(op="formula", of=0, formula=hundred)))
    of = len(figures) - 1
    past = c.pick(_PAST_OPS), c.pick(_PAST)
    line = MeasureCompare(measure=c.int(0, of), op=past[0], value=past[1])
    spec: dict[str, Any] = {}
    if kind == "place":
        within = c.int(0, len(dims) - 1) if len(dims) > 1 and c.chance(0.5) else None
        figures += [_place(c, of, within), _place(c, of, within)]
    elif kind == "first":
        spec["top"] = Top(n=c.int(1, 3), measure=of, lowest=c.chance(0.4))
        if c.chance(0.3):
            spec["offset"] = c.int(1, 2)
    elif kind == "each":
        dims = [player, platform]
        spec["top_per_group"] = TopPerGroup(dimension=c.int(0, 1), n=c.int(1, 2), measure=of)
    elif kind == "next":
        figures.append(Measure(table=PAY, aggregation="count", label="건수"))
        first = OrderKey(measure=of, lowest=c.chance(0.4))
        spec["sort"] = _asked(c, len(figures), len(dims), feats, first)
        if c.chance(0.4):
            spec["top"] = Top(n=c.int(1, 3), measure=of, lowest=first.lowest)
    elif kind == "kept":
        spec["compare"] = [line]
    elif kind == "beside":
        figures.append(_tenths_figure(c, "견줄 것"))
        spec["compare"] = [MeasureCompare(measure=0, op=past[0], other=len(figures) - 1)]
    elif kind == "label":
        when = [ConditionTree(figure=line)]
        if c.chance(0.4):
            beside = line.model_copy(update={"op": c.pick(_PAST_OPS), "value": c.pick(_PAST)})
            when.append(ConditionTree(figure=beside))
        held = (
            when[0]
            if len(when) == 1
            else ConditionTree(**{c.pick(["all_of", "any_of", "none_of"]): when})
        )
        labels = Labels(
            branches=[LabelBranch(when=held, label="안")], otherwise=c.pick([None, "밖"])
        )
        figures.append(Measure(label="구분", labels=labels))
    elif kind == "row":
        other = Expression(column=ColumnRef(table=PAY, column=c.pick(["cost", "fee"])))
        beside = {"value": past[1]} if c.chance(0.6) else {"other": other}
        limit = NumbersCompared(expression=_tenths_together(c), op=past[0], **beside)
        spec["filters"] = [ConditionTree(compared=limit)]
    elif kind == "elsewhere":
        how, column = c.pick([("sum", "amt"), ("sum", "amt"), ("avg", "amt"), ("sum", "cost")])
        come_to = RowsHaving(aggregation=how, column=column, op=past[0], value=past[1])
        players = Measure(table=PLAYERS, aggregation="count", label="대상 수")
        asked = RowsIn(table=PAY, having=come_to, present=c.chance(0.8))
        by = [country] if c.chance(0.5) else []
        spec = {"measures": [players], "dimensions": by, "rows_in": [asked]}
        return Example(w, QuerySpec(answerable=True, **spec), feats)
    else:
        inner = InnerQuery(measures=figures, dimensions=dims)
        subjects = Measure(table="over", aggregation="count", label="대상 수")
        summed = Measure(table="over", aggregation="max", column=f"m{of}", label="값")
        spec = {"measures": [subjects, summed]}
        if kind == "inner":
            value: Any = str(past[1])
            op = c.pick([*_PAST_OPS, "in", "not in", "between"])
            if op in ("in", "not in", "between"):
                value = [str(x) for x in sorted(c.subset(_PAST, 2, 2))]
            spec["filters"] = [Condition(table="over", column=f"m{of}", op=op, value=value)]
        elif kind == "subjects":
            top = Top(n=c.int(1, 3), measure=of, lowest=c.chance(0.4))
            inner = inner.model_copy(update={"top": top})
            spec["measures"] = [Measure(table="over", aggregation="min", column="d0", label="첫")]
        else:
            ranked = {"ranked_by": f"m{of}"}
            first = Measure(table="over", aggregation="min", column="d0", label="첫")
            spec["measures"] = [x.model_copy(update=ranked) for x in (subjects, first)]
            spec["top_share"] = TopShare(percents=c.pick([[20], [50], [10, 40]]))
        return Example(w, QuerySpec(answerable=True, over=inner, **spec), feats)
    return Example(w, QuerySpec(answerable=True, measures=figures, dimensions=dims, **spec), feats)


# ---- shapes a reviewer's own questions found, that no kind above drew (2026-12-27) ---------

FOUND_KINDS = ("codes", "labels", "beside", "stock", "filled")
HELD_CODES = ["p1", "p2", "p8", "p9"]


def _of_unknown_codes(c: Chooser, w: World) -> None:
    """Some purchases and logins by codes that no player has, and by none."""

    def row(r: tuple) -> tuple:
        return (r[0], c.pick(["p8", "p9", None]), *r[2:]) if c.chance(0.4) else r

    for t in (PAY, LOGINS):
        w.rows[t] = [row(r) for r in w.rows[t]]
    joins = [j.model_copy(update={"inner_safe": False}) for j in w.snapshot.joins]
    w.snapshot = w.snapshot.model_copy(update={"joins": joins})


def _named_players(c: Chooser, w: World) -> None:
    """A name for each player's code, one of two players at times."""
    players = w.snapshot.table(PLAYERS)
    columns = [*players.columns, _col("nick", "string", "attribute")]
    named = players.model_copy(update={"columns": columns, "names": {"player_id": "nick"}})
    tables = [named if t.id == PLAYERS else t for t in w.snapshot.tables]
    w.snapshot = w.snapshot.model_copy(update={"tables": tables})
    w.rows[PLAYERS] = [(*r, c.pick(["ann", "bo", "cho", None])) for r in w.rows[PLAYERS]]


def _of_code(c: Chooser, table: str, column: str) -> Condition:
    op = c.pick(["=", "!=", "in", "in", "not in", "is null", "is not null"])
    value: Any = c.subset(HELD_CODES, 1, 3) if op in ("in", "not in") else c.pick(HELD_CODES)
    return Condition(table=table, column=column, op=op, value="" if "null" in op else value)


def _labelled_by(c: Chooser, table: str, *branches: LabelBranch) -> Dimension:
    labels = Labels(branches=[*branches], otherwise=c.pick([None, "나머지"]))
    return Dimension(table=table, column="", label="구분", labels=labels)


def _paid(c: Chooser) -> Measure:
    if c.chance(0.4):
        return Measure(table=PAY, aggregation="count", label="건수")
    return Measure(table=PAY, aggregation=c.pick(["sum", "max"]), column="amt", label="금액")


def found_example(c: Chooser, kind: str | None = None) -> Example:
    """`codes`: figures of two tables by the code the rows of one hold, or a label chosen by it,
    codes no player has among them (definition table across.via). `labels`: labels chosen by an
    inner code that has a name. `beside`: a month beside the whole and the month before. `stock`: a
    line on a figure of a daily state's months. `filled`: every player of an inner question of two
    tables, by the player and by time."""
    kind = kind or c.pick(FOUND_KINDS)
    w = world(c)
    asked: dict[str, Any]
    if kind == "codes":
        _of_unknown_codes(c, w)
        own = c.pick([PAY, LOGINS])
        by = Dimension(table=own, column="player_id", label="대상")
        if c.chance(0.4):
            by = _labelled_by(c, own, LabelBranch(when=_of_code(c, own, "player_id"), label="그쪽"))
        kept: list[Any] = [_of_code(c, own, "player_id")] if c.chance(0.6) else []
        if kept and c.chance(0.4):
            both = [*kept, _of_code(c, own, "player_id")]
            kept = [ConditionTree(**{c.pick(["any_of", "all_of", "none_of"]): both})]
        figures = [_paid(c), Measure(table=LOGINS, aggregation="count", label="접속")]
        asked = {
            "measures": figures if c.chance(0.5) else figures[::-1],
            "dimensions": [by] if c.chance(0.85) else [],
            "filters": kept,
        }
    elif kind == "labels":
        _named_players(c, w)
        keys = [Dimension(table=PAY, column="player_id", label="대상")]
        if c.chance(0.4):
            keys.append(Dimension(table=PAY, column="platform", label="플랫폼"))
        branches = [LabelBranch(when=_of_code(c, "over", "d0"), label="그쪽")]
        if c.chance(0.4):
            large = Condition(table="over", column="m0", op=">", value="5")
            branches.insert(c.int(0, 1), LabelBranch(when=large, label="큰 쪽"))
        again = Measure(
            table="over", column="m0", aggregation=c.pick(["sum", "avg", "max"]), label="다시"
        )
        figures = [Measure(table="over", aggregation="count", label="수"), again]
        if c.chance(0.4):
            figures.append(Measure(label="비중", derive=Derived(op="share", of=0)))
        asked = {
            "over": InnerQuery(measures=[_paid(c)], dimensions=keys),
            "measures": figures,
            "dimensions": [_labelled_by(c, "over", *branches)],
            **({"top": Top(n=1)} if c.chance(0.3) else {}),
        }
    elif kind == "beside":
        grain = c.pick(["month", "week", "day"])
        when = Dimension(table=PAY, column="paid_on", label="때", time_grain=grain)
        platform = Dimension(table=PAY, column="platform", label="플랫폼")
        keys = [when] if c.chance(0.6) else [platform, when]
        own = _paid(c)
        within = [0] if len(keys) == 2 and c.chance(0.5) else []
        whole = own.model_copy(update={"label": "전체", "overall": Overall(within=within)})
        made = Derived(op=c.pick(["previous", "change_rate", "moving_average"]), of=0)
        if made.op == "moving_average":
            made = made.model_copy(update={"periods": c.pick([2, 3])})
        start, end = c.pick(PERIODS)
        asked = {
            "measures": [own, whole, Measure(label="앞", derive=made)],
            "dimensions": keys,
            "period": Period(start=start, end=end),
        }
    elif kind == "stock":
        level = Measure(
            table=DAILY, column="level", aggregation=c.pick(["sum", "avg", "max"]), label="수준"
        )
        grain = c.pick(["month", "week"])
        keys = [
            Dimension(table=DAILY, column="player_id", label="대상"),
            Dimension(table=DAILY, column="base_dt", label="때", time_grain=grain),
        ]
        again = Measure(
            table="over", column="m0", aggregation=c.pick(["avg", "sum", "max"]), label="다시"
        )
        line = MeasureCompare(measure=0, op=c.pick([">", ">=", "<"]), value=c.pick([1, 2, 5]))
        asked = {
            "over": InnerQuery(measures=[level], dimensions=keys),
            "measures": [again],
            "dimensions": [Dimension(table="over", column="d0", label="대상")],
            "compare": [line],
        }
    else:
        keys = [Dimension(table=PLAYERS, column="player_id", label="대상")]
        if c.chance(0.5):
            grain = c.pick(["day", "week", "month"])
            when = Dimension(table=PAY, column="paid_on", label="때", time_grain=grain)
            keys.insert(c.int(0, 1), when)
        start, end = c.pick(PERIODS)
        inner = InnerQuery(
            measures=[_paid(c), Measure(table=LOGINS, aggregation="count", label="접속")],
            dimensions=keys,
            period=Period(start=start, end=end),
        )
        player = f"d{next(i for i, d in enumerate(keys) if d.table == PLAYERS)}"
        aggs = ["sum", "max", "avg"]
        asked = {
            "over": inner,
            "measures": [
                Measure(table="over", column="m0", aggregation=c.pick(aggs), label="결제"),
                Measure(table="over", column="m1", aggregation=c.pick(aggs), label="접속"),
            ],
            "dimensions": [Dimension(table="over", column=player, label="대상", fill=True)],
        }
    return Example(w, QuerySpec(answerable=True, **asked), {*w.features, f"found.{kind}"})
