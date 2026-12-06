"""A value an exact comparison writes, read as the column stores it (COMPILER-DESIGN.md
definition table cond.stored_value, core/query/stored_values.py): its SQL run on DuckDB as
Trino runs it over values stored padded, unpadded and padded differently, each answer held
to the interpreter's count (tests/oracle, D41), and what the answer says of it."""

import random
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.spec import QuerySpec
from core.query.stored_values import stored, stored_forms, stored_said

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
# Stored as a fixed-width file writes them: maintenance padded to 25, one of its values
# ('Good') unpadded; silica gel padded to 20; the seal unpadded; the power's 'Standby'
# stored twice, padded and not; the code padded but listed nowhere (an identifier).
OVERDUE = "Overdue".ljust(25)
DUE = "Due".ljust(25)
REPLACE = "Replace Now".ljust(20)
ACTIVE = "Active".ljust(20)
STANDBY = "Standby   "
SHOWCASES = table(
    "exhibit.showcases",
    [
        column("showcase_id", "string", "identifier"),
        column("seal", "string", "dimension", values=["Good", "Poor"]),
        column("maint", "string", "dimension", values=[OVERDUE, DUE, "Good"]),
        column("silica", "string", "dimension", values=[ACTIVE, REPLACE]),
        column("power", "string", "dimension", values=["Standby", STANDBY, "Active"]),
        column("code", "string", "identifier"),
        column("leak", "decimal(3,2)", "measure"),
    ],
    role="dimension",
    key_columns=["showcase_id"],
    key_verified=True,
)
READINGS = table(
    "exhibit.readings",
    [
        column("showcase_ref", "string", "identifier"),
        column("tempvar24h", "decimal(3,2)", "measure"),
        column("humvar24h", "bigint", "measure"),
    ],
    key_columns=["showcase_ref"],
    key_verified=True,
)
KNOWN = snapshot(
    [SHOWCASES, READINGS],
    [join("exhibit.showcases", "exhibit.readings", ("showcase_id", "showcase_ref"))],
)
ROWS = {
    "exhibit.showcases": [
        ("s1", "Poor", OVERDUE, REPLACE, "Standby", "A1    ", Decimal("0.10")),
        ("s2", "Good", DUE, ACTIVE, STANDBY, "A2    ", Decimal("0.20")),
        ("s3", "Poor", "Good", REPLACE, "Active", "A1    ", Decimal("0.30")),
        ("s4", "Good", OVERDUE, ACTIVE, "Standby", None, None),
        ("s5", None, None, REPLACE, None, "A3    ", Decimal("0.50")),
    ],
    "exhibit.readings": [
        ("s1", Decimal("2.00"), 3),
        ("s2", Decimal("1.00"), 2),
        ("s3", Decimal("9.50"), 45),  # 9.5 + 45 / 5 + 0.3 = 18.8: 10 - 18.8 / 3 below 4
        ("s4", Decimal("3.00"), 1),
        ("s5", Decimal("0.50"), 0),
    ],
}


def cond(column: str, op: str, value: object = "") -> dict:
    return {"table": "exhibit.showcases", "column": column, "op": op, "value": value}


def count(**extra: object) -> dict:
    return {"table": "exhibit.showcases", "aggregation": "count", "label": "n", **extra}


def spec(**fields: object) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, **fields})


