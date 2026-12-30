"""A sum keeps its join wherever one fee can have several values of what the answer reads, or
the answer reads rows in another way. Beside each such question is one that adds a fee once."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from core.knowledge.model import GeoColumns, RowIdentity, SharedAxis, TermKnowledge, TermRef
from core.query.default_filter import with_default_filters
from core.query.plan import compile_plan
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_qualifying import (
    CHECKS,
    FEES,
    JOBS,
    LIMITS,
    LINK,
    READS,
    SENDS,
    TESTS,
    TOTAL,
    result,
)
from test_plan_qualifying_groups import two_jobs
from test_query_semantics import _ran, column, join, loaded, table

TERMS, STOPS, RATES = "studio.terms", "studio.stops", "studio.rates"
BOOKED = {"table": FEES, "column": "booked"}
OPENED = {"table": JOBS, "column": "opened", "via": [LINK]}
SIGNED = {"table": CHECKS, "column": "signed", "op": "=", "value": "Y", "via": [TESTS]}
PASSED = {"table": CHECKS, "column": "level", "op": "=", "value": "ok", "via": [TESTS]}
OLD = {"table": JOBS, "column": "age", "op": ">", "value": "0"}
CHANNEL = {"table": FEES, "column": "channel", "label": "Channel"}
AMOUNT = {"metric": TOTAL.id, "label": "Amount"}
JOB_COUNT = {"table": JOBS, "aggregation": "count_distinct", "column": "job", "label": "Jobs"}


def world(**asked):
    """Job a passed two checks and job b one, all signed. The fees of a come to 12 and the one of
    b to 100, so they are 112 added once and 124 over the join. A rate is of one channel today,
    and nothing says that there is no second one."""
    known, spec, rows = two_jobs(dimensions=[], filters=[OLD, SIGNED, PASSED])
    place = [column(n, "double", "other") for n in ("lat", "lng")]
    fees = known.table(FEES)
    fees.columns, fees.geo = [*fees.columns, *place], GeoColumns(lat="lat", lng="lng")
    known.table(JOBS).columns.append(column("opened", "date", "time"))
    known.table(CHECKS).columns += [
        column("tested", "date", "time"),
        column("cost", "bigint", "measure"),
    ]
    key = {"key_verified": True, "role": "dimension"}
    known.tables += [
        table(
            TERMS,
            [column(n, "string", "identifier") for n in ("term", "job")]
            + [column(n, "date", "time") for n in ("starts", "ends")],
            key_columns=["term"],
            **key,
        ),
        table(STOPS, [column("stop", "string", "identifier"), *place], geo=fees.geo),
        table(
            RATES,
            [column(n, "string", "identifier") for n in ("rate", "kind", "title")]
            + [column("times", "bigint", "measure")],
            key_columns=["rate"],
            **key,
        ),
    ]
    for name, child, parent, *pairs in [
        ("of_job", TERMS, JOBS, ("job", "job")),
        ("back", CHECKS, JOBS, ("job", "job")),
        ("rated", FEES, RATES, ("channel", "kind")),
    ]:
        link = join(child, parent, *pairs)
        link.id, link.parent_unique = name, True
        known.joins.append(link)
    rows[JOBS] = [(*job, "2025-04-01") for job in rows[JOBS]]
    rows[CHECKS] = [(*check, "2025-04-30", 5) for check in rows[CHECKS]]
    rows[FEES] = [(*fee, 0.0, 0.0) for fee in rows[FEES]]
    rows[TERMS] = [(t, job, "2025-01-01", "2025-12-31") for t, job in ("1a", "2b")]
    rows[STOPS] = [("p", 0.0, 0.0)]
    rows[RATES] = [(f"r{i}", n, n.title(), 1) for i, n in enumerate(("web", "cash", "other"))]
    return known, {**spec, **asked}, rows


def kept(known, spec):
    """Whether the SQL is, to the letter, the one of the joins."""
    query = QuerySpec.model_validate(spec)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("core.query.plan.qualifying_rows", lambda _snapshot, bound: bound)
        joined = compile_plan(known, query).sql
    return compile_plan(known, query).sql == joined


def test_the_same_fees_are_added_once_or_with_each_check():
    known, spec, rows = world()
    assert not kept(known, spec) and result(known, spec, rows)[1] == [(112,)]
    more = {"table": FEES, "aggregation": "count", "label": "Rows"}
    spec["measures"].append(more)
    assert kept(known, spec) and result(known, spec, rows)[1] == [(124, 9)]


ELSEWHERE = {"table": TERMS, "subject": JOBS}
SOON = {"column": BOOKED, "anchor": OPENED, "start_days": 0, "end_days": 100}
SPRING = {"start": "2025-04-01", "end": "2025-05-31", "quote": "2025-04-01~2025-05-31"}
TESTED = {"table": CHECKS, "column": "tested", "via": [LINK, TESTS]}
OF_CHECKS = {**PASSED, "via": [LINK, TESTS]}
TIMES = {"table": RATES, "column": "times", "via": ["rated"]}
RATED = {**TIMES, "op": "=", "value": "1"}
MORE = {
    "expression": {"column": {"table": FEES, "column": "amount"}},
    "op": ">",
    "other": {"column": TIMES},
}
EVERY_JOB = {"table": JOBS, "column": "job", "label": "Job", "via": [LINK], "fill": True}
AMOUNTS = {"aggregation": "sum", "column": "amount"}
COST = {"column": {"table": CHECKS, "column": "cost", "via": [LINK, TESTS]}}
WAITED = {"start": {"table": JOBS, "column": "opened"}, "end": BOOKED}


@pytest.mark.parametrize(
    "asked",
    [
        {"rows_in": [ELSEWHERE]},
        {"windows": [SOON]},
        {"during": {"column": BOOKED, "table": TERMS, "start": "starts", "end": "ends"}},
        {"near": [{"table": FEES, "target": STOPS, "within_m": 10}]},
        {"period": {**SPRING, "column": TESTED}},
        {"filters": [OLD, SIGNED, RATED]},
        {"filters": [OLD, SIGNED, {"compared": MORE}]},
        {"dimensions": [EVERY_JOB]},
    ],
    ids=["rows_in", "windows", "during", "near", "period", "rated", "compared", "every_job"],
)
def test_a_question_keeps_its_join(asked):
    assert kept(*world(**asked)[:2])


@pytest.mark.parametrize(
    "figure",
    [
        {**AMOUNTS, "rows_in": [ELSEWHERE]},
        {**AMOUNTS, "window": SOON},
        {**AMOUNTS, "filters": [OF_CHECKS]},
        {"aggregation": "max", "between": WAITED},
        {"aggregation": "max", "gap": {"by": "booked", "per": "job_ref"}},
        {"aggregation": "max", "expression": COST},
    ],
    ids=["rows_in", "window", "filters", "between", "gap", "of_the_check"],
)
def test_a_figure_keeps_the_join_for_the_sum_beside_it(figure):
    known, spec, _ = world()
    spec["measures"].append({"table": FEES, "label": "Beside", **figure})
    assert kept(known, spec)


@pytest.mark.parametrize("aggregation", ["count_distinct", "min", "max"])
def test_what_a_repeat_does_not_change_is_left_as_it_is_without_a_sum(aggregation):
    amounts = {**AMOUNTS, "table": FEES, "aggregation": aggregation, "label": "Amounts"}
    known, spec, _ = world(measures=[amounts])
    assert kept(known, spec)


def related(known, name, child, parent, *pairs):
    link = join(child, parent, *pairs)
    link.id, link.cardinality, link.parent_unique = name, "1:1", True
    known.joins.append(link)


@pytest.mark.parametrize(
    "other", [(JOBS, "age", []), (LIMITS, "hi", [TESTS, READS])], ids=["its job", "its level"]
)
def test_a_check_compared_with_another_table_keeps_the_join(other):
    cost = {"column": {"table": CHECKS, "column": "cost", "via": [TESTS]}}
    dearer = {"column": dict(zip(("table", "column", "via"), other, strict=True))}
    compared = {"compared": {"expression": cost, "op": "<", "other": dearer}}
    assert kept(*world(filters=[OLD, SIGNED, PASSED, compared])[:2])


def test_a_name_beside_a_group_has_to_be_reached_by_a_key():
    known, spec, rows = world(dimensions=[CHANNEL])
    known.table(RATES).names = {"kind": "title"}
    assert kept(known, spec)
    known.table(RATES).key_columns = ["kind"]
    groups = result(known, spec, rows)[1]
    assert not kept(known, spec)
    assert ("web", "Web", 14) in groups and ("other", "Other", 100) in groups


def test_a_label_chosen_by_the_check_keeps_the_join():
    web = {"table": FEES, "column": "channel", "op": "=", "value": "web"}
    branches = [{"when": web, "label": "Online"}, {"when": OF_CHECKS, "label": "Passed"}]
    by = {"table": FEES, "column": "", "label": "Kind", "labels": {"branches": branches}}
    assert kept(*world(dimensions=[by])[:2])


def test_a_substitute_for_the_job_a_check_is_of_keeps_the_join():
    known, spec, _ = world()
    known.table(JOBS).columns.append(column("alias", "string", "identifier"))
    known.table(JOBS).row_identities = [RowIdentity(column="job", marker="a", instead="alias")]
    assert kept(known, spec)


def test_a_breakdown_two_tables_share_by_their_values_adds_a_fee_once():
    known, spec, rows = world(measures=[AMOUNT, JOB_COUNT], dimensions=[CHANNEL])
    known.joins = [j for j in known.joins if j.id != SENDS]
    known.table(JOBS).columns.append(column("source", "string", "code"))
    rows[JOBS] = [(*job, {"a": "web", "b": "other"}.get(job[0])) for job in rows[JOBS]]
    alike = {"other_table": JOBS, "other_column": "source", "shared": 2, "overlap": 1.0}
    known.shared_axes = [SharedAxis(id="alike", table=FEES, column="channel", **alike)]
    c, groups = result(known, spec, rows)
    assert not kept(known, spec) and "across.axis" in {n.code for n in c.notes}
    assert set(groups) == {("web", 14, 1), ("other", 100, 1), ("cash", None, 0), (None, -2, 0)}


def test_a_default_condition_each_table_holds_on_its_own_adds_a_fee_once():
    known, spec, rows = world(measures=[AMOUNT, JOB_COUNT])
    for name, there in ((FEES, "f1 f3 f4 f5"), (JOBS, "a c")):
        known.table(name).columns.append(column("region", "string", "code"))
        rows[name] = [(*r, "KR" if r[0] in there.split() else "JP") for r in rows[name]]
    known.terms = [
        TermKnowledge(
            term="ours",
            meaning="the region of the person asking",
            refers=[TermRef(table=t, column="region", values=["KR"]) for t in (FEES, JOBS)],
            default_filter=True,
            source="test",
            added_by="tester",
            added_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    ]
    asked = with_default_filters(known, QuerySpec.model_validate(spec), "How much are the fees?")
    c = compile_plan(known, asked)
    assert c.bound.shares and "EXISTS" in c.sql
    with loaded(known, rows) as db:
        # f1, f3, f4 and f5 for both jobs that passed, and job a.
        assert _ran(db, c.sql) == [(105, 1)]


def of_jobs(*columns, op="+"):
    """A sum over the jobs of what each names elsewhere: (table, column, path), added together."""
    numbers = [{"column": {"table": t, "column": c, "via": via}} for t, c, via in columns]
    number = (
        numbers[0] if len(numbers) == 1 else {"left": numbers[0], "op": op, "right": numbers[1]}
    )
    return {"table": JOBS, "aggregation": "sum", "expression": number, "label": "Sum"}


FEE_OF_JOB = (FEES, "amount", [SENDS])


@pytest.mark.parametrize("together", [False, True])
def test_the_sums_of_two_tables_a_job_names_keep_the_join(together):
    """A job's fees are read once for each of its prices, and its prices once for each fee."""
    known, spec, _ = world(measures=[of_jobs(FEE_OF_JOB)])
    assert not kept(known, spec)
    known.table(TERMS).columns.append(column("price", "bigint", "measure"))
    related(known, "holds", JOBS, TERMS, ("job", "job"))
    price = (TERMS, "price", ["holds"])
    sums = [of_jobs(FEE_OF_JOB, price)] if together else [of_jobs(FEE_OF_JOB), of_jobs(price)]
    assert kept(known, {**spec, "measures": sums})


