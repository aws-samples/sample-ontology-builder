"""Small review-derived worlds; expected answers and alternative SQL are hand-authored.

The easy world deliberately lets each wrong answer pass. Later worlds separate it.
Fixture labels are synthetic and carry no customer data.
"""

from datetime import UTC, date, datetime

from core.analysis.interpret import Filter
from core.knowledge.definitions import threshold_pairs
from core.knowledge.model import (
    ColumnKnowledge,
    DefinitionPair,
    JoinKnowledge,
    KnowledgeSnapshot,
    MetricKnowledge,
    TableKnowledge,
)
from core.knowledge.thresholds import with_threshold_readings
from core.query.spec import (
    Condition,
    Derived,
    Dimension,
    Measure,
    MeasureCompare,
    Period,
    QuerySpec,
)

from .model import Case, Reading, World, WrongAnswer


def column(name, type_, role, **kwargs):
    return ColumnKnowledge(name=name, type=type_, role=role, **kwargs)


def table(id_, columns, **kwargs):
    database, name = id_.split(".")
    return TableKnowledge(
        id=id_,
        source_id="synthetic",
        database=database,
        name=name,
        columns=columns,
        role=kwargs.pop("role", "event"),
        **kwargs,
    )


def knowledge(tables, metrics=(), joins=()):
    return KnowledgeSnapshot(
        project_id="answer-suite",
        version=1,
        created_at=datetime(2026, 10, 1, tzinfo=UTC),
        analysis_runs=[],
        tables=list(tables),
        metrics=list(metrics),
        joins=list(joins),
        code_domains=[],
        concepts=[],
    )


def metric(
    table_, name, label, aggregation=("count"), target=None, filters=(), over=None, **kwargs
):
    return MetricKnowledge(
        id=f"{table_}.{name}",
        name=name,
        label=label,
        table=table_,
        aggregation=aggregation,
        target_column=target,
        filters=list(filters),
        time_column=None,
        divide_by=over,
        **kwargs,
    )


def read(name, *measures, **kwargs):
    return Reading(name, QuerySpec(answerable=True, measures=list(measures), **kwargs))


TRIPS = table(
    "d.trips",
    [
        column("id", "string", "identifier"),
        column("late", "bigint", "measure", label="지연", unit="minutes"),
    ],
    key_columns=["id"],
    key_verified=True,
)
ALL = metric("d.trips", "trips", "운행 건수")
LATE = metric(
    "d.trips", "late_trips", "지연 운행 건수", filters=[Filter(column="late", op=">", value="0")]
)
BASIC = knowledge([TRIPS], [ALL, LATE])
RATIO = Measure(metric=LATE.id, label="지연 비율", divide_by=ALL.id)

DEFINED = Case(
    name="defined_denominator",
    question="0분 초과 지연된 운행 비율은?",
    category="denominator",
    provenance="test_defined_rows.py: measured NULL delay must not join the implicit denominator",
    snapshot=BASIC,
    readings=(read("count_divided_by_rows", RATIO),),
    columns=("number",),
    worlds=(
        World(
            "all_positive",
            {"d.trips": [("a", 5), ("b", 9)]},
            ((1,),),
            "All readings coincide when every delay is positive and known.",
        ),
        World(
            "null_and_nonpositive",
            {"d.trips": [("a", 5), ("b", 0), ("c", -3), ("d", None)]},
            ((1 / 3,),),
            "An unknown delay changes the population; zero and early trips stay in it.",
        ),
        World(
            "empty",
            {"d.trips": []},
            ((None,),),
            "A ratio over no measured population is unknown, not zero.",
        ),
        World(
            "only_unknown",
            {"d.trips": [("a", None), ("b", None)]},
            ((None,),),
            "No observed delay means no ratio denominator.",
        ),
    ),
    gold_sql=(
        "SELECT count(*) FILTER (WHERE late > 0) * 1.0 / nullif(count(late), 0) FROM d.trips"
    ),
    wrong_answers=(
        WrongAnswer(
            "include_unknown_delays",
            "SELECT count(*) FILTER (WHERE late > 0) * 1.0 / nullif(count(*), 0) FROM d.trips",
            "Counts cancelled/unmeasured trips in the implicit population.",
        ),
        WrongAnswer(
            "filter_the_denominator",
            "SELECT count(*) * 1.0 / nullif(count(*), 0) FROM d.trips WHERE late > 0",
            "The numerator condition leaks into the denominator.",
        ),
    ),
)

