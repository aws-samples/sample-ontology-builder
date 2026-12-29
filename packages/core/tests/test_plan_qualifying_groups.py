"""Eligibility belongs to each fee, whether the fees are summed together or by type."""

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
    knowledge,
    result,
    selected,
)
from test_query_semantics import _ran, column, loaded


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


@pytest.mark.parametrize("change", ["parent", "beside", "codes", "placeholder", "bins", "multiple"])
def test_a_group_that_is_not_one_plain_local_key_keeps_its_join(change):
    known, spec, _ = grouped()
    dim = spec["dimensions"][0]
    if change == "parent":
        dim.update(table=JOBS, column="age")
    elif change == "beside":
        dim.update(column="job_ref")
        known.table(JOBS).columns.append(column("description", "string", "other"))
        known.table(JOBS).names["job"] = "description"
    elif change == "codes":
        known.table(FEES).columns[-2].code_domain = "book"
        known.code_domains.append(
            CodeDomain(id="book", table=LIMITS, code_column="level", label_column=None)
        )
    elif change == "placeholder":
        dim.update(column="job_ref")
        known.table(FEES).row_identities = [
            RowIdentity(column="job_ref", marker="a", instead="fee")
        ]
    elif change == "bins":
        dim.update(column="amount", bins=[1, 12])
    else:
        spec["dimensions"].append(dict(dim, column="job_ref", label="Job"))
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" not in c.sql


@pytest.mark.parametrize("change", ["fill", "other_date", "day", "timestamp"])
def test_a_calendar_or_another_date_keeps_its_existing_plan(change):
    known, spec, _ = grouped(by_month=True)
    dim = spec["dimensions"][0]
    if change == "timestamp":
        known.table(FEES).columns[-1].type = "timestamp"
    elif change == "fill":
        dim["fill"] = True
    elif change == "other_date":
        known.table(FEES).columns.append(column("paid", "date", "time"))
        known.metrics[0] = known.metrics[0].model_copy(update={"time_column": "paid"})
    else:
        dim["time_grain"] = "day"
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" not in c.sql


def test_grouped_joined_rows_still_count_the_matches():
    known, spec, rows = grouped()
    spec["measures"].append({"table": FEES, "aggregation": "count", "label": "Rows"})
    c, groups = result(known, spec, rows)
    assert "EXISTS" not in c.sql
    assert ("web", 28, 4) in groups


def test_an_undated_fee_keeps_its_own_month_group():
    known, spec, rows = grouped(by_month=True)
    known.metrics[0] = known.metrics[0].model_copy(update={"time_column": "booked"})
    rows[FEES].append(("f6", "a", 4, "web", None))
    c, groups = result(known, spec, rows)
    assert "EXISTS" in c.sql
    assert len(groups) == 4 and (None, 4) in groups


def test_a_rule_that_assigns_a_group_is_not_a_plain_column():
    known, spec, _ = grouped()
    condition = {"table": FEES, "column": "channel", "op": "=", "value": "web"}
    spec["dimensions"][0].update(
        column="", labels={"branches": [{"when": condition, "label": "Online"}]}
    )
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" not in c.sql


@pytest.mark.parametrize("sibling", [True, False])
def test_a_sum_and_count_bound_to_different_records_keep_the_original_breakdown(sibling):
    known, spec = knowledge(), selected(sibling=sibling)
    spec["dimensions"] = [{"table": JOBS, "column": "age", "label": "Age"}]
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" not in c.sql


def test_a_sum_followed_by_a_distinct_count_of_the_same_fees_keeps_the_join():
    known, spec, rows = grouped()
    spec["measures"].append(
        {"table": FEES, "aggregation": "count_distinct", "column": "fee", "label": "Fees"}
    )
    c, groups = result(known, spec, rows)
    assert "EXISTS" not in c.sql
    assert len(groups) == 3
    assert set(groups) == {("web", 28, 2), (None, -4, 1), ("cash", None, 1)}


def test_a_channel_reached_through_the_job_can_differ_from_the_channel_on_the_fee():
    known, spec, rows = grouped()
    spec["dimensions"][0]["via"] = [LINK, SENDS]
    c, groups = result(known, spec, rows)
    # The job has two matching checks and two web fees, one cash fee and one unnamed.
    assert "EXISTS" not in c.sql
    assert len(groups) == 3 and dict(groups) == {"web": 48, "cash": 24, None: 24}


def test_ranking_individual_fees_by_key_keeps_their_matching_rows():
    known, spec, rows = grouped()
    spec["dimensions"][0]["column"] = "fee"
    spec["top"] = {"n": 2}
    c, groups = result(known, spec, rows)
    assert "EXISTS" not in c.sql
    assert sorted(groups) == [("f1", 14), ("f2", 14)]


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