def test_a_fee_named_by_another_column_of_the_job_than_its_key_keeps_the_join():
    known, spec, _ = world(measures=[of_jobs(FEE_OF_JOB)])
    known.table(JOBS).columns.append(column("code", "string", "identifier"))
    next(j for j in known.joins if j.id == SENDS).pairs = [("code", "job_ref")]
    assert kept(known, spec)


def test_what_a_fee_is_multiplied_by_has_to_be_reached_by_a_key():
    rate = (RATES, "times", [SENDS, "rated"])
    known, spec, rows = world(measures=[of_jobs(FEE_OF_JOB, rate, op="*")])
    assert kept(known, spec)
    known.table(RATES).key_columns = ["kind"]
    # The fee of no channel has no rate.
    assert not kept(known, spec) and result(known, spec, rows)[1] == [(114,)]


@pytest.mark.parametrize("named", [2, 1, 0])
def test_a_fee_with_checks_of_its_own_is_added_once_by_those(named):
    """The question names the checks of a job, in all of its conditions or in some. A fee has
    checks of its own by another relationship, which its part of the answer reads, and says."""
    asked = [SIGNED, PASSED]
    filters = [c if i < named else {**c, "via": []} for i, c in enumerate(asked)]
    known, spec, rows = world(measures=[JOB_COUNT, AMOUNT], filters=filters)
    known.table(CHECKS).columns.append(column("fee_ref", "string", "identifier"))
    related(known, "vouches", FEES, CHECKS, ("fee", "fee_ref"))
    rows[CHECKS] = [(*check, "f1") for check in rows[CHECKS]]
    c, got = result(known, spec, rows)
    # Four of the checks that name f1 pass. It is of 7.
    assert not kept(known, spec) and got == [(3, 7)]
    said = {n.params["subject"] for n in c.notes if n.code == "membership.has"}
    assert said == {"jobs", "fees"}


