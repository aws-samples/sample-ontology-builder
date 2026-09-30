"""Plans the node types refuse before anything runs: the type checker must report every
line marked `# refused: <code>` (test_plan_types.py). Never imported, never run."""

from datetime import date

from knoria_core.query.plan.bound import BoundTable, TimedMeasure
from knoria_core.query.plan.nodes import (
    Aggregate,
    Combine,
    Derive,
    Limit,
    Project,
    Scan,
    Sort,
    TimedAgg,
    TimeSpine,
    Trim,
    Window,
)


def limit_over_a_project(shown: Project) -> Limit:
    return Limit(input=shown, n=5)  # refused: arg-type


def sort_by_a_list(shown: Project) -> Sort:
    return Sort(input=shown, keys=[])  # refused: arg-type


def window_over_an_aggregate(grouped: Aggregate) -> Window:
    return Window(input=grouped, figures=())  # refused: arg-type


def window_over_the_figures_of_a_calendar_s_rows(derived: Derive) -> Window:
    return Window(input=derived, figures=())  # refused: arg-type


def calendar_of_an_aggregate(grouped: Aggregate) -> TimeSpine:
    return TimeSpine(
        input=grouped,  # refused: arg-type
        axis="d0",
        grain="month",
        start=None,
        end=None,
        groups=(),
        figures=(),
    )


def trim_of_a_part(shown: Project, day: date) -> Trim:
    return Trim(input=shown, start=day)  # refused: arg-type


def combine_of_a_calendar(spine: TimeSpine) -> Combine:
    return Combine(parts=(spine,))  # refused: arg-type


def derived_of_an_aggregate(grouped: Aggregate) -> Derive:
    return Derive(input=grouped, figures=())  # refused: arg-type


def scan_without_its_days(table: BoundTable) -> Scan:
    return Scan(table=table)  # refused: call-arg


def timed_measure_without_its_time(measure: TimedMeasure) -> TimedAgg:
    return TimedAgg(name="m0", measure=measure)  # refused: call-arg


def project_of_a_scan(scan: Scan) -> Project:
    return Project(input=scan, outputs=())  # refused: arg-type
