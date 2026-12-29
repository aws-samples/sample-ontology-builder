"""Eligibility belongs to each fee, whether the fees are summed together or in any breakdown."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.knowledge.model import CodeDomain, RowIdentity
from core.query.firewall import DataScope, Refused, guard_sql, source_columns, visible
from core.query.plan import PlanRefusal, compile_plan
from core.query.row_scope import RowScope, restricted_sql, restrictions
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_plan_qualifying import (
    CHECKS,
    FEES,
    JOBS,
    LIMITS,
    LINK,
    ROWS,
    SENDS,
    TESTS,
    knowledge,
    result,
    selected,
)
from test_query_semantics import _ran, column, join, loaded, run


def grouped(*, by_month=False, near=False):
    known = knowledge(near=near)
    known.table(FEES).columns.extend(
        [column("channel", "string", "code"), column("booked", "date", "time")]
    )
    fees = [
        ("f1", "a", 7, "web", "2025-04-30"),
        ("f2", "a", 7, "web", "2025-04-30"),
        ("f3", "a", -2, None, "2025-06-01"),
        ("f4", "a", None, "cash", "2025-07-05"),
        ("f5", "b", 100, "other", "2025-05-01"),
    ]
    spec = selected()
    spec["measures"] = spec["measures"][1:]
    dim = {"table": FEES, "column": "channel", "label": "Group"}
    if by_month:
        dim.update(column="booked", time_grain="month")
    spec["dimensions"] = [dim]
    return known, spec, {**ROWS, FEES: fees}


def two_jobs(**asked):
    """Two checks qualify job a and one qualifies b, so a repeated check changes a's part alone.
    The fees come to 112: 12 for a, 100 for b."""
    known, spec, rows = grouped()
    checks = [("s", "b", "ok", "Y") if c[0] == "s" else c for c in ROWS[CHECKS]]
    return known, {**spec, **asked}, {**rows, CHECKS: checks}


def answer(known, spec, rows):
    return run(known, QuerySpec.model_validate(spec), rows)


@pytest.mark.parametrize("near", [False, True])
@pytest.mark.parametrize("by_month", [False, True])
def test_a_breakdown_of_the_fees_matches_the_total(near, by_month):
    known, spec, rows = grouped(by_month=by_month, near=near)
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql
    wanted = {date(2025, month, 1): value for month, value in [(4, 14), (6, -2), (7, None)]}
    if not by_month:
        wanted = {"web": 14, None: -2, "cash": None}
    assert len(groups) == len(wanted) and dict(groups) == wanted
    total = sum(amount for _, amount in groups if amount is not None)
    assert result(known, dict(spec, dimensions=[]), rows)[1] == [(total,)]
    assert result(known, spec, {**rows, CHECKS: []})[1] == []


@pytest.mark.parametrize(
    "allowed,expected", [("x", {"web": 14, None: -2, "cash": None}), ("s", {})]
)
def test_only_readable_inspections_can_qualify_a_fee_in_a_group(allowed, expected):
    known, spec, rows = grouped()
    known.joins.pop()
    scope = DataScope(rows=(RowScope(values=frozenset({allowed}), table=CHECKS, column="check"),))
    sql = compile_plan(visible(known, scope), QuerySpec.model_validate(spec)).sql
    held, fenced = restrictions(known, scope.rows)
    assert "EXISTS" in sql and not fenced
    restricted = restricted_sql(sql, {t.id: (t.database, t.name) for t in known.tables}, held)
    with loaded(known, rows) as db:
        assert dict(_ran(db, restricted)) == expected


@pytest.mark.parametrize("column_id", [f"{FEES}.channel", f"{CHECKS}.job", f"{LIMITS}.lo"])
def test_both_group_and_qualifying_columns_must_be_readable(column_id):
    known, spec, _ = grouped()
    scope = DataScope(denied_columns=frozenset({column_id}))
    query = QuerySpec.model_validate(spec)
    with pytest.raises(PlanRefusal):
        compile_plan(visible(known, scope), query)
    with pytest.raises(Refused):
        guard_sql(compile_plan(known, query).sql, source_columns(known), scope)


@pytest.mark.parametrize("near", [False, True])
@pytest.mark.parametrize("kind", ["date", "timestamp"])
@pytest.mark.parametrize(
    "unit, wanted",
    [
        ("year", {"2025-01-01": 112}),
        ("month", {"2025-04-01": 14, "2025-05-01": 100, "2025-06-01": -2, "2025-07-01": None}),
        ("week", {"2025-04-28": 114, "2025-05-26": -2, "2025-06-30": None}),
        ("day", {"2025-04-30": 14, "2025-05-01": 100, "2025-06-01": -2, "2025-07-05": None}),
    ],
)
def test_every_calendar_unit_adds_up_to_the_same_total(unit, wanted, kind, near):
    known, spec, rows = two_jobs()
    checked = next(j for j in known.joins if j.id == TESTS)
    if near:
        checked.cardinality, checked.parent_unique, checked.parent_repeats = "N:1", False, 1
    known.table(FEES).columns[-1].type = kind
    if kind == "timestamp":
        rows[FEES] = [(*f[:-1], f"{f[-1]} 23:59:59") for f in rows[FEES]]
    spec["dimensions"][0].update(column="booked", time_grain=unit)
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql and "join.parent_repeats" not in {n.code for n in c.notes}
    assert {str(day): amount for day, amount in groups} == wanted
    assert sum(v for v in wanted.values() if v is not None) == 112


def test_two_breakdowns_together_still_add_up_to_the_total():
    known, spec, rows = two_jobs()
    month = {"table": FEES, "column": "booked", "time_grain": "month", "label": "Month"}
    spec["dimensions"].append(month)
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql
    assert sorted((str(name), at.month, amount) for name, at, amount in groups) == [
        ("None", 6, -2),
        ("cash", 7, None),
        ("other", 5, 100),
        ("web", 4, 14),
    ]


def test_a_month_with_no_fee_is_filled_and_the_others_are_not_repeated():
    known, spec, rows = grouped(by_month=True)
    spec["dimensions"][0]["fill"] = True
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql
    assert {at.month: amount for at, amount in groups} == {4: 14, 5: 0, 6: -2, 7: None}


def test_a_metric_of_another_date_keeps_the_months_of_its_own():
    known, spec, rows = two_jobs()
    known.table(FEES).columns.append(column("paid", "date", "time"))
    known.metrics[0] = known.metrics[0].model_copy(update={"time_column": "paid"})
    paid = ["2025-01-31", "2025-02-01", "2025-02-28", None, "2025-02-10"]
    rows[FEES] = [(*fee, day) for fee, day in zip(rows[FEES], paid, strict=True)]
    spec["dimensions"][0].update(column="booked", time_grain="month")
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql
    assert {at and at.month: amount for at, amount in groups} == {1: 7, 2: 105, None: None}


@pytest.mark.parametrize("change", ["parent", "parent_year", "beside", "codes", "bins", "labels"])
def test_a_group_the_fee_reaches_by_a_key_holds_it_once(change):
    known, spec, rows = two_jobs()
    dim, jobs = spec["dimensions"][0], known.table(JOBS)
    wanted = {"web": 14, None: -2, "cash": None, "other": 100}
    if change == "parent":
        dim.update(table=JOBS, column="age")
        wanted = {9: 12, 4: 100}
    elif change == "parent_year":
        dim.update(table=JOBS, column="opened", time_grain="year")
        jobs.columns.append(column("opened", "date", "time"))
        days = ["2024-12-31", "2025-01-01", None, None]
        rows[JOBS] = [(*job, day) for job, day in zip(rows[JOBS], days, strict=True)]
        wanted = {date(2024, 1, 1): 12, date(2025, 1, 1): 100}
    elif change == "beside":
        dim.update(column="job_ref")
        jobs.columns.append(column("description", "string", "other"))
        jobs.names["job"] = "description"
        rows[JOBS] = [(*job, f"job {job[0]}") for job in rows[JOBS]]
        wanted = {("a", "job a"): 12, ("b", "job b"): 100}
    elif change == "codes":
        known.table(FEES).columns[-2].code_domain = "book"
        known.code_domains.append(
            CodeDomain(id="book", table=LIMITS, code_column="level", label_column=None)
        )
    elif change == "bins":
        dim.update(column="amount", bins=[1, 12])
        wanted = {"1~12": 14, "< 1": -2, "≥ 12": 100, None: None}
    else:
        web = {"table": FEES, "column": "channel", "op": "=", "value": "web"}
        old = {"table": JOBS, "column": "age", "op": ">", "value": "5"}
        branches = [{"when": web, "label": "Online"}, {"when": old, "label": "Older"}]
        dim.update(column="", labels={"branches": branches})
        wanted = {"Online": 14, "Older": -2, None: 100}
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql
    assert {g[0] if len(g) == 1 else g: amount for *g, amount in map(_keyed, groups)} == wanted


def _keyed(row):
    *names, amount = row
    return (names[0], amount) if len(names) == 1 else (tuple(names), amount)


def test_a_share_is_of_fees_counted_once():
    known, spec, rows = two_jobs()
    spec["measures"].append({"label": "Share", "derive": {"op": "share", "of": 0}})
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql
    shares = {name: share for name, _, share in groups}
    assert shares.pop("cash") is None
    assert shares == pytest.approx({"web": 14 / 112, None: -2 / 112, "other": 100 / 112})


def test_a_running_total_ends_at_the_total():
    known, spec, rows = two_jobs()
    spec["dimensions"][0].update(column="booked", time_grain="month")
    spec["measures"].append({"label": "So far", "derive": {"op": "running_total", "of": 0}})
    c, months = result(known, spec, rows)
    assert "EXISTS" in c.sql
    assert [so_far for *_, so_far in months] == [14, 114, 112, 112]


def test_a_condition_on_the_total_reads_the_fees_once():
    # Repeated for job a's two checks the web fees come to 28, past the threshold.
    known, spec, rows = two_jobs(compare=[{"measure": 0, "op": ">", "value": 20}])
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" in c.sql
    assert answer(known, spec, rows) == [("other", 100)]


@pytest.mark.parametrize("lowest, wanted", [(False, ["f5", "f2", "f1"]), (True, ["f3", "f1"])])
def test_ranking_individual_fees_by_key_ranks_their_own_amounts(lowest, wanted):
    known, spec, rows = two_jobs()
    spec["dimensions"][0]["column"] = "fee"
    spec["top"] = {"n": len(wanted), "lowest": lowest}
    c, fees = result(known, spec, rows)
    amounts = {"f1": 7, "f2": 7, "f3": -2, "f5": 100}
    assert "EXISTS" in c.sql and fees == [(fee, amounts[fee]) for fee in wanted]


def test_the_first_fees_of_each_channel_are_ranked_by_their_own_amounts():
    known, spec, rows = two_jobs(top_per_group={"dimension": 0, "n": 1})
    rows[FEES] += [("f6", "b", 9, "web", "2025-05-02")]
    spec["dimensions"].append({"table": FEES, "column": "fee", "label": "Fee"})
    c, fees = result(known, spec, rows)
    # Twice 7 would put a fee of job a before the 9 of job b.
    assert "EXISTS" in c.sql and ("web", "f6", 9) in fees
    assert {channel for channel, *_ in fees} == {"web", None, "cash", "other"}


@pytest.mark.parametrize("by_month", [False, True])
def test_a_period_keeps_each_fee_of_its_days_once(by_month):
    known, spec, rows = two_jobs()
    if by_month:
        spec["dimensions"][0].update(column="booked", time_grain="month")
    booked = {"table": FEES, "column": "booked"}
    days = {"start": "2025-04-01", "end": "2025-05-31", "quote": "2025-04-01~2025-05-31"}
    spec["period"] = {**days, "column": booked}
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql
    wanted = (
        {date(2025, 4, 1): 14, date(2025, 5, 1): 100} if by_month else {"web": 14, "other": 100}
    )
    assert dict(groups) == wanted
    # A check has no date here, so no day of the period could keep it or leave it out.
    assert "rows_in.undated" in {n.code for n in c.notes}


@pytest.mark.parametrize("named", ["fee", "check", "both", "figure"])
def test_days_said_of_the_fee_or_of_the_check_apply_where_they_are_said(named):
    """Both tables record what happened, each on its own date. Days said of the fees alone leave
    the checks of every day, as the relationship reads them."""
    known, spec, rows = two_jobs()
    for name in (FEES, CHECKS):
        known.table(name).role = "event"
    known.table(CHECKS).columns.append(column("tested", "date", "time"))
    tested = {"x": "2025-03-01", "y": "2025-03-09", "s": "2025-02-01"}
    rows[CHECKS] = [(*check, tested.get(check[0])) for check in rows[CHECKS]]
    booked = {"table": FEES, "column": "booked", "op": "<=", "value": "2025-05-31"}
    march = {"table": CHECKS, "column": "tested", "op": ">=", "value": "2025-03-01", "via": [TESTS]}
    wanted = {"web": 14, "other": 100}
    if named in ("fee", "both"):
        spec["filters"].append(booked)
    if named in ("check", "both"):
        spec["filters"].append(march)
        wanted = {"web": 14} if named == "both" else {"web": 14, None: -2, "cash": None}
    if named == "figure":
        spec["measures"][0]["filters"] = [booked]
        wanted = {"web": 14, "other": 100, None: 0, "cash": 0}
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql and dict(groups) == wanted


def test_undated_checks_and_dated_ones_say_how_they_were_read_in_a_period():
    known, spec, _ = two_jobs()
    days = {"start": "2025-04-01", "end": "2025-05-31", "quote": "2025-04-01~2025-05-31"}
    spec["period"] = {**days, "column": {"table": FEES, "column": "booked"}}
    known.table(CHECKS).columns.append(column("tested", "date", "time"))
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" in c.sql and "rows_in.ever" in {n.code for n in c.notes}


def test_a_substitute_identity_keeps_its_join():
    known, spec, _ = grouped()
    spec["dimensions"][0].update(column="job_ref")
    known.table(FEES).row_identities = [RowIdentity(column="job_ref", marker="a", instead="fee")]
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" not in c.sql


def test_grouped_joined_rows_still_count_the_matches():
    known, spec, rows = grouped()
    spec["measures"].append({"table": FEES, "aggregation": "count", "label": "Rows"})
    c, groups = result(known, spec, rows)
    assert "EXISTS" not in c.sql
    assert ("web", 28, 4) in groups


def test_an_average_beside_the_sum_leaves_both_to_the_join():
    known, spec, _ = two_jobs()
    spec["measures"].append(
        {"table": FEES, "aggregation": "avg", "column": "amount", "label": "Average"}
    )
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" not in c.sql


def test_an_undated_fee_keeps_its_own_month_group():
    known, spec, rows = grouped(by_month=True)
    known.metrics[0] = known.metrics[0].model_copy(update={"time_column": "booked"})
    rows[FEES].append(("f6", "a", 4, "web", None))
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql
    assert len(groups) == 4 and (None, 4) in groups


@pytest.mark.parametrize("sibling", [True, False])
def test_a_sum_and_a_count_of_different_records_are_grouped_by_the_job_they_share(sibling):
    known, _, rows = two_jobs()
    spec = selected(sibling=sibling)
    spec["dimensions"] = [{"table": JOBS, "column": "age", "label": "Age"}]
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql and ' JOIN "studio"."checks"' not in c.sql
    assert sorted(groups) == [(4, 1, 100), (9, 1, 12)]


def test_what_repeating_a_fee_does_not_change_can_stand_beside_its_sum():
    known, spec, rows = grouped()
    more = {"table": FEES, "column": "fee", "aggregation": "count_distinct", "label": "Fees"}
    most = {"table": FEES, "column": "amount", "aggregation": "max", "label": "Most"}
    least = {"table": FEES, "column": "amount", "aggregation": "min", "label": "Least"}
    spec["measures"] += [more, most, least]
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql
    assert len(groups) == 3
    assert set(groups) == {
        ("web", 14, 2, 7, 7),
        (None, -2, 1, -2, -2),
        ("cash", None, 1, None, None),
    }


def test_a_channel_reached_through_the_job_can_differ_from_the_channel_on_the_fee():
    known, spec, rows = grouped()
    spec["dimensions"][0]["via"] = [LINK, SENDS]
    c, groups = result(known, spec, rows)
    # The job has two matching checks and two web fees, one cash fee and one unnamed.
    assert "EXISTS" not in c.sql
    assert len(groups) == 3 and dict(groups) == {"web": 48, "cash": 24, None: 24}


@pytest.mark.parametrize("by", ["level", "month"])
def test_a_breakdown_of_the_checks_counts_a_fee_for_each_of_them(by):
    known, spec, rows = grouped()
    dim = {"table": CHECKS, "column": "level", "label": "Level", "via": [LINK, TESTS]}
    if by == "month":
        known.table(CHECKS).columns.append(column("tested", "date", "time"))
        rows[CHECKS] = [(*c, f"2025-0{i}-01") for i, c in enumerate(rows[CHECKS], 1)]
        dim.update(column="tested", time_grain="month")
    spec["dimensions"] = [dim]
    c, groups = result(known, spec, rows)
    assert "EXISTS" not in c.sql
    wanted = {"ok": 24} if by == "level" else {date(2025, 1, 1): 12, date(2025, 2, 1): 12}
    assert dict(groups) == wanted


@pytest.mark.parametrize("change", ["key", "unique", "name"])
def test_a_group_of_a_job_whose_key_is_not_verified_keeps_its_join(change):
    known, spec, _ = two_jobs()
    link = next(j for j in known.joins if j.id == LINK)
    checks = next(j for j in known.joins if j.id == TESTS)
    # The fees name their own job for the test, and an office for the breakdown.
    spec["dimensions"][0].update(table=LIMITS, column="lo", via=["office"])
    known.table(FEES).columns.append(column("office", "string", "identifier"))
    office = link.model_copy(update={"id": "office", "parent_table": LIMITS})
    office.pairs = [("office", "level")]
    known.joins.append(office)
    whole = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" in whole.sql and checks.parent_unique is True
    if change == "key":
        known.table(LIMITS).key_verified = False
    elif change == "unique":
        office.parent_unique = None
    else:
        known.table(LIMITS).key_columns = ["level", "hi"]
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" not in c.sql


def test_the_part_of_a_key_that_the_relationship_sets_completes_it():
    """A code table holds several books. The relationship reads one of them, so a fee meets one
    row of it at most."""
    known, spec, rows = two_jobs()
    limits = known.table(LIMITS)
    limits.key_columns = ["level", "lo"]
    link = next(j for j in known.joins if j.id == LINK)
    book = link.model_copy(update={"id": "book", "parent_table": LIMITS})
    book.pairs, book.parent_conditions = [("channel", "level")], [("lo", "1")]
    known.joins.append(book)
    reads = next(j for j in known.joins if j.id == "reads")
    reads.parent_conditions = []
    spec["filters"] = spec["filters"][:2]
    spec["dimensions"][0].update(table=LIMITS, column="hi", via=["book"])
    rows[LIMITS] = [("web", 1, 5), ("web", 2, 6), ("other", 1, 5)]
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql and dict(groups) == {5: 114, None: -2}
    book.parent_conditions = []
    assert "EXISTS" not in compile_plan(known, QuerySpec.model_validate(spec)).sql


def test_a_breakdown_by_rows_elsewhere_keeps_its_join():
    known, spec, _ = grouped()
    back = join(CHECKS, JOBS, ("job", "job"))
    back.parent_unique = True
    known.joins.append(back)
    elsewhere = {"table": CHECKS, "subject": JOBS}
    spec["dimensions"] = [{"table": FEES, "label": "Checked", "rows_in": elsewhere}]
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert ' JOIN "studio"."checks"' in c.sql


def test_a_dated_partition_of_the_fees_keeps_its_join():
    known, spec, _ = two_jobs()
    fees = known.table(FEES)
    fees.columns.append(column("day", "date", "time", partition_key=True))
    fees.temporal_partition_keys = ["day"]
    fees.latest_partition = {"day": "2025-07-05"}
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" not in c.sql


def test_a_hidden_alternative_identifier_keeps_the_ordinary_refusal():
    known, spec, _ = grouped()
    fees = known.table(FEES)
    fees.columns.append(column("alias", "string", "identifier"))
    fees.row_identities = [RowIdentity(column="channel", marker="unknown", instead="alias")]
    seen = visible(known, DataScope(denied_columns=frozenset({f"{FEES}.alias"})))
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(seen, QuerySpec.model_validate(spec))
    assert refused.value.code == "identity.unsaid"
    assert refused.value.params == {"table_label": FEES, "column_label": "channel"}
