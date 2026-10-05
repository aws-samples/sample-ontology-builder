"""A condition on a code set (정의 표 cond.code_set): the row's code a member of the set a
dictionary lists on the row's own day, the dictionary read at its newest partition and by
its rules; not a member keeps the rows of no code. Only the plan answers it (plan_only)."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

from knoria_core.knowledge.model import CodeSet
from knoria_core.query.compiler import CompileError, compile_spec
from knoria_core.query.plan import PlanRefusal, answer_rows, compile_plan
from knoria_core.query.plan_only import plan_only
from knoria_core.query.spec import Condition, Dimension, Measure, Period, QuerySpec

USERS = table(
    "dw.users",
    [
        column("base_dt", "string", "time", partition_key=True),
        column("account_ref", "string", "identifier"),
        column("country_cd", "string", "code"),
    ],
    role="snapshot",
    temporal_partition_keys=["base_dt"],
    latest_partition={"base_dt": "2026-06-18"},
)
CODES = table(
    "meta.code_bas",
    [
        column("set_id", "string", "code"),
        column("scope", "string", "code"),
        column("cd", "string", "code"),
        column("use_yn", "string", "code", excludes_rows_when="N"),
        column("valid_from", "string", "time"),
        column("valid_to", "string", "time"),
        column("dt", "string", "time", partition_key=True),
    ],
    role="dimension",
    temporal_partition_keys=["dt"],
    latest_partition={"dt": "2026-06-18"},
)
SET = CodeSet(
    id="meta.code_bas#set_id=G1,scope=GAME_A",
    name="상위 지역",
    table="meta.code_bas",
    code_column="cd",
    key=[("set_id", "G1"), ("scope", "GAME_A")],
    valid=("valid_from", "valid_to"),
    codes=["JP", "KR", "TW", "US"],
    columns=["dw.users.country_cd"],
)
KNOWN = snapshot([USERS, CODES], code_sets=[SET])


def _code(cd, start="0001-01-01", end="9999-12-31", use="Y", scope="GAME_A", dt="2026-06-18"):
    return ("G1", scope, cd, use, start, end, dt)


ROWS = {
    "meta.code_bas": [
        _code("KR"),
        _code("JP", end="2026-06-17"),  # a member until the 17th
        _code("TW", start="2026-06-18"),  # from the 18th
        _code("US", use="N"),  # its row left out by the dictionary's rule
        _code("TH", scope="GAME_B"),  # another set's
        _code("VN", dt="2026-06-17"),  # an older partition's statement
    ],
    "dw.users": [
        (day, f"{day}-{cd}", cd)
        for day in ("2026-06-17", "2026-06-18")
        for cd in ("KR", "JP", "TW", "US", "TH", "VN", None)
    ],
}


def _users(op: str) -> QuerySpec:
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.users", column="account_ref", aggregation="count_distinct", label="users"
            )
        ],
        dimensions=[Dimension(table="dw.users", column="base_dt", label="day")],
        filters=[Condition(table="dw.users", column="country_cd", op=op, code_set=SET.id)],
        period=Period(start="2026-06-17", end="2026-06-18"),
    )  # fmt: skip


def answered(spec: QuerySpec) -> list[tuple]:
    compiled = compile_plan(KNOWN, spec, today_is=date(2026, 6, 19))
    own, _ = answer_rows(compiled, _ran(loaded(KNOWN, ROWS), compiled.sql))
    return [tuple(row) for row in own]


def test_a_row_is_in_the_set_its_code_was_a_member_of_on_its_own_day():
    # KR both days; JP only on the 17th, TW only on the 18th: each day its own members.
    assert answered(_users("in")) == [("2026-06-17", 2), ("2026-06-18", 2)]


def test_not_in_the_set_keeps_the_rows_of_no_code_and_the_codes_not_members_that_day():
    # Each day: US (its row ruled out), TH (another set's), VN (not the newest statement),
    # the one of no code, and the day's non-member of JP and TW.
    assert answered(_users("not in")) == [("2026-06-17", 5), ("2026-06-18", 5)]


def test_only_the_plan_answers_a_code_set_and_says_what_it_cannot_read():
    assert plan_only(_users("in")) == "code_set"
    with pytest.raises(CompileError, match=r"spec\.plan_only"):
        compile_spec(KNOWN, _users("in"))
    wrong = _users("=")
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, wrong, today_is=date(2026, 6, 19))
    assert refused.value.code == "filter.code_set_op"
    elsewhere = KNOWN.model_copy(update={"code_sets": [SET.model_copy(update={"columns": []})]})
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(elsewhere, _users("in"), today_is=date(2026, 6, 19))
    assert refused.value.code == "filter.code_set_column"


def test_the_direct_catalogs_member_sql_keeps_the_rows_the_plan_keeps():
    from knoria_core.query.direct import catalog

    [entry] = catalog(KNOWN)["code_sets"].values()
    member = entry["member_sql"].format(
        code='t."country_cd"', day='TRY(DATE(SUBSTR(CAST(t."base_dt" AS VARCHAR), 1, 10)))'
    )
    for op, kept in (("in", member), ("not in", f't."country_cd" IS NULL OR NOT {member}')):
        sql = (
            'SELECT t."base_dt", COUNT(DISTINCT t."account_ref") FROM dw.users AS t WHERE '
            f"t.\"base_dt\" BETWEEN '2026-06-17' AND '2026-06-18' AND ({kept}) "
            "GROUP BY 1 ORDER BY 1"
        )
        assert [tuple(r) for r in _ran(loaded(KNOWN, ROWS), sql)] == answered(_users(op))
