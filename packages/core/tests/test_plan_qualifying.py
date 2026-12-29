"""A filter selects jobs by a qualifying inspection. A fee is still one fee even when several
inspections qualify. The joined row count and an inspection's own figures are other questions."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.analysis.interpret import Filter
from core.knowledge.model import MetricKnowledge, RowIdentity
from core.query.firewall import DataScope, Refused, guard_sql, source_columns, visible
from core.query.plan import PlanRefusal, ResolveError, compile_plan
from core.query.plan.nodes import SemiJoin, walk
from core.query.read import answer_read
from core.query.row_scope import RowScope, restricted_sql, restrictions
from core.query.spec import QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, join, loaded, snapshot, table

JOBS, FEES, CHECKS, LIMITS = ("studio." + t for t in ("jobs", "fees", "checks", "limits"))
TOTAL = MetricKnowledge(
    id="fees",
    name="fees",
    label="Fees",
    table=FEES,
    aggregation="sum",
    target_column="amount",
    time_column=None,
)
LINK, TESTS, READS, SENDS = "for_job", "tests", "reads", "sends"


def knowledge(*, pair=False, near=False):
    def keyed(t, pk, *cols):
        return table(
            t,
            [column(n, "string", "identifier") for n in pk] + list(cols),
            key_columns=list(pk),
            key_verified=True,
            role="dimension",
        )

    def edge(name, child, parent, *pairs):
        j = join(child, parent, *pairs)
        j.id = name
        j.cardinality, j.parent_unique = "1:1", True
        if name == TESTS and near:
            j.cardinality, j.parent_unique, j.parent_repeats = "N:1", False, 1
        return j

    key = ("job", "site") if pair else ("job",)
    pairs = [(k, k) for k in key]
    fees = [(f"{k}_ref", k) for k in key]
    fee_keys = [column(c, "string", "identifier") for c, _ in fees]
    to_job = [column(k, "string", "identifier") for k in key]
    return snapshot(
        [
            keyed(JOBS, key, column("age", "bigint", "measure")),
            keyed(FEES, ("fee",), *fee_keys, column("amount", "bigint", "measure")),
            keyed(
                CHECKS,
                ("check",),
                *to_job,
                column("level", "string", "identifier"),
                column("signed", "string", "code"),
            ),
            keyed(
                LIMITS,
                ("level",),
                column("lo", "bigint", "measure"),
                column("hi", "bigint", "measure"),
            ),
        ],
        [
            edge(LINK, FEES, JOBS, *fees),
            edge(TESTS, JOBS, CHECKS, *pairs),
            edge(READS, CHECKS, LIMITS, ("level", "level")),
            edge(SENDS, JOBS, FEES, *((p, c) for c, p in fees)),
        ],
        [TOTAL],
    )


ROWS = {
    JOBS: [("a", 9), ("b", 4), ("c", 2), ("d", 0)],
    FEES: [("f1", "a", 7), ("f2", "a", 7), ("f3", "b", 100), ("f4", "c", 300), ("f5", "d", 50)],
    CHECKS: [
        ("x", "a", "ok", "Y"),
        ("y", "a", "ok", "Y"),
        ("s", "b", "ok", "N"),
        ("t", "b", "weak", "Y"),
        ("u", "c", None, "Y"),
        ("v", "d", "ok", "Y"),
    ],
    LIMITS: [("ok", 1, 8), ("weak", 2, 3)],
}


def selected(*, sibling=False, pair=False):
    def number(col):
        return {"column": {"table": LIMITS, "column": col, "via": [TESTS, READS]}}

    difference = {"left": number("lo"), "op": "-", "right": number("hi")}
    score = {"applied": {"name": "abs", "of": difference}}
    total = {"metric": TOTAL.id, "label": "Total"}
    if sibling:
        amount = {"column": {"table": FEES, "column": "amount", "via": [SENDS]}}
        total = {"table": JOBS, "aggregation": "sum", "expression": amount, "label": "Total"}
    jobs = {"table": JOBS, "aggregation": "count_distinct", "column": "job", "label": "Jobs"}
    return {
        "answerable": True,
        "measures": [total] if pair else [jobs, total],
        "filters": [
            {"table": JOBS, "column": "age", "op": ">", "value": "0"},
            {"table": CHECKS, "column": "signed", "op": "=", "value": "Y", "via": [TESTS]},
            {"compared": {"expression": score, "op": ">", "value": 5}},
        ],
    }


def result(known, asked, rows=ROWS):
    c = compile_plan(known, QuerySpec.model_validate(asked))
    with loaded(known, rows) as db:
        return c, _ran(db, c.sql)


@pytest.mark.parametrize("near", [False, True])
@pytest.mark.parametrize("sibling", [False, True])
def test_the_same_check_must_pass_both_tests_and_fees_add_once_each(near, sibling):
    known = knowledge(near=near)
    c, got = result(known, selected(sibling=sibling))
    # Job a qualifies twice. Each of its two fees still contributes 7. No one check of b
    # satisfies both conditions, c has no matching level and d fails the job's own test.
    assert got == [(1, 14)]
    assert "SUM(DISTINCT" not in c.sql and "EXISTS" in c.sql
    assert any(isinstance(n, SemiJoin) and n.table.id == CHECKS for n in walk(c.plan))
    for part in c.bound.parts or (c.bound,):
        (row,) = part.rows_in
        assert row.within == "ever" and row.subject.id == JOBS
        assert tuple(j.id for j in row.mine[0].via) == (
            () if part.tables[0].id == JOBS else (LINK,)
        )
    read = answer_read(known, c.sql, c.notes)
    assert read.joins_complete and TESTS in {r.join for r in read.joins}
    assert any(f.table == CHECKS and f.column == "signed" for f in read.filters)
    assert "membership.has" in {n.code for n in c.notes}
    assert "join.parent_repeats" not in {n.code for n in c.notes}


def test_all_parts_of_the_join_key_tie_the_qualifying_rows():
    known = knowledge(pair=True)
    rows = {
        JOBS: [("a", "north", 3), ("a", "south", 3)],
        FEES: [("f1", "a", "north", 7), ("f2", "a", "south", 20)],
        CHECKS: [("x", "a", "north", "ok", "Y"), ("y", "a", "north", "ok", "Y")],
        LIMITS: ROWS[LIMITS],
    }
    c, got = result(known, selected(pair=True), rows)
    assert got == [(7,)] and "EXISTS" in c.sql


def test_a_requested_join_row_count_remains_a_count_of_matches():
    spec = selected(sibling=True)
    spec["measures"] = [{"table": JOBS, "aggregation": "count", "label": "Joined rows"}]
    c, got = result(knowledge(), spec)
    assert got == [(2,)] and "EXISTS" not in c.sql


def test_an_unusable_relation_is_still_refused():
    known = knowledge()
    known.joins[1].parent_unique = False
    with pytest.raises(ResolveError, match=r"path\.invalid"):
        compile_plan(known, QuerySpec.model_validate(selected(sibling=True)))


def test_ineligible_and_empty_rows_do_not_supply_a_fee():
    for sibling in [False, True]:
        c, none = result(knowledge(), selected(sibling=sibling), {**ROWS, CHECKS: []})
        assert "EXISTS" in c.sql and none == [(0, 0)]
        rows = {**ROWS, FEES: [("f1", "a", None), ("f2", "a", None)]}
        assert result(knowledge(), selected(sibling=sibling), rows)[1] == [(1, None)]


def test_the_joined_row_count_beside_a_sum_is_still_of_the_matches():
    spec = selected()
    spec["measures"].append({"table": JOBS, "aggregation": "count", "label": "Rows"})
    c, got = result(knowledge(), spec)
    assert "EXISTS" not in c.sql and got == [(1, 28, 2)]


def test_projecting_an_inspection_preserves_its_own_row():
    spec = selected(sibling=True)
    spec["dimensions"] = [
        {"table": CHECKS, "column": "check", "via": [TESTS], "label": "Inspection"}
    ]
    c, got = result(knowledge(), spec)
    assert "EXISTS" not in c.sql and sorted(got) == [("x", 1, 14), ("y", 1, 14)]


def test_a_check_can_be_missing_under_a_negative_or_null_condition():
    rows = {**ROWS, CHECKS: [("x", "a", "ok", "Y"), ("z", "c", None, "N")]}
    for op, value, expected in [
        ("is null", "", (1, 100)),
        ("!=", "Y", (2, 400)),
        ("not in", ["Y"], (2, 400)),
        ("not like", "Y%", (2, 400)),
    ]:
        spec = selected(sibling=True)
        own, signed, _ = spec["filters"]
        spec["filters"] = [own, dict(signed, op=op, value=value)]
        c, got = result(knowledge(), spec, rows)
        assert "EXISTS" not in c.sql and got == [expected]


@pytest.mark.parametrize("sibling", [False, True])
def test_a_present_reference_qualifies_once_even_with_several_signed_checks(sibling):
    spec = selected(sibling=sibling)
    own, signed, _ = spec["filters"]
    present = {"table": CHECKS, "column": "level", "via": [TESTS], "op": "is not null"}
    spec["filters"] = [own, signed, present]
    # Two matching checks of a, one of b, a NULL reference on c and no check of d.
    rows = {**ROWS, JOBS: [(j, 1) for j in "abcd"], CHECKS: ROWS[CHECKS][:-1]}
    c, got = result(knowledge(), spec, rows)
    assert "EXISTS" in c.sql and got == [(2, 114)]


@pytest.mark.parametrize("bounds, expected", [(["1", "1"], (1, 14)), (["1", "2"], (2, 114))])
def test_both_bounds_apply_to_the_signed_check(bounds, expected):
    spec = selected(sibling=True)
    own, signed, _ = spec["filters"]
    # For b, the check with a lower limit of 1 is unsigned. The signed one has 2.
    within = {
        "table": LIMITS,
        "column": "lo",
        "via": [TESTS, READS],
        "op": "between",
        "value": bounds,
    }
    spec["filters"] = [own, signed, within]
    c, got = result(knowledge(), spec)
    assert "EXISTS" in c.sql and got == [expected]


def test_a_disjunction_on_the_check_can_still_accept_a_missing_check():
    spec = selected(sibling=True)
    own, signed, _ = spec["filters"]
    absent = {"table": CHECKS, "column": "level", "via": [TESTS], "op": "is null"}
    spec["filters"] = [own, {"any_of": [signed, absent]}]
    rows = {**ROWS, CHECKS: [("x", "a", "ok", "Y"), ("z", "c", "ok", "N")]}
    c, got = result(knowledge(), spec, rows)
    assert "EXISTS" not in c.sql and got == [(2, 114)]


def test_a_disjunction_between_passing_the_job_and_the_check_is_left_alone():
    spec = selected(sibling=True)
    own, signed, _ = spec["filters"]
    spec["filters"] = [{"any_of": [own, signed]}]
    c, got = result(knowledge(), spec)
    assert "EXISTS" not in c.sql and got == [(4, 578)]


def test_the_conditions_can_be_a_conjunction_on_one_record():
    spec = selected()
    own, signed, score = spec["filters"]
    level = {"table": CHECKS, "column": "level", "via": [TESTS], "op": "=", "value": "ok"}
    spec["filters"] = [own, {"all_of": [signed, level]}, score]
    c, got = result(knowledge(), spec)
    assert "EXISTS" in c.sql and got == [(1, 14)]


def test_the_only_relationship_there_is_need_not_be_named():
    spec = selected()
    own, signed, _ = spec["filters"]
    spec["filters"] = [own, dict(signed, via=[])]
    c, got = result(knowledge(), spec)
    # Of a, b and c. Two checks of a are signed.
    assert "EXISTS" in c.sql and got == [(3, 414)]


def test_an_amount_read_on_the_condition_branch_counts_the_rows_it_read():
    spec = selected(sibling=True)
    number = {"table": LIMITS, "column": "hi", "via": [TESTS, READS]}
    spec["measures"][1]["expression"] = {"column": number}
    c, got = result(knowledge(), spec)
    assert "EXISTS" not in c.sql and got == [(1, 16)]


@pytest.mark.parametrize("table_id", [JOBS, FEES, CHECKS, LIMITS])
def test_missing_key_evidence_keeps_the_ordinary_read(table_id):
    known = knowledge()
    known.table(table_id).key_verified = False
    c, got = result(known, selected(sibling=True))
    assert "EXISTS" not in c.sql and got == [(1, 28)]


def test_a_lookup_on_a_verified_key_is_left_alone():
    known = knowledge()
    known.table(CHECKS).key_columns = ["job"]
    rows = {**ROWS, CHECKS: [("x", "a", "ok", "Y")]}
    c, got = result(known, selected(), rows)
    assert "EXISTS" not in c.sql and got == [(1, 14)]


def test_the_lookup_does_not_acquire_a_new_filter_from_a_separate_read():
    known = knowledge()
    known.table(CHECKS).columns.append(
        column("training", "string", "code", excludes_rows_when="Y", exclusion_scope="row")
    )
    rows = {**ROWS, CHECKS: [("x", "a", "ok", "Y", "Y")]}
    c, got = result(known, selected(), rows)
    assert "EXISTS" not in c.sql and got == [(1, 14)]


def test_original_hidden_rules_are_applied_to_the_amounts_only():
    known = knowledge()
    known.table(FEES).columns.append(
        column("withdrawn", "string", "code", excludes_rows_when="Y", exclusion_scope="row")
    )
    rows = {**ROWS, FEES: [("f1", "a", 7, "N"), ("f2", "a", 7, "Y")]}
    scope = DataScope(denied_columns=frozenset({f"{FEES}.withdrawn"}))
    c = compile_plan(visible(known, scope), QuerySpec.model_validate(selected()))
    assert guard_sql(c.checked_sql, source_columns(known), scope) == set(ROWS)
    assert "EXISTS" in c.sql and "withdrawn" in c.sql
    assert "EXISTS" in c.checked_sql and "withdrawn" not in c.checked_sql
    with loaded(known, rows) as db:
        assert _ran(db, c.sql) == [(1, 7)]


@pytest.mark.parametrize("blocked", [f"{CHECKS}.job", f"{LIMITS}.lo", f"{CHECKS}.level"])
def test_the_related_columns_must_be_available(blocked):
    known, spec = knowledge(), QuerySpec.model_validate(selected())
    scope = DataScope(denied_columns=frozenset({blocked}))
    with pytest.raises(PlanRefusal):
        compile_plan(visible(known, scope), spec)
    sql = compile_plan(known, spec).sql
    with pytest.raises(Refused):
        guard_sql(sql, source_columns(known), scope)


@pytest.mark.parametrize("allowed,total", [("x", 14), ("s", 0)])
def test_a_row_outside_a_members_access_cannot_qualify_a_job(allowed, total):
    known = knowledge()
    # Only the outbound references in this project. A cycle fences these tables out.
    known.joins.pop()
    rows = (RowScope(values=frozenset({allowed}), table=CHECKS, column="check"),)
    scope = DataScope(rows=rows)
    sql = compile_plan(visible(known, scope), QuerySpec.model_validate(selected())).sql
    locations = {t.id: (t.database, t.name) for t in known.tables}
    held, fenced = restrictions(known, rows)
    assert "EXISTS" in sql and not fenced
    guarded = restricted_sql(sql, locations, held)
    with loaded(known, ROWS) as db:
        assert _ran(db, guarded) == [(int(total > 0), total)]


def test_naming_only_the_last_step_follows_the_only_way_to_it():
    spec = selected(sibling=True)
    own, _, score = spec["filters"]
    difference = score["compared"]["expression"]["applied"]["of"]
    for side in ("left", "right"):
        difference[side]["column"]["via"] = [READS]
    spec["filters"] = [own, score]
    c, got = result(knowledge(), spec)
    assert "EXISTS" in c.sql and got == [(2, 114)]


def test_a_condition_on_the_relationship_is_preserved():
    known = knowledge()
    known.joins[1].parent_conditions = [("signed", "Y")]
    spec = selected(sibling=True)
    del spec["filters"][1]
    c, got = result(known, spec)
    assert "EXISTS" not in c.sql and got == [(1, 28)]


def test_no_measured_uniqueness_or_another_unique_key_leave_the_join_alone():
    for change in ("unmeasured", "unique"):
        known = knowledge()
        if change == "unmeasured":
            known.joins[1].parent_unique = None
        else:
            known.table(CHECKS).unique_sets = [["job"]]
        c = compile_plan(known, QuerySpec.model_validate(selected()))
        assert "EXISTS" not in c.sql


def test_a_comparison_requiring_the_job_and_the_check_cannot_move_inside():
    spec = selected(sibling=True)
    difference = spec["filters"][2]["compared"]["expression"]["applied"]["of"]
    difference["left"] = {"column": {"table": JOBS, "column": "age"}}
    c, got = result(knowledge(), spec)
    assert "EXISTS" not in c.sql and got == [(0, 0)]


def test_fees_that_each_name_one_job_need_no_count_of_the_jobs():
    spec = selected(sibling=True)
    spec["measures"] = spec["measures"][1:]
    c, got = result(knowledge(), spec)
    assert "EXISTS" in c.sql and got == [(14,)]


@pytest.mark.parametrize("day, wanted", [("2025-04-01", (1, 14)), ("2025-04-03", (0, 0))])
@pytest.mark.parametrize("table_id, via", [(JOBS, []), (CHECKS, [TESTS])])
def test_a_date_of_the_job_or_of_the_check_is_held_where_it_is_said(table_id, via, day, wanted):
    spec, known = selected(sibling=True), knowledge()
    known.table(table_id).columns.append(column("started", "date", "time"))
    rows = {**ROWS, table_id: [(*r, "2025-04-02") for r in ROWS[table_id]]}
    spec["filters"].append(
        {"table": table_id, "column": "started", "op": ">", "value": day, "via": via}
    )
    c, got = result(known, spec, rows)
    assert "EXISTS" in c.sql and got == [wanted]


def test_snapshots_stay_on_the_partition_the_join_requires():
    known = knowledge()
    checks = known.table(CHECKS)
    checks.role = "snapshot"
    checks.columns.append(column("day", "date", "time", partition_key=True))
    checks.temporal_partition_keys = ["day"]
    checks.latest_partition = {"day": "2025-03-01"}
    c = compile_plan(known, QuerySpec.model_validate(selected(sibling=True)))
    assert "EXISTS" not in c.sql and "2025-03-01" in c.sql


@pytest.mark.parametrize(
    "op,threshold,expected",
    [("<", 8, (2, 114)), ("<=", 7, (2, 114)), (">=", 7, (1, 14))],
)
def test_thresholds_on_a_signed_check(op, threshold, expected):
    spec = selected()
    spec["filters"][1].update(op="in", value=["Y"])
    spec["filters"][2]["compared"].update(op=op, value=threshold)
    c, got = result(knowledge(), spec)
    assert "EXISTS" in c.sql and got == [expected]


def test_both_columns_compared_are_on_the_matching_row():
    spec = selected()
    difference = spec["filters"][2]["compared"]["expression"]["applied"]["of"]
    spec["filters"][2] = {
        "compared": {"expression": difference["right"], "op": ">", "other": difference["left"]}
    }
    c, got = result(knowledge(), spec)
    assert "EXISTS" in c.sql and got == [(2, 114)]


def test_a_partial_subject_key_cannot_establish_which_job_passed():
    known = knowledge(pair=True)
    known.joins[1].pairs = [("job", "job")]
    c = compile_plan(known, QuerySpec.model_validate(selected(pair=True)))
    assert "EXISTS" not in c.sql


def test_a_parent_in_the_comparison_must_be_read_by_its_key():
    known = knowledge()
    known.joins[2].parent_unique = None
    c, got = result(known, selected())
    assert "EXISTS" not in c.sql and got == [(1, 28)]


def test_an_unrecognised_part_of_a_number_keeps_the_whole_test_on_the_join():
    spec = selected()
    difference = spec["filters"][2]["compared"]["expression"]["applied"]["of"]
    difference["left"] = {"applied": {"name": "ln", "of": difference["left"]}}
    c, got = result(knowledge(), spec)
    assert "EXISTS" not in c.sql and got == [(1, 28)]


@pytest.mark.parametrize("nested,expected", [(True, (1, 28)), (False, (2, 128))])
def test_an_unsupported_operand_without_a_column_still_keeps_the_comparison(nested, expected):
    spec = selected()
    compared = spec["filters"][2]["compared"]
    difference = compared["expression"]["applied"]["of"]
    log = {"applied": {"name": "ln", "of": {"number": 2}}}
    if nested:
        difference["left"] = log
    else:
        spec["filters"][2] = {
            "compared": {"expression": difference["right"], "op": ">", "other": log}
        }
    c, got = result(knowledge(), spec)
    assert "EXISTS" not in c.sql and got == [expected]


def amount_of(**expression):
    """A sum no one registered, of a number worked out on each fee."""
    return {"table": FEES, "aggregation": "sum", "expression": expression, "label": "Total"}


FEE = {"column": {"table": FEES, "column": "amount"}}
AGE = {"column": {"table": JOBS, "column": "age", "via": [LINK]}}
PAID = {"table": FEES, "column": "amount", "op": ">", "value": "5"}


@pytest.mark.parametrize(
    "total, wanted",
    [
        ({"table": FEES, "aggregation": "sum", "column": "amount", "label": "Total"}, 14),
        ({"metric": TOTAL.id, "label": "Total", "when_missing": "unknown"}, 14),
        ({"metric": TOTAL.id, "label": "Total", "filters": [PAID]}, 14),
        (amount_of(op="*", left=FEE, right={"number": 3}), 42),
        (amount_of(op="+", left=FEE, right=AGE), 32),
        (amount_of(column=AGE["column"]), 18),
        (amount_of(case={"branches": [{"when": PAID, "then": {"number": 1}}]}), 2),
    ],
)
def test_a_number_of_each_fee_is_added_once_whoever_registered_it(total, wanted):
    """Both fees of job a are 7 and the job is 9 years old. Two of its checks qualify it."""
    spec = selected()
    spec["measures"][1] = total
    c, got = result(knowledge(), spec)
    assert "EXISTS" in c.sql and got == [(1, wanted)]


def test_a_metric_of_its_own_condition_and_a_ratio_of_two_sums_count_a_fee_once():
    known = knowledge()
    known.table(FEES).columns.append(column("tax", "bigint", "measure"))
    known.metrics += [
        TOTAL.model_copy(update={"id": "large", "filters": [Filter(**LARGE)]}),
        TOTAL.model_copy(update={"id": "taxes", "target_column": "tax"}),
        TOTAL.model_copy(update={"id": "rate", "target_column": "tax", "divide_by": "fees"}),
    ]
    rows = {
        **ROWS,
        CHECKS: [("s", "b", "ok", "Y") if c[0] == "s" else c for c in ROWS[CHECKS]],
        FEES: [("f1", "a", 7, 1), ("f2", "a", 20, 2), ("f3", "b", 100, 9)],
    }
    for metric, wanted in [("large", 120), ("taxes", 12), ("rate", 12 / 127)]:
        spec = selected()
        spec["measures"] = [{"metric": metric, "label": metric}]
        c, got = result(known, spec, rows)
        assert "EXISTS" in c.sql and got == [(pytest.approx(wanted),)], metric


LARGE = {"column": "amount", "op": ">", "value": "10"}


@pytest.mark.parametrize("aggregation", ["avg", "count", "stddev_samp", "list"])
def test_what_depends_on_how_often_a_fee_is_read_leaves_the_sum_with_it(aggregation):
    spec = selected(pair=True)
    beside = {"table": FEES, "aggregation": aggregation, "label": "Beside"}
    spec["measures"].append(beside if aggregation == "count" else {**beside, "column": "amount"})
    c, got = result(knowledge(), spec)
    assert "EXISTS" not in c.sql and got[0][0] == 28


def test_a_number_that_reads_no_column_counts_the_joined_rows():
    spec = selected(pair=True)
    spec["measures"] = [amount_of(number=1)]
    c, got = result(knowledge(), spec)
    assert "EXISTS" not in c.sql and got == [(4,)]


def test_sums_of_the_same_fees_from_either_table_agree():
    spec = selected(sibling=True)
    spec["measures"].append({"metric": TOTAL.id, "label": "Other"})
    c, got = result(knowledge(), spec)
    assert "EXISTS" in c.sql and got == [(1, 14, 14)]


def test_a_sum_of_the_jobs_beside_one_of_their_fees_keeps_the_join():
    """A job is read once for each of its fees, so its own number is not added once here."""
    spec = selected(sibling=True)
    spec["measures"].append({"table": JOBS, "aggregation": "sum", "column": "age", "label": "Age"})
    c, got = result(knowledge(), spec)
    assert "EXISTS" not in c.sql and got == [(1, 28, 36)]


def test_the_fees_of_a_job_are_found_by_the_only_relationship_to_them():
    spec, known = selected(sibling=True), knowledge()
    spec["measures"][1]["expression"]["column"]["via"] = []
    c, got = result(known, spec)
    assert "EXISTS" in c.sql and got == [(1, 14)]
    other = known.joins[-1].model_copy(update={"id": "also_sends"})
    known.table(FEES).columns.append(column("payer", "string", "identifier"))
    other.pairs = [("job", "payer")]
    known.joins.append(other)
    with pytest.raises(ResolveError, match=r"path\.ambiguous"):
        compile_plan(known, QuerySpec.model_validate(spec))


def test_a_relationship_that_names_the_fee_reads_that_one_for_its_job():
    known = knowledge()
    known.joins[-1].parent_conditions = [("fee", "f1")]
    c, got = result(known, selected(sibling=True))
    # Only f1 contributes, once, whichever of the two signed checks passes.
    assert "EXISTS" in c.sql and got == [(1, 7)]
    known.joins[-1].parent_conditions = [("amount", "7")]
    assert "EXISTS" not in compile_plan(known, QuerySpec.model_validate(selected(sibling=True))).sql


def test_a_path_returning_to_the_start_is_left_to_the_join():
    known = knowledge()
    back = join(CHECKS, JOBS, ("job", "job"))
    back.id = "back"
    back.parent_unique = True
    known.joins.append(back)
    spec = selected(sibling=True)
    spec["filters"] = [dict(spec["filters"][0], via=[TESTS, back.id])]
    c = compile_plan(known, QuerySpec.model_validate(spec))
    assert "EXISTS" not in c.sql


def test_a_registered_total_requires_a_verified_record_key():
    known = knowledge()
    known.table(FEES).key_verified = False
    c, got = result(known, selected())
    assert "EXISTS" not in c.sql and got == [(1, 28)]


def test_a_placeholder_must_not_turn_a_join_key_into_an_alternative_identifier():
    known = knowledge()
    known.table(CHECKS).row_identities = [RowIdentity(column="job", marker="a", instead="check")]
    c, got = result(known, selected(sibling=True))
    assert "EXISTS" not in c.sql and got == [(1, 28)]


def test_only_the_selected_relationship_can_qualify_a_job():
    known = knowledge()
    known.table(CHECKS).columns.append(column("other", "string", "identifier"))
    other = join(JOBS, CHECKS, ("job", "other"))
    other.id, other.cardinality, other.parent_unique = "also_checks", "1:1", True
    known.joins.append(other)
    rows = {**ROWS, CHECKS: [("x", "a", "ok", "Y", "b"), ("y", "a", "ok", "Y", "b")]}
    spec = selected(sibling=True)
    spec["filters"] = spec["filters"][:2]
    for role, expected in [(TESTS, 14), (other.id, 100)]:
        spec["filters"][1]["via"] = [role]
        c, got = result(known, spec, rows)
        assert "EXISTS" in c.sql and got == [(1, expected)]
    spec["filters"][1]["via"] = []
    with pytest.raises(ResolveError, match=r"path\.ambiguous"):
        compile_plan(known, QuerySpec.model_validate(spec))


@pytest.mark.parametrize("count_rows", [False, True])
def test_the_answer_warns_only_if_repeat_keys_can_multiply_the_records(count_rows):
    from trino_duckdb import to_duckdb

    from core.analysis.athena import QueryResult
    from core.query.answer import answer
    from core.query.engines import ReplayEngine

    known, spec = knowledge(near=True), selected(sibling=True)
    if count_rows:
        spec["measures"] = [{"table": JOBS, "aggregation": "count", "label": "Joined rows"}]

    with loaded(known, ROWS) as db:

        def run_sql(_table, sql, *args, **kwargs):
            cursor = db.execute(to_duckdb(sql))
            return QueryResult(
                columns=[c[0] for c in cursor.description],
                rows=[[str(v) for v in row] for row in cursor.fetchall()],
                scanned_bytes=0,
            )

        got = answer(
            "Count joined rows" if count_rows else "Show jobs and fees with qualifying checks",
            known,
            client=None,
            model_id="offline",
            today=date(2026, 1, 1),
            run_sql=run_sql,
            engine=ReplayEngine(QuerySpec.model_validate(spec)),
            split=False,
            check=False,
            later=(),
        )

    assert got.status == "answered" and got.engine == "queryspec"
    assert got.rows == ([["2"]] if count_rows else [["1", "14"]])
    assert got.read and TESTS in {link.join for link in got.read.joins}
    assert sum(n.code == "join.parent_repeats" for n in got.notes) == int(count_rows)
