"""Plans the node types refuse before anything runs: the type checker must report every
line marked `# refused: <code>` (test_plan_types.py). Never imported, never run."""

from knoria_core.query.plan.bound import BoundTable, TimedMeasure
from knoria_core.query.plan.nodes import (
    Aggregate,
    Limit,
    Project,
    Scan,
    Sort,
    TimedAgg,
    Window,
)


def limit_over_a_project(shown: Project) -> Limit:
    return Limit(input=shown, n=5)  # refused: arg-type


def sort_by_a_list(shown: Project) -> Sort:
    return Sort(input=shown, keys=[])  # refused: arg-type


def window_over_an_aggregate(grouped: Aggregate) -> Window:
    return Window(input=grouped, op="previous")  # refused: arg-type


def scan_without_its_days(table: BoundTable) -> Scan:
    return Scan(table=table)  # refused: call-arg


def timed_measure_without_its_time(measure: TimedMeasure) -> TimedAgg:
    return TimedAgg(name="m0", measure=measure)  # refused: call-arg


def project_of_a_scan(scan: Scan) -> Project:
    return Project(input=scan, outputs=())  # refused: arg-type