EXPLICIT = Case(
    name="explicit_whole_population",
    question="전체 운행 중 0분 초과 지연된 운행 비율은?",
    category="denominator",
    provenance=(
        "test_defined_rows.py: an explicitly requested whole population includes NULL delays"
    ),
    snapshot=BASIC,
    readings=(read("explicit_all", RATIO),),
    columns=("number",),
    worlds=(
        World(
            "all_positive",
            {"d.trips": [("a", 5), ("b", 9)]},
            ((1,),),
            "An easy database cannot distinguish the denominator.",
        ),
        World(
            "unknown_trip",
            {"d.trips": [("a", 5), ("b", 0), ("c", None)]},
            ((1 / 3,),),
            "The explicitly requested whole population includes the unknown trip.",
        ),
        World(
            "only_unknown_but_in_scope",
            {"d.trips": [("a", None), ("b", None)]},
            ((0,),),
            "The explicitly whole population exists even when no delay is observed.",
        ),
    ),
    gold_sql="SELECT count(*) FILTER (WHERE late > 0) * 1.0 / nullif(count(*), 0) FROM d.trips",
    wrong_answers=(
        WrongAnswer(
            "silently_drop_unknown",
            DEFINED.gold_sql,
            "Silently narrows an explicitly whole population.",
        ),
    ),
)

THRESHOLDS = with_threshold_readings(
    knowledge(
        [TRIPS],
        [
            ALL,
            LATE.model_copy(
                update={
                    ("unknowns"): [("지연의 기준(0분 초과 또는 15분 이상 등)은 확정되지 않았다.")]
                }
            ),
        ],
    )
)
GE = Case(
    name="inclusive_threshold",
    question="15분 이상 지연된 운행 비율은?",
    category="threshold",
    provenance="test_thresholds.py: db2943084 review No 1, >= 15 must not become > 15",
    snapshot=THRESHOLDS,
    readings=(
        read("model_selected_zero", RATIO),
        read(
            "model_kept_comparison",
            RATIO.model_copy(
                update={
                    ("filters"): [
                        Condition(table=("d.trips"), column=("late"), op=(">="), value=("15"))
                    ]
                }
            ),
        ),
    ),
    columns=("number",),
    worlds=(
        World(
            "away_from_boundaries",
            {"d.trips": [("a", 20), ("b", 0)]},
            ((0.5,),),
            "Zero and fifteen readings happen to agree without intermediate or boundary values.",
        ),
        World(
            "on_and_below_threshold",
            {"d.trips": [("a", 15), ("b", 5), ("c", 0), ("d", None)]},
            ((1 / 3,),),
            "Separates inclusive, exclusive and zero-threshold interpretations.",
        ),
    ),
    gold_sql=(
        "SELECT count(*) FILTER (WHERE late >= 15) * 1.0 / nullif(count(late), 0) FROM d.trips"
    ),
    wrong_answers=(
        WrongAnswer(
            "exclusive_instead_of_inclusive",
            (
                "SELECT count(*) FILTER (WHERE late > 15) * 1.0 / "
                "nullif(count(late), 0) FROM d.trips"
            ),
            "Drops values exactly on the threshold.",
        ),
        WrongAnswer(
            ("keep_model_zero"),
            DEFINED.gold_sql,
            ("Never corrects the model-selected zero threshold."),
        ),
    ),
)