def test_a_level_a_fee_has_itself_is_read_beside_the_checks_of_its_job():
    """The question names the level of a job's checks. A fee that has a level of its own is asked
    of that, and of its job's checks only whether one is signed."""
    level = {"table": LIMITS, "column": "lo", "op": "<=", "value": "1", "via": [TESTS, READS]}
    known, spec, rows = world(measures=[JOB_COUNT, AMOUNT], filters=[SIGNED, level])
    known.joins = [j for j in known.joins if j.id != SENDS]
    known.table(FEES).columns.append(column("level", "string", "identifier"))
    related(known, "graded", FEES, LIMITS, ("level", "level"))
    rows[FEES] = [(*fee, "weak" if fee[0] == "f1" else "ok") for fee in rows[FEES]]
    # The lowest of "ok" is 1 and of "weak" 2: of 7, 7, -2 and 100, all but the first fee.
    assert not kept(known, spec) and result(known, spec, rows)[1] == [(3, 105)]


@pytest.mark.parametrize("asked_as", ["a test", "a condition"])
def test_the_table_of_the_fees_can_be_asked_of_by_a_relationship_of_its_own(asked_as):
    """Which fees qualify a job is one thing, and which are added for it is another."""
    known, spec, rows = world(measures=[JOB_COUNT, of_jobs(FEE_OF_JOB)])
    large = {"table": FEES, "column": "amount", "op": ">", "value": "5"}
    known.table(FEES).columns.append(column("payer", "string", "identifier"))
    known.table(JOBS).columns.append(column("first", "string", "identifier"))
    rows[FEES] = [(*fee, "b" if fee[1] == "a" else "a") for fee in rows[FEES]]
    rows[JOBS] = [(*job, {"a": "f1", "b": "f3"}.get(job[0])) for job in rows[JOBS]]
    if asked_as == "a test":
        related(known, "pays", JOBS, FEES, ("job", "payer"))
        spec["filters"] = [OLD, {**large, "via": ["pays"]}]
        wanted = (2, 112)  # b pays two fees over 5 and a pays one
    else:
        related(known, "starts_with", JOBS, FEES, ("first", "fee"))
        spec["filters"].append({**large, "via": ["starts_with"]})
        wanted = (1, 12)  # the first fee of b is -2
    assert not kept(known, spec) and result(known, spec, rows)[1] == [wanted]
