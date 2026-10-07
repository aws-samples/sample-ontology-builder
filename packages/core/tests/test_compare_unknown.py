"""A compare is over values known (ruled 2026-10-03): an additive figure of a group with no
rows is 0 (D6's empty cell) and compared as 0; a figure whose value is unknown (a sum of
values all NULL) is compared with nothing, so no compare keeps it. Phase 1 compared with IS
[NOT] DISTINCT FROM: an unknown stored count against 6 was kept as "different" (live
golden, csv guilds), two unknowns kept as "equal"."""

from datetime import date

from test_query_semantics import _ran, column, join, loaded, run, snapshot, table

from knoria_core.query.plan import answer_rows, compile_plan
from knoria_core.query.spec import Dimension, Measure, MeasureCompare, QuerySpec

CLUBS = table(
    "x.clubs",
    [
        column("club_id", "string", "identifier"),
        column("stored_members", "bigint", "measure"),
        column("quota", "bigint", "measure"),
    ],
    role="dimension",
    grain_columns=["club_id"],
    key_columns=["club_id"],
    key_verified=True,
)
MEMBERS = table(
    "x.members",
    [column("member_id", "string", "identifier"), column("club_id", "string", "identifier")],
    grain_columns=["member_id"],
    key_columns=["member_id"],
    key_verified=True,
)
KNOWN = snapshot([CLUBS, MEMBERS], [join("x.members", "x.clubs", ("club_id", "club_id"))])
ROWS = {
    # c1: stored 2, counted 2. c2: stored unknown, counted 1. c3: stored 3, no members.
    # c4: stored unknown, no members.
    # Quotas: c1 2, c2 4, c3 5, c4 unknown.
    "x.clubs": [("c1", 2, 2), ("c2", None, 4), ("c3", 3, 5), ("c4", None, None)],
    "x.members": [("m1", "c1"), ("m2", "c1"), ("m3", "c2")],
}
STORED = Measure(table="x.clubs", column="stored_members", aggregation="sum", label="저장된 수")
COUNTED = Measure(
    table="x.members", column="member_id", aggregation="count_distinct", label="센 수"
)
BY_CLUB = Dimension(table="x.clubs", column="club_id", label="클럽")


def _compared(op: str) -> list:
    spec = QuerySpec(
        answerable=True,
        measures=[STORED, COUNTED],
        dimensions=[BY_CLUB],
        compare=[MeasureCompare(measure=0, op=op, other=1)],
    )
    return sorted(run(KNOWN, spec, ROWS))


def test_a_figure_not_known_is_not_different_from_a_number():
    # c3's count is 0 (no members: D6), compared as 0 against 3: different. c2 and c4,
    # stored unknown, are compared with nothing.
    assert _compared("!=") == [("c3", 3, 0)]


def test_two_figures_not_known_are_not_equal():
    """c4's stored count and quota are both unknown: not equal, as nothing unknown is."""
    quota = Measure(table="x.clubs", column="quota", aggregation="sum", label="정원")
    spec = QuerySpec(
        answerable=True,
        measures=[STORED, quota],
        dimensions=[BY_CLUB],
        compare=[MeasureCompare(measure=0, op="=", other=1)],
    )
    assert sorted(run(KNOWN, spec, ROWS)) == [("c1", 2, 2)]


def _notes(spec: QuerySpec) -> list[str]:
    """What the answer says, read off its rows (answer_rows)."""
    db = loaded(KNOWN, ROWS)
    planned = compile_plan(KNOWN, spec, today_is=date(2026, 9, 27))
    _, said = answer_rows(planned, _ran(db, planned.sql))
    return [n.text for n in said]


def test_the_answer_says_how_many_groups_were_not_compared_and_so_when_none_is_kept():
    different = QuerySpec(
        answerable=True,
        measures=[STORED, COUNTED],
        dimensions=[BY_CLUB],
        compare=[MeasureCompare(measure=0, op="!=", other=1)],
    )
    assert _notes(different) == ["2개 그룹은 저장된 수, 센 수 값이 없어 비교하지 않았습니다."]
    # No group kept: no row carries a count, said without one.
    none = different.model_copy(update={"compare": [MeasureCompare(measure=0, op=">", value=100)]})
    assert _notes(none) == [
        "조건을 만족하는 그룹이 없습니다. 값이 없는 그룹은 비교하지 않았습니다."
    ]
