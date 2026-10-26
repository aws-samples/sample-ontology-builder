"""Recent year means the preceding 12 calendar months, excluding the fixed current day."""

from datetime import date, datetime, time, timedelta

from core.query.spec import Measure, RelativePeriod

from .builders import column, knowledge, metric, read, table
from .model import Case, World, WrongAnswer


def recent_year(name: str, today: date, start: date) -> Case:
    visits = table(
        "care.visits",
        [column("visit_id", "string", "identifier"), column("occurred_at", "timestamp", "time")],
        key_columns=["visit_id"],
        key_verified=True,
    )
    count = metric(visits.id, "visit_count", "진료 건수").model_copy(
        update={"time_column": "occurred_at"}
    )
    beginning = datetime.combine(start, time.min)
    end = datetime.combine(today, time.min)
    mid = beginning + (end - beginning) / 2

    def query(lower, upper, lower_op=">=", upper_op="<"):
        return (
            f"SELECT count(*) FROM care.visits WHERE occurred_at {lower_op} TIMESTAMP '{lower}' "
            f"AND occurred_at {upper_op} TIMESTAMP '{upper}'"
        )

    wrong = [
        WrongAnswer(
            "start_one_day_early",
            query(beginning - timedelta(days=1), end),
            "Widens the beginning of the year.",
        ),
        WrongAnswer(
            "drop_exact_start",
            query(beginning, end, lower_op=">"),
            "Drops the inclusive lower boundary.",
        ),
        WrongAnswer(
            "include_today",
            query(beginning, end, upper_op="<="),
            "Includes the first instant of the current day.",
        ),
        WrongAnswer(
            "drop_last_day",
            query(beginning, end - timedelta(days=1)),
            "Drops the last day of the requested window.",
        ),
    ]
    if (today - start).days != 365:
        wrong.append(
            WrongAnswer(
                "always_365_days",
                query(end - timedelta(days=365), end),
                "Treats a calendar year containing leap day as 365 days.",
            )
        )
    return Case(
        name=name,
        question="최근 1년 진료 건수는?",
        category="relative_period",
        provenance="Synthea follow-up: fixed reference day with just-inside and just-outside rows",
        snapshot=knowledge([visits], [count]),
        readings=(
            read(
                "twelve_calendar_months",
                Measure(metric=count.id, label="진료 건수"),
                period_relative=RelativePeriod(relative="last_n_months", n=12),
            ),
        ),
        worlds=(
            World(
                "interior_only",
                {visits.id: [("middle", mid)]},
                ((1,),),
                "A middle row cannot distinguish wide or narrow windows.",
            ),
            World(
                "boundary_instants",
                {
                    visits.id: [
                        ("before", beginning - timedelta(microseconds=1)),
                        ("start", beginning),
                        ("first_day", beginning + timedelta(hours=12)),
                        ("end_inside", end - timedelta(microseconds=1)),
                        ("today", end),
                        ("after", end + timedelta(hours=12)),
                    ]
                },
                ((3,),),
                "Three rows are inside; adjacent instants distinguish both boundaries.",
            ),
        ),
        gold_sql=query(beginning, end),
        wrong_answers=tuple(wrong),
        columns=("number",),
        today=today,
    )


RECENT_YEAR_CASES = (
    recent_year("recent_year_fixed_day", date(2026, 10, 26), date(2025, 10, 26)),
    recent_year("recent_year_spans_leap_day", date(2024, 3, 1), date(2023, 3, 1)),
)