TWO_SIDES = Case(
    name="different_ratio_thresholds",
    question="15분 초과 지연된 운행 수를 0분 초과 지연된 운행 수로 나눈 비율은?",
    category="threshold",
    provenance="test_thresholds.py: 2b385c754 review No 1, preserve the denominator threshold",
    snapshot=THRESHOLDS,
    readings=(
        read(
            ("both_model_sides_at_zero"), Measure(metric=LATE.id, label=("비율"), divide_by=LATE.id)
        ),
    ),
    columns=("number",),
    worlds=(
        World(
            "only_long_delays",
            {"d.trips": [("a", 20), ("b", 30)]},
            ((1,),),
            "Every compared numerator and denominator is equal.",
        ),
        World(
            "three_populations",
            {"d.trips": [("a", 30), ("b", 5), ("c", 15), ("d", 0), ("e", None)]},
            ((1 / 3,),),
            "Long delays, all delays and all measured trips have different sizes.",
        ),
    ),
    gold_sql=(
        "SELECT count(*) FILTER (WHERE late > 15) * 1.0 / "
        "nullif(count(*) FILTER (WHERE late > 0), 0) FROM d.trips"
    ),
    wrong_answers=(
        WrongAnswer(
            "threshold_on_both_sides",
            (
                "SELECT count(*) FILTER (WHERE late > 15) * 1.0 / "
                "nullif(count(*) FILTER (WHERE late > 15), 0) FROM d.trips"
            ),
            "Uses fifteen on both sides.",
        ),
        WrongAnswer(
            "denominator_is_all_measured",
            (
                "SELECT count(*) FILTER (WHERE late > 15) * 1.0 / "
                "nullif(count(late), 0) FROM d.trips"
            ),
            "Forgets the denominator must also be late.",
        ),
    ),
)

PER_TRIP = metric(
    "d.trips", "per_trip", "운행당 평균 지연", aggregation="sum", target="late", over=ALL.id
)
AVERAGE = Case(
    name="average_over_defined_rows",
    question="운행당 평균 지연은?",
    category="denominator",
    provenance="test_per_row_average.py and test_defined_rows.py: d8ef1ae20 per-row average",
    snapshot=knowledge([TRIPS], [ALL, PER_TRIP]),
    readings=(read("published_sum_over_count", Measure(metric=PER_TRIP.id, label="평균 지연")),),
    columns=("number",),
    worlds=(
        World(
            "fully_measured",
            {"d.trips": [("a", 2), ("b", 4)]},
            ((3,),),
            "All rows have values, so both averaging populations agree.",
        ),
        World(
            "missing_measure",
            {"d.trips": [("a", 6), ("b", 0), ("c", None)]},
            ((3,),),
            "An unmeasured trip must not act as a zero delay.",
        ),
        World("empty", {"d.trips": []}, ((None,),), "No rows have no mean."),
        World(
            "only_unknown",
            {"d.trips": [("a", None), ("b", None)]},
            ((None,),),
            "Unknown measurements must not produce a zero mean.",
        ),
    ),
    gold_sql="SELECT avg(late) FROM d.trips",
    wrong_answers=(
        WrongAnswer(
            "unknown_mean_becomes_zero",
            "SELECT coalesce(avg(late), 0) FROM d.trips",
            "Invents a zero mean where no measured value exists.",
        ),
        WrongAnswer(
            "average_treats_null_as_zero",
            "SELECT sum(late) * 1.0 / nullif(count(*), 0) FROM d.trips",
            "Divides by unmeasured rows.",
        ),
    ),
)

