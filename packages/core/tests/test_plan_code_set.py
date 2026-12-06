"""A condition on a code set (definition table cond.code_set): the row's code a member of the set a
dictionary lists on the row's own day, the dictionary read at its newest partition and by
its rules; not a member keeps the rows of no code. Only the plan answers it (plan_only)."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

from core.knowledge.model import CodeSet
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan_only import plan_only
from core.query.spec import Condition, Dimension, Measure, Period, QuerySpec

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


def test_a_figure_s_own_value_beside_a_code_set_is_counted_on_the_rows_both_keep():
    # The question keeps the users whose code was a member that day; the figure counts the
    # KR ones among them: no contradiction (a set requires no one value), KR on both days.
    asked = _users("in")
    own = [Condition(table="dw.users", column="country_cd", op="=", value="KR")]
    [figure] = asked.measures
    spec = asked.model_copy(update={"measures": [figure.model_copy(update={"filters": own})]})
    assert answered(spec) == [("2026-06-17", 1), ("2026-06-18", 1)]
    # A value no member holds is no contradiction either: the question's days are kept and
    # the figure counts none of their rows.
    none = [Condition(table="dw.users", column="country_cd", op="=", value="TH")]
    spec = asked.model_copy(update={"measures": [figure.model_copy(update={"filters": none})]})
    assert answered(spec) == [("2026-06-17", 0), ("2026-06-18", 0)]


def test_a_code_set_is_a_plan_only_construct_and_says_what_it_cannot_read():
    assert plan_only(_users("in")) == "code_set"
    wrong = _users("=")
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(KNOWN, wrong, today_is=date(2026, 6, 19))
    assert refused.value.code == "filter.code_set_op"
    elsewhere = KNOWN.model_copy(update={"code_sets": [SET.model_copy(update={"columns": []})]})
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(elsewhere, _users("in"), today_is=date(2026, 6, 19))
    assert refused.value.code == "filter.code_set_column"


def test_the_direct_catalogs_member_sql_keeps_the_rows_the_plan_keeps():
    from core.query.direct import catalog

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


# A dictionary of no dated partition, its days its time columns': its oldest
# day as the newest data measured it (laid over the knowledge as the runner reads it,
# application/questions/newest_data, test_newest_data_unreadable_day), a placeholder no
# calendar has.
UNDATED = table(
    "meta.code_any",
    [
        column("set_id", "string", "code"),
        column("scope", "string", "code"),
        column("cd", "string", "code"),
        column("valid_from", "string", "time"),
        column("valid_to", "string", "time"),
    ],
    role="dimension",
)
UNDATED_SET = SET.model_copy(update={"id": "meta.code_any#set_id=G1", "table": UNDATED.id})


def _undated(earliest: str | None) -> object:
    measured = (
        UNDATED
        if earliest is None
        else UNDATED.model_copy(update={"newest_date": "2026-03-31", "earliest_date": earliest})
    )
    return snapshot([USERS, measured], code_sets=[UNDATED_SET])


def _a_day_by_country(op: str) -> QuerySpec:
    """The users of a day by country, of the codes not in (in) the set: a day's state."""
    return QuerySpec(
        answerable=True,
        measures=[
            Measure(
                table="dw.users", column="account_ref", aggregation="count_distinct", label="users"
            )
        ],
        dimensions=[Dimension(table="dw.users", column="country_cd", label="country")],
        filters=[Condition(table="dw.users", column="country_cd", op=op, code_set=UNDATED_SET.id)],
        time_sense="day_state",
        period=Period(start="2026-06-18", end="2026-06-18"),
    )


@pytest.mark.parametrize("earliest", [None, "2026-01-01", "0000-01-01", "00000000", "2026-02-30"])
def test_a_day_s_state_by_code_not_in_a_set_plans_whatever_day_the_dictionary_begins(earliest):
    """The dictionary's oldest day measured as 0000-01-01 must not crash the plan
    (plan.crash, "year must be in 1..9999"): a day no calendar has is a day not known,
    and the question is answered as with none."""
    from core.query.settle import by_sense

    known = _undated(earliest)
    reading = by_sense(known, _a_day_by_country("not in"))
    assert not reading.refused and reading.read == (0,)
    compiled = compile_plan(
        known, reading.spec, today_is=date(2026, 6, 19), sense_read=reading.read
    )
    rows = {
        "meta.code_any": [("G1", "GAME_A", cd, "0001-01-01", "9999-12-31") for cd in ("KR", "JP")],
        "dw.users": ROWS["dw.users"],
    }
    own, _ = answer_rows(compiled, _ran(loaded(known, rows), compiled.sql))
    # The 18th's users not of KR or JP: TW, US, TH, VN and the one of no code, one each.
    assert sorted(tuple(r) for r in own if r[0] is not None) == [
        ("TH", 1),
        ("TW", 1),
        ("US", 1),
        ("VN", 1),
    ]
    assert [tuple(r) for r in own if r[0] is None] == [(None, 1)]


def test_a_day_s_state_compiled_unread_by_its_sense_is_the_callers_mistake_not_the_shape():
    """The sense of time is read before the plan (settle.by_sense, the answer path's);
    compiled without it, the field is one no node took (I1, test_plan_sense): what a
    stored spec replayed by compile_plan alone shows, not what the question met."""
    from core.query.plan.errors import PlanBug

    with pytest.raises(PlanBug, match="time_sense"):
        compile_plan(_undated(None), _a_day_by_country("not in"), today_is=date(2026, 6, 19))
