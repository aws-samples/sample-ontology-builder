"""A job can have two fees. Each of them names that one job by its entire key, so reading the
fees beside their jobs meets each fee once. What the job itself holds is met once for each of its
fees. The sums, and what the answer says may be counted twice, follow from that."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_qualifying import FEES, JOBS, ROWS, SENDS, knowledge, result, selected
from test_query_semantics import column, join, table

VISITS = "studio.visits"
AMOUNT = {"column": {"table": FEES, "column": "amount", "via": [SENDS]}}
AGE = {"column": {"table": JOBS, "column": "age"}}
# What the analysis can have found of the fees of one job.
FOUND = {
    "one each": ("1:1", True, 0),
    "one each, read the other way": ("N:1", True, 0),
    "two of a few": ("N:1", False, 1),
    "not measured": ("N:1", None, 0),
}


def world(found, *, near=False):
    known = knowledge(near=near)
    fees = next(j for j in known.joins if j.id == SENDS)
    fees.cardinality, fees.parent_unique, fees.parent_repeats = FOUND[found]
    return known


def of_jobs(expression, aggregation="sum"):
    return {
        "table": JOBS,
        "aggregation": aggregation,
        "expression": expression,
        "label": aggregation,
    }


def warned(compiled):
    return [n.params["table"] for n in compiled.notes if n.code == "join.parent_repeats"]


@pytest.mark.parametrize("near", [False, True])
@pytest.mark.parametrize("found", FOUND)
def test_two_checks_of_a_job_do_not_repeat_its_two_fees(found, near):
    c, got = result(world(found, near=near), selected(sibling=True))
    # The fees of job a are 7 and 7, and two of its checks pass.
    assert "EXISTS" in c.sql and got == [(1, 14)]


@pytest.mark.parametrize("found", FOUND)
def test_a_value_of_the_job_in_the_sum_is_added_once_only_where_it_has_one_fee(found):
    spec = selected(sibling=True)
    spec["measures"][1] = of_jobs({"left": AMOUNT, "op": "+", "right": AGE})
    c, got = result(world(found), spec)
    # Its age, 9, is added beside each of its fees: 16 for each, and again for each check.
    once = found == "one each"
    assert ("EXISTS" in c.sql) == once and got == [(1, 32 if once else 64)]
    assert warned(c) == (["fees"] if found == "two of a few" else [])


def test_the_fees_and_a_number_of_their_jobs_are_not_summed_together():
    spec = selected(sibling=True)
    spec["measures"].append(of_jobs(AGE))
    c, got = result(world("two of a few"), spec)
    assert "EXISTS" not in c.sql and got == [(1, 28, 36)] and warned(c) == ["fees"]


# Of every job, no check asked for. A figure of the fees alone counts each of them once.
OF_THE_FEES = {
    "sum": (of_jobs(AMOUNT), 464),
    "tripled": (of_jobs({"left": AMOUNT, "op": "*", "right": {"number": 3}}), 1392),
    "average": (of_jobs(AMOUNT, "avg"), 92.8),
    "median": (of_jobs(AMOUNT, "median"), 50),
    "largest": (of_jobs(AMOUNT, "max"), 300),
}
# These are the same however often a job is read.
OF_EACH_JOB = {
    "oldest": (of_jobs(AGE, "max"), 9),
    "jobs": ({"table": JOBS, "aggregation": "count_distinct", "column": "job", "label": "Jobs"}, 4),
}
# A job of two fees is counted, or has its age added, twice.
OF_THE_JOBS = {
    "rows": ({"table": JOBS, "aggregation": "count", "label": "Rows"}, 5),
    "ages": (of_jobs(AGE), 24),
    "average age": (of_jobs(AGE, "avg"), 4.8),
    "both": (of_jobs({"left": AMOUNT, "op": "+", "right": AGE}), 488),
}
FEE = {"table": FEES, "column": "channel", "label": "Channel", "via": [SENDS]}


def told(figure, *beside, **more):
    """What the figure comes to, and the tables whose repeated keys the answer warns of."""
    known = world("two of a few")
    known.table(FEES).columns.append(column("channel", "string", "code"))
    rows = {**ROWS, FEES: [(*fee, "web") for fee in ROWS[FEES]]}
    measures = [{**figure, "label": "It"}, *beside]
    c, got = result(known, {"answerable": True, "measures": measures, **more}, rows)
    return got, warned(c)


@pytest.mark.parametrize("name", [*OF_THE_FEES, *OF_EACH_JOB])
def test_no_second_count_is_said_of_figures_that_a_second_reading_leaves_alone(name):
    figure, wanted = {**OF_THE_FEES, **OF_EACH_JOB}[name]
    assert told(figure, dimensions=[FEE]) == ([("web", pytest.approx(wanted))], [])
    if name != "sum":
        assert told(figure, of_jobs(AMOUNT)) == ([(pytest.approx(wanted), 464)], [])


@pytest.mark.parametrize("name", OF_THE_JOBS)
def test_a_second_count_is_said_of_the_jobs_beside_their_fees(name):
    figure, wanted = OF_THE_JOBS[name]
    assert told(figure, of_jobs(AMOUNT)) == ([(pytest.approx(wanted), 464)], ["fees"])


def test_the_jobs_listed_by_their_fees_can_be_counted_twice():
    rows = {"table": JOBS, "aggregation": "count", "label": "Rows"}
    assert told(rows, dimensions=[FEE]) == ([("web", 5)], ["fees"])


@pytest.mark.parametrize("change", ["part of the key", "of a job's visits", "its own window"])
def test_a_fee_read_for_more_than_one_row_or_of_other_days_is_still_warned_of(change):
    known = world("two of a few")
    fees = next(j for j in known.joins if j.id == SENDS)
    amount, counted, wanted = AMOUNT, JOBS, 464
    rows = {**ROWS}
    if change == "part of the key":
        # Two sites have a job of the same name, and a fee names the job alone.
        known.table(JOBS).columns.append(column("site", "string", "identifier"))
        known.table(JOBS).key_columns = ["job", "site"]
        rows[JOBS] = [(job, age, site) for job, age in ROWS[JOBS] for site in ("east", "west")]
        wanted = 928
    elif change == "of a job's visits":
        visit = [column(n, "string", "identifier") for n in ("visit", "job")]
        known.tables.append(
            table(VISITS, visit, key_columns=["visit"], key_verified=True, role="dimension")
        )
        of = join(VISITS, JOBS, ("job", "job"))
        of.id, of.parent_unique = "of", True
        known.joins.append(of)
        amount = {"column": {**AMOUNT["column"], "via": ["of", SENDS]}}
        counted, rows[VISITS] = VISITS, [("v1", "a"), ("v2", "a"), ("v3", "b")]
        wanted = 128
    figure = {**of_jobs(amount), "table": counted}
    if change == "its own window":
        known.table(FEES).columns.append(column("booked", "date", "time"))
        known.table(JOBS).columns.append(column("opened", "date", "time"))
        rows[FEES] = [(*fee, "2025-04-02") for fee in ROWS[FEES]]
        rows[JOBS] = [(*job, "2025-04-01") for job in ROWS[JOBS]]
        booked = {"table": FEES, "column": "booked", "via": [SENDS]}
        opened = {"table": JOBS, "column": "opened"}
        soon = {"column": booked, "anchor": opened, "start_days": 0, "end_days": 7}
        figure["window"] = soon
    assert fees.parent_repeats == 1
    c, got = result(known, {"answerable": True, "measures": [figure]}, rows)
    assert got == [(wanted,)] and warned(c) == ["fees"]