EVENTS = table(
    "d.events",
    [
        column("id", "string", "identifier"),
        column("occurred_at", "timestamp", "time", label="발생 시각"),
    ],
    key_columns=["id"],
    key_verified=True,
)
EVENT_COUNT = metric("d.events", "events", "이벤트 수").model_copy(
    update={"time_column": "occurred_at"}
)
TIME = Case(
    name="timestamp_half_open_window",
    question="2026년 7월 16일 09:00 이상 12:00 미만의 이벤트 수는?",
    category="time_boundary",
    provenance="answer-boundary regression: preserve literal intraday bounds before compilation",
    snapshot=knowledge([EVENTS], [EVENT_COUNT]),
    readings=(
        read(
            "timestamp_conditions",
            Measure(metric=EVENT_COUNT.id, label="이벤트 수"),
            filters=[
                Condition(
                    table="d.events", column="occurred_at", op=">=", value="2026-07-16 09:00:00"
                ),
                Condition(
                    table="d.events", column="occurred_at", op="<", value="2026-07-16 12:00:00"
                ),
            ],
        ),
    ),
    columns=("number",),
    worlds=(
        World(
            "inside_only",
            {"d.events": [("a", "2026-07-16 10:00:00")]},
            ((1,),),
            "Every endpoint interpretation includes an interior row.",
        ),
        World(
            "microsecond_edges",
            {
                "d.events": [
                    ("a", "2026-07-16 08:59:59.999999"),
                    ("b", "2026-07-16 09:00:00"),
                    ("c", "2026-07-16 11:59:59.999999"),
                    ("d", "2026-07-16 12:00:00"),
                    ("e", "2026-07-16 12:00:00.000001"),
                ]
            },
            ((2,),),
            "Separates day widening and an inclusive upper endpoint.",
        ),
    ),
    gold_sql=(
        "SELECT count(*) FROM d.events WHERE occurred_at >= TIMESTAMP "
        "'2026-07-16 09:00:00' AND occurred_at < TIMESTAMP "
        "'2026-07-16 12:00:00'"
    ),
    wrong_answers=(
        WrongAnswer(
            "widen_to_calendar_day",
            "SELECT count(*) FROM d.events WHERE CAST(occurred_at AS DATE) = DATE '2026-07-16'",
            "Drops the intraday range.",
        ),
        WrongAnswer(
            "include_upper_endpoint",
            (
                "SELECT count(*) FROM d.events WHERE occurred_at >= TIMESTAMP "
                "'2026-07-16 09:00:00' AND occurred_at <= TIMESTAMP "
                "'2026-07-16 12:00:00'"
            ),
            "Includes exactly noon.",
        ),
    ),
)

PEOPLE = table(
    "h.people",
    [
        column(("person_id"), ("string"), ("identifier")),
        column(("born"), ("date"), ("time"), label=("생년월일")),
    ],
    role="dimension",
    key_columns=["person_id"],
    key_verified=True,
    grain_columns=["person_id"],
)
VISITS = table(
    "h.visits",
    [
        column("visit_id", "string", "identifier"),
        column("person_id", "string", "identifier"),
        column("started", "timestamp", "time"),
    ],
    key_columns=["visit_id"],
    key_verified=True,
)
VISIT_COUNT = metric(
    "h.visits", "visits", "방문 수", aggregation="count_distinct", target="visit_id"
).model_copy(update={"time_column": "started"})
AGE = Case(
    name="age_at_period_end",
    question="65세 이상 환자의 2025년 방문 수는?",
    category="age_reference",
    provenance="test_age_reference.py: period subjects use period-end age, not today",
    snapshot=knowledge(
        [PEOPLE, VISITS],
        [VISIT_COUNT],
        [
            JoinKnowledge(
                id="visits_people",
                child_table="h.visits",
                parent_table="h.people",
                pairs=[("person_id", "person_id")],
                cardinality="N:1",
                inner_safe=True,
            )
        ],
    ),
    readings=tuple(
        read(
            name,
            Measure(metric=VISIT_COUNT.id, label="방문 수"),
            filters=[Condition(table="h.people", column="born", op="<=", value=bound)],
            period=Period(start=date(2025, 1, 1), end=date(2025, 12, 31), quote="2025년"),
        )
        for name, bound in [
            ("model_used_today", "1961-10-23"),
            ("model_used_period_end", "1960-12-31"),
        ]
    ),
    columns=("number",),
    worlds=(
        World(
            "far_from_birthday",
            {
                "h.people": [("old", "1950-01-01"), ("young", "1990-01-01")],
                "h.visits": [("v1", "old", "2025-06-01"), ("v2", "young", "2025-06-01")],
            },
            ((1,),),
            "Both age anchors agree and each person has one visit.",
        ),
        World(
            "birthday_and_repeat_visits",
            {
                "h.people": [("edge", "1960-12-31"), ("later", "1961-01-01")],
                "h.visits": [
                    ("v1", "edge", "2025-01-01"),
                    ("v2", "edge", "2025-12-31 23:59:59"),
                    ("v3", "later", "2025-06-01"),
                    ("v4", "edge", "2026-01-01"),
                ],
            },
            ((2,),),
            "Distinguishes age anchors, people vs visits, and the year endpoint.",
        ),
    ),
    gold_sql=(
        "SELECT count(DISTINCT v.visit_id) FROM h.visits v JOIN "
        "h.people p USING(person_id) WHERE p.born <= DATE "
        "'1960-12-31' AND v.started >= TIMESTAMP '2025-01-01' AND "
        "v.started < TIMESTAMP '2026-01-01'"
    ),
    wrong_answers=(
        WrongAnswer(
            "age_as_of_today",
            (
                "SELECT count(DISTINCT v.visit_id) FROM h.visits v JOIN "
                "h.people p USING(person_id) WHERE p.born <= DATE "
                "'1961-10-23' AND v.started >= TIMESTAMP '2025-01-01' AND "
                "v.started < TIMESTAMP '2026-01-01'"
            ),
            "Uses the age when asked, not the period end.",
        ),
        WrongAnswer(
            "count_people_not_visits",
            (
                "SELECT count(DISTINCT v.person_id) FROM h.visits v JOIN "
                "h.people p USING(person_id) WHERE p.born <= DATE "
                "'1960-12-31' AND v.started >= TIMESTAMP '2025-01-01' AND "
                "v.started < TIMESTAMP '2026-01-01'"
            ),
            "Loses repeated visits by the same eligible person.",
        ),
    ),
)