def answered(s: QuerySpec):
    """The answer, and that the interpreter (tests/oracle, D41) counts it alike."""
    planned = compile_plan(KNOWN, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    counted = differ(KNOWN, s, ROWS)
    assert counted.kind == "match", (counted.kind, counted.detail)
    return planned, [tuple(r) for r in got]


def counted(*filters: dict) -> int:
    return answered(spec(measures=[count()], filters=list(filters)))[1][0][0]


def test_a_value_written_without_its_padding_is_compared_exactly_as_stored():
    planned, rows = answered(spec(measures=[count()], filters=[cond("maint", "=", "Overdue")]))
    assert rows == [(2,)]  # s1, s4
    assert f"= '{OVERDUE}'" in planned.sql
    assert "TRIM" not in planned.sql.upper()  # the column is read as stored
    assert not [n for n in planned.notes if n.code == "filter.stored_values"]


def test_a_value_stored_as_written_stays_as_written_beside_padded_ones():
    planned, rows = answered(spec(measures=[count()], filters=[cond("maint", "=", "Good")]))
    assert rows == [(1,)]  # s3: the one value of the column stored unpadded
    assert "= 'Good'" in planned.sql
    assert counted(cond("seal", "=", "Poor")) == 2  # a column of no padding


def test_each_column_s_value_is_bound_to_its_own_padding():
    planned, rows = answered(
        spec(
            measures=[count()],
            filters=[cond("maint", "=", "Overdue"), cond("silica", "=", "Replace Now")],
        )
    )
    assert rows == [(1,)]  # s1
    assert f"'{OVERDUE}'" in planned.sql and f"'{REPLACE}'" in planned.sql


def test_a_value_written_with_a_trailing_space_is_the_value_too():
    assert counted(cond("silica", "=", "Replace Now ")) == 3  # s1, s3, s5


def test_a_value_stored_with_two_paddings_is_each_of_them_and_the_answer_says_so():
    planned, rows = answered(spec(measures=[count()], filters=[cond("power", "=", "Standby")]))
    assert rows == [(3,)]  # s1 and s4 unpadded, s2 padded
    assert f"IN ('Standby', '{STANDBY}')" in planned.sql
    said = [n for n in planned.notes if n.code == "filter.stored_values"]
    assert [n.params for n in said] == [
        {
            "column": "showcases.power",
            "value": "Standby",
            "n": 2,
            "values": f"'Standby', '{STANDBY}'",
        }
    ]
    assert "뒤의 공백 수만 다른 값 2개" in said[0].text


def test_a_value_the_column_does_not_hold_is_compared_as_written_and_meets_no_row():
    planned, rows = answered(spec(measures=[count()], filters=[cond("maint", "=", "Late")]))
    assert rows == [(0,)]
    assert "= 'Late'" in planned.sql
    assert not [n for n in planned.notes if n.code == "filter.stored_values"]


def test_a_complement_keeps_the_rows_outside_the_stored_values_and_those_of_no_value():
    assert counted(cond("maint", "!=", "Overdue")) == 3  # s2, s3, s5 (no value)
    assert counted(cond("maint", "not in", ["Overdue", "Due"])) == 2  # s3, s5
    assert counted(cond("power", "!=", "Standby")) == 2  # s3, s5: neither padding


def test_a_list_binds_each_of_its_values():
    planned, rows = answered(
        spec(measures=[count()], filters=[cond("maint", "in", ["Overdue", "Good"])])
    )
    assert rows == [(3,)]  # s1, s3, s4
    assert f"IN ('{OVERDUE}', 'Good')" in planned.sql


def test_a_column_whose_values_are_not_listed_and_a_pattern_are_read_as_written():
    # Nothing measured says what the code column stores: no value is guessed for it.
    assert counted(cond("code", "=", "A1")) == 0
    assert counted(cond("code", "=", "A1    ")) == 2
    planned, rows = answered(spec(measures=[count()], filters=[cond("maint", "like", "Overdue")]))
    assert rows == [(0,)] and "overdue" in planned.sql.lower()
    assert counted(cond("maint", "like", "Over%")) == 2


def test_a_condition_in_a_tree_a_case_and_a_label_is_bound_alike():
    tree = {"any_of": [cond("maint", "=", "Overdue"), cond("silica", "=", "Replace Now")]}
    assert counted(tree) == 4  # s1, s3, s4, s5
    flagged = {
        "case": {
            "branches": [{"when": cond("silica", "=", "Replace Now"), "then": {"number": 1}}],
            "otherwise": {"number": 0},
        }
    }
    summed = spec(measures=[{**count(), "aggregation": "sum", "expression": flagged}])
    assert answered(summed)[1] == [(3,)]  # s1, s3, s5
    labelled = spec(
        measures=[count()],
        dimensions=[
            {
                "table": "exhibit.showcases",
                "label": "state",
                "labels": {
                    "branches": [{"when": cond("maint", "=", "Overdue"), "label": "late"}],
                    "otherwise": "on time",
                },
            }
        ],
    )
    assert sorted(answered(labelled)[1]) == [("late", 2), ("on time", 3)]


def test_a_mapped_value_is_read_as_stored_and_one_no_value_names_is_still_refused():
    def points(*numbers: tuple[str, float], of: str = "maint") -> QuerySpec:
        mapped = {
            "table": "exhibit.showcases",
            "column": of,
            "numbers": [{"value": v, "number": n} for v, n in numbers],
            "otherwise": 0,
        }
        return spec(measures=[{**count(), "aggregation": "sum", "expression": {"mapped": mapped}}])

    planned, rows = answered(points(("Overdue", 2), ("Due", 1)))
    assert rows == [(5,)]  # s1 2, s2 1, s4 2
    assert f"WHEN '{OVERDUE}' THEN" in planned.sql
    # Two values naming one stored value: the first one's number, as CASE reads them.
    assert answered(points(("Overdue", 2), ("Overdue  ", 7), ("Due", 1)))[1] == [(5,)]
    # A value stored in two paddings: each of them the value's number (s1, s2, s4 1; s3 4).
    assert answered(points(("Standby", 1), ("Active", 4), of="power"))[1] == [(7,)]
    with pytest.raises(PlanRefusal) as found:
        compile_plan(KNOWN, points(("Late", 3)), today_is=T)
    assert found.value.code == "expression.value_unheld"


def test_one_value_written_two_ways_is_no_contradiction_and_two_values_still_are():
    # 'Overdue' and its padded form name one stored value: asked twice, not two values.
    assert counted({"all_of": [cond("maint", "=", "Overdue"), cond("maint", "=", OVERDUE)]}) == 2
    figure = count(filters=[cond("maint", "=", OVERDUE)])
    asked = spec(measures=[figure], filters=[cond("maint", "in", ["Overdue"])])
    assert answered(asked)[1] == [(2,)]
    for other in ("Due", "Late"):
        two = [cond("maint", "=", "Overdue"), cond("maint", "=", other)]
        with pytest.raises(PlanRefusal) as found:
            compile_plan(KNOWN, spec(measures=[count()], filters=two), today_is=T)
        assert found.value.code == "spec.contradiction"


def test_drawn_conditions_on_values_stored_padded_are_counted_alike_compiled_and_interpreted():
    """Conditions drawn over the world (each exact op; values stored padded, unpadded, in two
    paddings, written padded, unheld; nested in groups of any_of, all_of, none_of), each
    compiled and run on DuckDB and counted by the interpreter alike (D41)."""
    draw = random.Random(41)
    written = {
        "maint": ["Overdue", OVERDUE, "Overdue  ", "Due", "Good", "Late"],
        "silica": ["Replace Now", REPLACE, "Active", "Gone"],
        "power": ["Standby", STANDBY, "Active", "Off"],
        "seal": ["Good", "Poor", "Fair"],
    }

    def condition(depth: int) -> dict:
        if depth and draw.random() < 0.4:
            group = draw.choice(["any_of", "all_of", "none_of"])
            return {group: [condition(depth - 1) for _ in range(draw.randint(1, 3))]}
        name = draw.choice(sorted(written))
        op = draw.choice(["=", "!=", "in", "not in"])
        if op in ("in", "not in"):
            return cond(name, op, draw.sample(written[name], draw.randint(1, 3)))
        return cond(name, op, draw.choice(written[name]))

    for _ in range(120):
        s = spec(measures=[count()], filters=[condition(2)])
        found = differ(KNOWN, s, ROWS)
        # Both refusing a contradiction (power = 'Active' and = 'Off') is agreeing too.
        agreed = found.kind == "match" or (found.kind, found.detail) == (
            "refused_both",
            "spec.contradiction",
        )
        assert agreed, (s.model_dump(exclude_defaults=True), found.kind, found.detail)


def test_the_failed_question_s_reading_lists_the_showcases_at_risk():
    """BIRD-Interact s2u: SESR = 10 - (tempvar24h + humvar24h / 5 + leak) / 3 below 4, or at
    least three of four failures (the seal Poor, maintenance Overdue, silica gel Replace Now,
    the power on Standby here), written as the s2u spec wrote it: the formula and the
    alternatives of three each. Its values compared as written, only s3 (by SESR) is at risk."""
    via = ["exhibit.showcases->exhibit.readings"]

    def reading(name: str) -> dict:
        return {"column": {"table": "exhibit.readings", "column": name, "via": via}}

    total = {
        "op": "+",
        "left": {
            "op": "+",
            "left": reading("tempvar24h"),
            "right": {"op": "/", "left": reading("humvar24h"), "right": {"number": 5}},
        },
        "right": {"column": {"table": "exhibit.showcases", "column": "leak"}},
    }
    sesr = {
        "op": "-",
        "left": {"number": 10},
        "right": {"op": "/", "left": total, "right": {"number": 3}},
    }
    failures = [
        cond("seal", "=", "Poor"),
        cond("maint", "=", "Overdue"),
        cond("silica", "=", "Replace Now"),
        cond("power", "=", "Standby"),
    ]
    three = [[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]]
    at_risk = {
        "any_of": [
            {"compared": {"expression": sesr, "op": "<", "value": 4}},
            *({"all_of": [failures[i] for i in picked]} for picked in three),
        ]
    }
    s = spec(
        dimensions=[
            {"table": "exhibit.showcases", "column": "showcase_id", "label": "Showcase ID"}
        ],
        records_from={"table": "exhibit.showcases"},
        filters=[at_risk],
    )
    planned = compile_plan(KNOWN, s, today_is=T)
    rows, _ = answer_rows(planned, _ran(loaded(KNOWN, ROWS), planned.sql))
    # s1: Poor, Overdue, Replace Now, Standby (4); s3 by SESR 3.73; s4: Overdue and Standby
    # (2); s2: Standby padded alone (1); s5: Replace Now alone (1).
    assert [tuple(r) for r in rows] == [("s1",), ("s3",)]
    assert f"'{OVERDUE}'" in planned.sql and f"'{REPLACE}'" in planned.sql
    # The interpreter reads no list of records; it counts the same conditions alike.
    assert counted(at_risk) == 2


def test_the_rule_binds_trailing_spaces_only_of_text_columns_that_list_their_values():
    maint = SHOWCASES.columns[2]
    assert stored_forms(maint, "Overdue") == (OVERDUE,)
    assert stored_forms(maint, "Overdue  ") == (OVERDUE,)
    assert stored_forms(maint, "overdue") == ("overdue",)  # a code is its own case
    assert stored_forms(maint, " Overdue") == (" Overdue",)  # no leading pad
    assert stored_forms(maint, "Overdue\t") == ("Overdue\t",)  # the pad is a space
    assert stored_forms(maint, "Good") == ("Good",)
    assert stored_forms(SHOWCASES.columns[4], "Standby") == ("Standby", STANDBY)
    assert stored_forms(None, "Overdue") == ("Overdue",)
    unlisted = column("maint", "string", "dimension")
    assert stored_forms(unlisted, "Overdue") == ("Overdue",)
    padded_day = column("day", "string", "time", values=["2026-07-01   "])
    assert stored_forms(padded_day, "2026-07-01") == ("2026-07-01",)  # read as days
    number = column("n", "bigint", "measure", values=["1  "])
    assert stored_forms(number, "1") == ("1",)
    assert stored(maint, ["Overdue", OVERDUE, "Good"]) == (OVERDUE, "Good")


def test_the_note_is_said_once_for_each_value_wherever_the_spec_writes_it():
    s = spec(
        measures=[
            count(filters=[cond("power", "in", ["Standby", "Active"])]),
            count(label="m", filters=[cond("maint", "=", "Overdue")]),
        ],
        filters=[{"none_of": [cond("power", "=", "Standby")]}],
    )
    said = stored_said(KNOWN, s)
    assert [(n.params["value"], n.params["n"]) for n in said] == [("Standby", 2)]
    # A pattern, an order or a column of no listing says nothing.
    patterned = spec(measures=[count()], filters=[cond("power", "like", "Standby")])
    assert stored_said(KNOWN, patterned) == []