CLUBS = table(
    "x.clubs",
    [column("club_id", "string", "identifier"), column("stored", "bigint", "measure")],
    role="dimension",
    key_columns=["club_id"],
    key_verified=True,
    grain_columns=["club_id"],
)
MEMBERS = table(
    "x.members",
    [column("member_id", "string", "identifier"), column("club_id", "string", "identifier")],
    key_columns=["member_id"],
    key_verified=True,
    grain_columns=["member_id"],
)
COMPARE = Case(
    name="compare_unknown_and_empty",
    question="저장된 회원 수와 실제 회원 수가 다른 클럽은?",
    category="comparison",
    provenance="test_compare_unknown.py: unknown is not zero; an absent additive group is zero",
    snapshot=knowledge(
        [CLUBS, MEMBERS],
        joins=[
            JoinKnowledge(
                id="members_clubs",
                child_table="x.members",
                parent_table="x.clubs",
                pairs=[("club_id", "club_id")],
                cardinality="N:1",
                inner_safe=True,
            )
        ],
    ),
    readings=(
        read(
            "two_measures",
            Measure(table="x.clubs", column="stored", aggregation="sum", label="저장된 수"),
            Measure(
                table=("x.members"),
                column=("member_id"),
                aggregation=("count_distinct"),
                label=("실제 수"),
            ),
            dimensions=[Dimension(table="x.clubs", column="club_id", label="클럽")],
            compare=[MeasureCompare(measure=0, op="!=", other=1)],
        ),
    ),
    columns=("text", "number", "number"),
    worlds=(
        World(
            "known_populated",
            {"x.clubs": [("a", 3)], "x.members": [("m1", "a"), ("m2", "a")]},
            (("a", 3, 2),),
            "Known values on a nonempty group hide NULL and missing-group bugs.",
        ),
        World(
            "unknown_and_empty",
            {
                "x.clubs": [("empty", 3), ("unknown", None), ("equal", 2)],
                "x.members": [("m1", "unknown"), ("m2", "equal"), ("m3", "equal")],
            },
            (("empty", 3, 0),),
            "Only the known empty group is unequal; an unknown count is incomparable.",
        ),
    ),
    gold_sql=(
        "SELECT c.club_id, c.stored, count(m.member_id) FROM x.clubs "
        "c LEFT JOIN x.members m USING(club_id) GROUP BY "
        "c.club_id,c.stored HAVING c.stored <> count(m.member_id)"
    ),
    wrong_answers=(
        WrongAnswer(
            "null_is_distinct",
            (
                "SELECT c.club_id, c.stored, count(m.member_id) FROM x.clubs "
                "c LEFT JOIN x.members m USING(club_id) GROUP BY "
                "c.club_id,c.stored HAVING c.stored IS DISTINCT FROM "
                "count(m.member_id)"
            ),
            "Calls unknown counts different from known counts.",
        ),
        WrongAnswer(
            "drop_empty_groups",
            (
                "SELECT c.club_id, c.stored, count(m.member_id) FROM x.clubs "
                "c JOIN x.members m USING(club_id) GROUP BY "
                "c.club_id,c.stored HAVING c.stored <> count(m.member_id)"
            ),
            "Drops clubs without membership rows.",
        ),
    ),
)

SIDE_TABLE = table(
    "d.sides",
    [
        column("id", "string", "identifier"),
        column("out_late", "bigint", "measure", label="출발 지연"),
        column("in_late", "bigint", "measure", label="도착 지연"),
    ],
    key_columns=["id"],
    key_verified=True,
)
side_metrics = []
for side in ("out_late", "in_late"):
    for value in ("0", "15"):
        side_metrics.append(
            metric(
                "d.sides",
                f"{side}_{value}",
                f"{side} {value}",
                filters=[Filter(column=side, op=">", value=value)],
            )
        )
    side_metrics.append(
        metric(
            "d.sides",
            f"{side}_present",
            f"{side} 기록",
            filters=[Filter(column=side, op="is not null", value="")],
        )
    )
    side_metrics.append(
        metric(
            "d.sides",
            f"{side}_rate",
            f"{side} 비율",
            filters=[Filter(column=side, op=">", value="0")],
            over=f"d.sides.{side}_present",
        )
    )
SIDE_KNOWLEDGE = knowledge([SIDE_TABLE], side_metrics)
SIDE_KNOWLEDGE.definition_pairs = [
    DefinitionPair(metrics=(a.id, b.id)) for a, b in threshold_pairs(SIDE_KNOWLEDGE)
]
SIDE_GOLD = (
    "SELECT count(*) FILTER (WHERE out_late > 0) * 1.0 / "
    "nullif(count(out_late),0) AS departure, count(*) FILTER "
    "(WHERE in_late > 0) * 1.0 / nullif(count(in_late),0) AS "
    "arrival, count(*) FILTER (WHERE out_late > 0) AS n FROM "
    "d.sides"
)
SIDES = Case(
    name="rates_count_and_difference",
    question=(
        "출발과 도착이 0분 넘게 지연된 운행 비율을 각각 비교하고, 출발 지연 운행 수와 두 비율의 차이도 알려줘"  # noqa: E501
    ),
    category="measure_identity",
    provenance=(
        "test_parallel_sides.py: 7a258b7f6 review No 1, keep count and rate slots distinct"
    ),
    snapshot=SIDE_KNOWLEDGE,
    readings=(
        read(
            "rates_count_then_difference",
            Measure(metric="d.sides.out_late_rate", label="출발 지연 비율"),
            Measure(metric="d.sides.in_late_rate", label="도착 지연 비율"),
            Measure(metric="d.sides.out_late_0", label="출발 지연 건수"),
            Measure(label="비율 차이", derive=Derived(op="difference", of=0, other=1)),
        ),
    ),
    columns=("number", "number", "number", "number"),
    worlds=(
        World(
            "single_late_trip",
            {"d.sides": [("a", 10, 10)]},
            ((1, 1, 1, 0),),
            "Count, both rates and reused populations happen to coincide.",
        ),
        World(
            "different_measured_populations",
            {"d.sides": [("a", 10, 10), ("b", None, 0), ("c", 0, None), ("d", 0, None)]},
            ((1 / 3, 0.5, 1, 1 / 3 - 0.5),),
            "The count and two independently defined populations are distinguishable.",
        ),
    ),
    gold_sql=f"WITH v AS ({SIDE_GOLD}) SELECT departure, arrival, n, departure-arrival FROM v",
    wrong_answers=(
        WrongAnswer(
            "count_replaces_rate_slot",
            f"WITH v AS ({SIDE_GOLD}) SELECT n, arrival, departure, n-arrival FROM v",
            "Coalesces the count and rate and corrupts the derived reference.",
        ),
        WrongAnswer(
            "share_one_population",
            (
                "WITH v AS (SELECT count(*) FILTER (WHERE out_late > 0) * 1.0 "
                "/ nullif(count(out_late),0) AS d, count(*) FILTER (WHERE "
                "in_late > 0) * 1.0 / nullif(count(out_late),0) AS a, "
                "count(*) FILTER (WHERE out_late > 0) AS n FROM d.sides) "
                "SELECT d,a,n,d-a FROM v"
            ),
            "Uses departure availability for the arrival rate too.",
        ),
    ),
)

CASES = (DEFINED, EXPLICIT, GE, TWO_SIDES, AVERAGE, TIME, AGE, COMPARE, SIDES)
