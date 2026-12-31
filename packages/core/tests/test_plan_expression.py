"""A number computed on each row (definition table measure.expression): columns of the counted
row and of its N:1 parents, numbers exact as written, a column's values read as numbers
(each one the column was measured to hold), + - * exact and / in DOUBLE (an integer
quotient never cut to its whole part, NULL where the divisor is 0), aggregated, compared,
sorted as any figure. Compiled and run on DuckDB as Trino runs it. Synthetic data."""

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlglot import exp

from core.knowledge.model import CodeDomain, MetricKnowledge, RowIdentity
from core.query.plan import PlanRefusal, answer_rows, compile_plan
from core.query.plan.bound import BoundArithmetic, BoundMapped, BoundNumber
from core.query.plan.errors import ResolveError
from core.query.plan.expression import (
    bound_expression,
    column_kind,
    columns_of,
    digits_of,
    divides,
    exact,
    held_values,
    kind_of,
    mapped_of,
    numbers_kind,
    scale_of,
    sql_type_of,
)
from core.query.plan.lower_values import expression_sql
from core.query.plan.resolve_tables import bound_column
from core.query.spec import EXPRESSION_NODES, Expression, Mapped, Measure, QuerySpec

sys.path.insert(0, str(Path(__file__).parent))
from oracle.engine import differ
from test_query_semantics import _ran, column, join, loaded, snapshot, table

T = date(2026, 7, 31)
SESSIONS = table(
    "net.sessions",
    [
        column("session_id", "string", "identifier"),
        column("vpn", "string", "code", values=["Yes", "No", "Suspected"]),
        column("hops", "bigint", "measure"),
        column("cipher", "string", "code", values=["Standard", "Enhanced", "Custom", "None"]),
        column("pattern", "decimal(6,2)", "measure"),
        column("browsers", "integer", "measure"),
        column("note", "string", "attribute"),
        column("device_id", "string", "identifier"),
    ],
    key_columns=["session_id"],
    key_verified=True,
)
DEVICES = table(
    "net.devices",
    [
        column("device_id", "string", "identifier"),
        column("risk", "double", "measure"),
        column("owner_id", "string", "identifier"),
    ],
    role="dimension",
    key_columns=["device_id"],
    key_verified=True,
)
KNOWN = snapshot(
    [SESSIONS, DEVICES], [join("net.sessions", "net.devices", ("device_id", "device_id"))]
)
ROWS = {
    "net.sessions": [
        ("s1", "Yes", 10, "Standard", Decimal("12.50"), 30, "a", "d1"),
        ("s2", "Suspected", 25, "Custom", Decimal("3.25"), 7, "b", "d2"),
        ("s3", None, 40, None, None, 0, "c", None),
        ("s4", "No", 1, "Enhanced", Decimal("0.10"), 3, "d", "d1"),
    ],
    "net.devices": [("d1", 0.5, "u1"), ("d2", 0.25, "u2")],
}


def col(name: str, table_id: str = "net.sessions") -> dict:
    return {"column": {"table": table_id, "column": name}}


def num(value: float) -> dict:
    return {"number": value}


def op(o: str, left: dict, right: dict) -> dict:
    return {"op": o, "left": left, "right": right}


def mapped(name: str, numbers: dict[str, float], otherwise: float | None = 0) -> dict:
    return {
        "mapped": {
            "table": "net.sessions",
            "column": name,
            "numbers": [{"value": v, "number": n} for v, n in numbers.items()],
            "otherwise": otherwise,
        }
    }


# The protection level: VPN (Yes 1, Suspected 0.5, else 0) x 30 + hops x 2 + cipher
# (Standard 1, Enhanced 2, Custom 3, else 0) x 15 + pattern x 0.2 + browsers / 20.
LEVEL = op(
    "+",
    op(
        "+",
        op(
            "+",
            op("*", mapped("vpn", {"Yes": 1, "Suspected": 0.5}), num(30)),
            op("*", col("hops"), num(2)),
        ),
        op("*", mapped("cipher", {"Standard": 1, "Enhanced": 2, "Custom": 3}), num(15)),
    ),
    op("+", op("*", col("pattern"), num(0.2)), op("/", col("browsers"), num(20))),
)  # fmt: skip


def spec(*measures: dict, **extra) -> QuerySpec:
    return QuerySpec.model_validate({"answerable": True, "measures": list(measures), **extra})


def figure(expression: dict, aggregation: str = "max", label: str = "level", **extra) -> dict:
    return {
        "table": "net.sessions",
        "aggregation": aggregation,
        "label": label,
        "expression": expression,
        **extra,
    }


BY_SESSION = [{"table": "net.sessions", "column": "session_id", "label": "session"}]


def answered(s: QuerySpec, known=KNOWN, rows=ROWS):
    planned = compile_plan(known, s, today_is=T)
    got, _ = answer_rows(planned, _ran(loaded(known, rows), planned.sql))
    return planned, [tuple(r) for r in got]


def test_a_formula_of_mapped_values_and_columns_is_each_row_s_number_and_kept_above_a_line():
    planned, got = answered(
        spec(
            figure(LEVEL),
            dimensions=BY_SESSION,
            compare=[{"measure": 0, "op": ">", "value": 50}],
            sort={"measure": 0},
        )
    )
    # s1: 30 + 20 + 15 + 2.5 + 1.5 = 69; s2: 15 + 50 + 45 + 0.65 + 0.35 = 111;
    # s3: no VPN and no cipher (else 0) + 80 + NULL pattern = NULL, never kept; s4: 2 + 30 +
    # 0.02 + 0.15 = 32.17, under the line.
    assert got == [("s2", 111.0), ("s1", 69.0)]
    codes = [n.code for n in planned.notes]
    assert codes.count("expression.mapped") == 2 and "expression.divided" in codes
    said = next(n for n in planned.notes if n.code == "measure.expression")
    assert "sessions.hops * 2" in said.text and "/ 20" in said.text


def test_exact_numbers_stay_exact_and_a_quotient_of_integers_is_never_cut():
    exact_sum = op("+", op("*", col("pattern"), num(0.2)), num(0.1))
    _, got = answered(spec(figure(exact_sum, "sum", "pattern")))
    # 2.5 + 0.65 + 0.02 = 3.17, three rows of a value, each + 0.1: 3.47 exactly.
    assert got == [(Decimal("3.470"),)]
    whole = op("/", col("browsers"), col("hops"))
    _, got = answered(spec(figure(whole, "sum", "ratio"), dimensions=BY_SESSION))
    assert dict(got) == {"s1": 3.0, "s2": 0.28, "s3": 0.0, "s4": 3.0}


def test_the_middle_of_a_number_of_each_row_is_halfway_between_two_of_them():
    """definition table agg.median: exact of whole numbers and of decimals, of one place more than
    the number has; of a quotient, whose row of no divisor has none, a DOUBLE."""
    twice = figure(op("*", col("hops"), num(2)), "median", "twice")
    fifth = figure(op("*", col("pattern"), num(0.2)), "median", "fifth")
    share = figure(op("/", col("hops"), col("browsers")), "median", "share")
    planned, got = answered(spec(twice, fifth, share))
    # Twice the hops 2, 20, 50, 80; a fifth of 12.50, 3.25 and 0.10; of 10/30, 25/7 and 1/3.
    assert got == [(Decimal("35.0"), Decimal("0.650"), pytest.approx(1 / 3))]
    declared = ("m0 DECIMAL(38,1)", "m1 DECIMAL(38,4)", "m2 DOUBLE")
    assert all(said in planned.explain for said in declared)
    assert "APPROX" not in planned.sql.upper()
    # Beside an average of the same number, by a value of the row, one line's number missing.
    kept = {"table": "net.sessions", "column": "hops", "op": ">", "value": "5"}
    by_vpn = [{"table": "net.sessions", "column": "vpn", "label": "vpn"}]
    middle = {**fifth, "label": "of the longer", "filters": [kept]}
    whole = {**fifth, "aggregation": "avg", "label": "average"}
    _, got = answered(spec(whole, fifth, middle, dimensions=by_vpn))
    assert {k: v for k, *v in got} == {
        "Yes": [2.5, Decimal("2.5000"), Decimal("2.5000")],
        "Suspected": [0.65, Decimal("0.6500"), Decimal("0.6500")],
        "No": [pytest.approx(0.02), Decimal("0.0200"), None],
        None: [None, None, None],
    }


def test_a_divisor_of_zero_leaves_the_row_without_a_number():
    over_zero = op("/", col("hops"), col("browsers"))
    _, got = answered(spec(figure(over_zero, "max", "q"), dimensions=BY_SESSION))
    assert dict(got)["s3"] is None


def test_a_mapped_column_with_no_number_for_the_others_leaves_them_out():
    vpn = mapped("vpn", {"Yes": 1, "Suspected": 0.5}, otherwise=None)
    planned, got = answered(spec(figure(vpn, "sum", "vpn")))
    assert got == [(Decimal("1.5"),)]
    assert "expression.mapped_unlisted" in [n.code for n in planned.notes]


def test_a_parent_s_number_is_read_through_its_many_to_one_join():
    risk = op("*", col("risk", "net.devices"), num(100))
    planned, got = answered(spec(figure(risk, "sum", "risk"), dimensions=BY_SESSION))
    assert dict(got) == {"s1": 50.0, "s2": 25.0, "s3": None, "s4": 50.0}
    assert 'JOIN "net"."devices"' in planned.sql


def test_numbers_are_the_decimals_written():
    assert exact(0.2) == Decimal("0.2") and exact(30.0) == Decimal(30) and exact(-0.0) == 0
    assert str(exact(1e-7)) == "1E-7"


def test_the_values_a_column_was_measured_to_hold():
    assert held_values(KNOWN, bound_column(SESSIONS, "vpn")) == ["Yes", "No", "Suspected"]
    assert held_values(KNOWN, bound_column(SESSIONS, "note")) is None


def test_a_node_is_one_thing_and_a_value_is_mapped_once():
    with pytest.raises(ValidationError):
        Expression.model_validate({"column": "net.sessions.hops", "number": 1})
    with pytest.raises(ValidationError):
        Expression.model_validate({"op": "+", "left": num(1)})
    with pytest.raises(ValidationError):
        Expression.model_validate({"number": 1, "left": num(1)})
    with pytest.raises(ValidationError):
        Mapped.model_validate(
            {
                "table": "net.sessions",
                "column": "vpn",
                "numbers": [{"value": "Yes", "number": 1}, {"value": "Yes", "number": 2}],
            }
        )
    deep = num(1)
    for _ in range(EXPRESSION_NODES // 2 - 1):
        deep = op("+", deep, num(1))
    assert Expression.model_validate(deep).size() == EXPRESSION_NODES - 1
    with pytest.raises(ValidationError):
        Expression.model_validate(op("+", deep, num(1)))


def expression_refused() -> list[tuple[QuerySpec, object]]:
    """(spec, knowledge) each refused as the plan's (test_plan_check's every code)."""
    hops = MetricKnowledge(
        id="net.sessions.hops",
        name="hops",
        label="hops",
        table="net.sessions",
        aggregation="sum",
        target_column="hops",
        time_column=None,
    )
    metric = snapshot(
        [SESSIONS, DEVICES],
        [join("net.sessions", "net.devices", ("device_id", "device_id"))],
        metrics=[hops],
    )
    return [
        (spec(figure(mapped("vpn", {"Maybe": 1}))), KNOWN),  # expression.value_unheld
        (spec(figure(mapped("note", {"a": 1}))), KNOWN),  # expression.values_unmeasured
        (spec(figure(op("*", col("note"), num(2)))), KNOWN),  # expression.not_number
        (spec(figure(col("hops"), "count")), KNOWN),  # expression.aggregation
        (spec(figure(col("hops"), "sum", column="hops")), KNOWN),  # expression.fields
        (spec({"metric": "net.sessions.hops", "label": "x", "expression": col("hops")}), metric),
        (spec(figure(op("*", num(1e-30), num(1e-20)), "sum")), KNOWN),  # expression.too_precise
    ]


def test_each_expression_refusal_is_said_by_its_code():
    codes = []
    for s, known in expression_refused():
        with pytest.raises(PlanRefusal) as refused:
            compile_plan(known, s, today_is=T)
        codes.append(refused.value.code)
    assert codes == [
        "expression.value_unheld",
        "expression.values_unmeasured",
        "expression.not_number",
        "expression.aggregation",
        "expression.fields",
        "expression.metric",
        "expression.too_precise",
    ]


def test_a_derived_figure_takes_no_expression_of_its_own():
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(
            KNOWN,
            spec(
                figure(col("hops"), "sum"),
                {"label": "d", "derive": {"op": "share", "of": 0}, "expression": col("browsers")},
            ),
            today_is=T,
        )
    assert refused.value.code == "derive.fields"
    # Its base's own expression written again is the same words twice, read once.
    again = {"label": "d", "derive": {"op": "share", "of": 0}, "expression": col("hops")}
    assert compile_plan(KNOWN, spec(figure(col("hops"), "sum"), again), today_is=T).sql


def test_measure_holds_its_expression_in_the_spec_s_identity():
    plain = Measure(table="net.sessions", aggregation="sum", column="hops", label="h")
    computed = Measure.model_validate(figure(col("hops"), "sum", "h"))
    assert plain.model_dump() != computed.model_dump()


def refusal_of(s: QuerySpec, known=KNOWN) -> tuple[str, dict]:
    with pytest.raises(PlanRefusal) as refused:
        compile_plan(known, s, today_is=T)
    return refused.value.code, refused.value.params


def distinct(expression: dict, **extra) -> dict:
    return figure(expression, "count_distinct", "owners", **extra)


def test_the_different_values_of_a_column_are_those_of_the_row_it_is_read_from():
    """The owners whose devices were used: of a session by its device, an owner once however many
    of theirs were, and none of a session on no device, or on one that is not registered."""
    owner = col("owner_id", "net.devices")
    rows = {
        "net.sessions": [*ROWS["net.sessions"], ("s5", "Yes", 3, None, None, 1, "e", "d3")],
        "net.devices": [*ROWS["net.devices"], ("d4", 0.5, "u1"), ("d5", 1.0, "u5")],
    }
    asked = spec(distinct(owner), figure(col("hops"), "sum", "hops"))
    planned, got = answered(asked, rows=rows)
    assert got == [(2, 10 + 25 + 40 + 1 + 3)]
    assert planned.sql.count("COUNT(DISTINCT") == 1
    assert "net.devices.owner_id" in planned.explain
    # Of the rows a condition keeps, and by what the sessions are.
    yes = {"table": "net.sessions", "column": "vpn", "op": "=", "value": "Yes"}
    assert answered(spec(distinct(owner), filters=[yes]), rows=rows)[1] == [(1,)]
    assert answered(spec(distinct(owner, filters=[yes])), rows=rows)[1] == [(1,)]
    by_vpn = [{"table": "net.sessions", "column": "vpn", "label": "vpn"}]
    _, got = answered(spec(distinct(owner), dimensions=by_vpn), rows=rows)
    assert dict(got) == {"Yes": 1, "Suspected": 1, "No": 1, None: 0}
    # A number is a value as any other: two devices of one risk are one.
    risk = distinct(col("risk", "net.devices"))
    assert answered(spec(risk), rows=rows)[1] == [(2,)]


def test_the_different_values_of_the_row_s_own_column_are_that_column_s_figure():
    column_named = {"table": "net.sessions", "aggregation": "count_distinct", "label": "owners"}
    for name in ("device_id", "vpn", "hops", "session_id"):
        written = compile_plan(KNOWN, spec(distinct(col(name))), today_is=T)
        plain = compile_plan(KNOWN, spec(column_named | {"column": name}), today_is=T)
        assert (written.sql, written.notes) == (plain.sql, plain.notes), name


def test_values_alike_in_two_groups_are_never_added_up():
    """A share of the owners of all the groups together: one can be in two of them."""
    by_vpn = [{"table": "net.sessions", "column": "vpn", "label": "vpn"}]
    share = {"label": "share", "derive": {"op": "share", "of": 0}}
    for of in (col("owner_id", "net.devices"), col("device_id", "net.devices")):
        code, _ = refusal_of(spec(distinct(of), share, dimensions=by_vpn))
        assert code == "derive.not_additive"
    # Each session is one, as its own key says.
    assert answered(spec(distinct(col("session_id")), share, dimensions=by_vpn))[1]
    # A column named as that key is, of the row a session belongs to, is no key of the sessions.
    key = {"role": "dimension", "key_columns": ["session_id"], "key_verified": True}
    kept = [column("session_id", "string", "identifier")]
    named = snapshot(
        [
            SESSIONS.model_copy(update={"key_columns": ["session_id"], "key_verified": True}),
            table("net.devices", kept, **key),
        ],
        [join("net.sessions", "net.devices", ("device_id", "session_id"))],
    )
    of = col("session_id", "net.devices")
    assert refusal_of(spec(distinct(of), share, dimensions=by_vpn), named)[0] == code
    assert compile_plan(named, spec(distinct(of), dimensions=by_vpn), today_is=T).sql


def test_who_a_row_is_is_read_where_the_column_holds_no_one():
    """A device no owner is named for is its badge's (row_identities): two of them are two."""
    badged = DEVICES.model_copy(
        update={
            "columns": [*DEVICES.columns, column("badge", "string", "identifier")],
            "row_identities": [RowIdentity(column="owner_id", marker="-", instead="badge")],
        }
    )
    to_device = join("net.sessions", "net.devices", ("device_id", "device_id"))
    known = snapshot([SESSIONS, badged], [to_device])
    rows = ROWS | {"net.devices": [("d1", 0.5, "-", "b1"), ("d2", 0.25, "-", "b2")]}
    asked = spec(distinct(col("owner_id", "net.devices")))
    assert answered(asked, known, rows)[1] == [(2,)]
    assert differ(known, asked, rows).kind == "match"


def test_only_a_column_alone_is_counted_by_its_different_values():
    hops, owner = col("hops"), col("owner_id", "net.devices")
    code, params = refusal_of(spec(distinct(op("+", hops, num(1)))))
    said = {"measure": "owners", "aggregation": "count_distinct"}
    assert (code, params) == ("expression.aggregation", said)
    code, params = refusal_of(spec(distinct(owner, column="device_id")))
    assert (code, params) == ("expression.fields", {"measure": "owners", "fields": "column"})
    for unknown in (col("owner", "net.devices"), col("name", "net.owners")):
        with pytest.raises(PlanRefusal):
            compile_plan(KNOWN, spec(distinct(unknown)), today_is=T)


def test_each_field_an_expression_is_not_written_beside_is_named():
    hops = col("hops")
    day = {"table": "net.sessions", "column": "session_id"}
    for extra, named in [
        ({"column": "hops"}, "column"),
        ({"by": "session_id"}, "by"),
        ({"gap": {"by": "session_id", "per": "device_id"}}, "gap"),
        ({"between": {"start": day, "end": day}}, "between"),
        ({"divide_by": "net.sessions.hops"}, "divide_by"),
        ({"column": "hops", "by": "session_id"}, "column, by"),
    ]:
        # A metric to divide by, so the expression is what is refused.
        code, params = refusal_of(
            spec(figure(hops, "sum", "x", **extra)), expression_refused()[5][1]
        )
        assert (code, params) == ("expression.fields", {"measure": "x", "fields": named}), extra
    for agg in ("count", "p90", "first"):
        code, params = refusal_of(spec(figure(hops, agg, "x")))
        assert (code, params) == ("expression.aggregation", {"measure": "x", "aggregation": agg})
    for agg in ("sum", "avg", "min", "max", "median"):
        assert compile_plan(KNOWN, spec(figure(hops, agg, "x")), today_is=T).sql
    code, params = refusal_of(spec(figure(op("*", col("note"), num(2)), "sum", "x")))
    assert (code, params) == (
        "expression.not_number",
        {"measure": "x", "column": "note", "column_label": "note"},
    )
    metric_spec, known = expression_refused()[5]
    assert refusal_of(metric_spec, known) == ("expression.metric", {"measure": "x"})
    code, params = refusal_of(spec(figure(op("*", num(1e-30), num(1e-20)), "sum", "x")))
    assert (code, params) == ("expression.too_precise", {"measure": "x", "scale": "50"})
    # Of 38 places an exact total has them all; the mean of two in the middle would have one more.
    finest = op("*", num(1e-19), num(1e-19))
    assert compile_plan(KNOWN, spec(figure(finest, "sum", "x")), today_is=T).sql
    code, params = refusal_of(spec(figure(finest, "median", "x")))
    assert (code, params) == ("expression.too_precise", {"measure": "x", "scale": "39"})


def test_a_column_reached_two_ways_is_refused_at_its_place_in_the_expression():
    twice = table(
        "net.sessions",
        [
            column("hops", "bigint", "measure"),
            column("device_id", "string", "identifier"),
            column("spare_id", "string", "identifier"),
        ],
    )
    known = snapshot(
        [twice, DEVICES],
        [
            join("net.sessions", "net.devices", ("device_id", "device_id")),
            join("net.sessions", "net.devices", ("spare_id", "device_id")).model_copy(
                update={"id": "spare"}
            ),
        ],
    )
    tree = op("+", col("hops"), op("*", num(2), col("risk", "net.devices")))
    code, params = refusal_of(spec(figure(tree, "sum")), known)
    assert code == "path.ambiguous"
    assert params["field"] == "measures[0].expression.right.right"
    vpn = {
        "mapped": {
            "table": "net.devices",
            "column": "risk",
            "numbers": [{"value": "1", "number": 1}],
        }
    }
    code, params = refusal_of(spec(figure(op("-", vpn, num(1)), "sum")), known)
    assert (code, params["field"]) == ("path.ambiguous", "measures[0].expression.left")
    code, params = refusal_of(spec(distinct(col("owner_id", "net.devices"))), known)
    assert (code, params["field"]) == ("path.ambiguous", "measures[0].expression")
    # The join named (via) is the one read, for a column and for a mapped one.
    graded = DEVICES.model_copy(
        update={"columns": [*DEVICES.columns, column("grade", "string", "code", values=["A"])]}
    )
    known = known.model_copy(update={"tables": [twice, graded]})
    risk = {"column": {"table": "net.devices", "column": "risk", "via": ["spare"]}}
    grade = {
        "mapped": {
            "table": "net.devices",
            "column": "grade",
            "via": ["spare"],
            "numbers": [{"value": "A", "number": 1}],
        }
    }
    planned = compile_plan(known, spec(figure(op("+", risk, grade), "sum")), today_is=T)
    assert planned.sql.count(" JOIN ") == 1 and 'ON t0."spare_id" = t1."device_id"' in planned.sql


def test_an_expression_s_columns_are_read_and_its_figure_is_owed_a_note():
    from dataclasses import replace

    from core.query.plan.check import _read_columns, changes_meaning
    from core.query.plan.nodes import Aggregate, Empty, walk
    from core.query.plan.resolve import resolve
    from core.query.plan.single import plan_single

    tree = op("*", col("risk", "net.devices"), col("hops"))
    plan = plan_single(resolve(KNOWN, spec(figure(tree, "sum")), today=T))
    assert [c.name for c in _read_columns(plan)] == ["risk", "hops"]
    [m] = next(n for n in walk(plan) if isinstance(n, Aggregate)).measures
    assert changes_meaning(m)
    plain = replace(m, measure=replace(m.measure, expression=None), empty=Empty())
    assert not changes_meaning(plain)


# The parts, one at a time: each refusal's values, each type as Trino types it.


def bound(e: dict, known=KNOWN):
    return bound_expression(known, "net.sessions", Expression.model_validate(e), "m", "f")


def refused(e: dict, known=KNOWN) -> ResolveError:
    with pytest.raises(ResolveError) as got:
        bound(e, known)
    return got.value


def one_column(name: str, type_: str, values: list[str], **extra):
    t = table("net.sessions", [column(name, type_, "code", values=values, **extra)])
    return t, snapshot([t])


def on(name: str, *values: str) -> dict:
    numbers = [{"value": v, "number": 5} for v in values]
    return {"mapped": {"table": "net.sessions", "column": name, "numbers": numbers}}


def test_a_column_is_read_as_bound_and_a_number_as_written():
    assert bound(col("hops")) == bound_column(SESSIONS, "hops")
    assert bound(num(0.5)) == BoundNumber(Decimal("0.5"))
    risk = bound(col("risk", "net.devices"))
    assert risk.name == "risk" and [j.parent.id for j in risk.via] == ["net.devices"]


def test_a_column_of_no_number_is_refused_naming_it():
    error = refused(op("+", num(1), col("note")))
    assert error.code == "expression.not_number"
    assert error.params == {"measure": "m", "column": "note", "column_label": "note"}


def test_operands_are_bound_in_order_each_on_its_side():
    e = bound(op("-", col("hops"), mapped("vpn", {"Yes": 1})))
    assert isinstance(e, BoundArithmetic) and e.op == "-"
    assert e.left == bound_column(SESSIONS, "hops")
    assert isinstance(e.right, BoundMapped) and e.right.numbers == (("Yes", Decimal(1)),)
    assert e.right.otherwise == 0 and e.right.column.name == "vpn"
    assert bound(mapped("vpn", {"No": 2}, otherwise=None)).otherwise is None


def test_a_mapped_value_the_column_does_not_hold_is_refused_with_those_it_holds():
    error = refused(mapped("vpn", {"Yes": 1, "yes": 2}))
    assert error.code == "expression.value_unheld"
    assert error.params == {
        "measure": "m",
        "column": "vpn",
        "column_label": "vpn",
        "value": "yes",
        "held": "Yes, No, Suspected",
    }
    many = [f"v{i}" for i in range(30)]
    _, wide = one_column("tier", "string", many)
    assert refused(on("tier", "x"), wide).params["held"] == ", ".join(many[:20])


def test_a_column_of_no_measured_values_is_refused():
    error = refused(mapped("note", {"a": 1}))
    assert error.code == "expression.values_unmeasured"
    assert error.params == {"measure": "m", "column": "note", "column_label": "note"}


def test_a_mapped_value_is_one_of_the_column_s_type_and_a_number_by_its_value():
    _, levels = one_column("lvl", "bigint", ["1", "2", " 3 "])
    assert refused(on("lvl", "one"), levels).code == "filter.value_type"
    assert bound(on("lvl", "2.0"), levels).numbers == (("2.0", Decimal(5)),)
    assert bound(on("lvl", "3"), levels).numbers == (("3", Decimal(5)),)
    assert refused(on("lvl", "4"), levels).code == "expression.value_unheld"
    _, unread = one_column("lvl", "bigint", ["x"])
    assert refused(on("lvl", "1"), unread).code == "expression.value_unheld"
    _, odd = one_column("lvl", "bigint", ["x", "1"])
    assert bound(on("lvl", "1"), odd).numbers == (("1", Decimal(5)),)


def test_a_boolean_value_is_held_whatever_its_case_and_a_text_as_written():
    _, flags = one_column("ok", "boolean", ["true", "false"])
    assert bound(on("ok", "TRUE"), flags).numbers == (("TRUE", Decimal(5)),)
    _, upper = one_column("ok", "boolean", ["TRUE"])
    assert bound(on("ok", "true"), upper).numbers == (("true", Decimal(5)),)
    _, words = one_column("w", "string", ["Yes"])
    assert refused(on("w", "yes"), words).code == "expression.value_unheld"


def test_the_values_held_are_the_profile_s_and_a_whole_code_list_s():
    def coded(values: dict[str, str], listed: list[str]):
        domain = CodeDomain(
            id="d", table="net.codes", code_column="c", label_column=None, values=values
        )
        t = table("net.sessions", [column("c", "string", "code", values=listed, code_domain="d")])
        known = snapshot([t]).model_copy(update={"code_domains": [domain]})
        return held_values(known, bound_column(t, "c"))

    assert coded({"A": "a", "B": "b"}, ["B", "C"]) == ["B", "C", "A"]
    assert coded({}, []) is None
    assert coded({}, ["B"]) == ["B"]
    assert coded({"A": "a"}, []) == ["A"]
    assert coded({f"k{i}": "" for i in range(500)}, ["B"]) == ["B"]
    assert len(coded({f"k{i}": "" for i in range(499)}, [])) == 499
    t, _ = one_column("c", "string", ["Z"], code_domain="other")
    assert held_values(snapshot([t]), bound_column(t, "c")) == ["Z"]


def test_the_columns_mapped_values_and_divisions_an_expression_holds():
    tree = op("*", op("/", col("hops"), mapped("vpn", {"Yes": 1})), col("pattern"))
    e = bound(tree)
    assert [c.name for c in columns_of(e)] == ["hops", "vpn", "pattern"]
    assert [m.column.name for m in mapped_of(e)] == ["vpn"]
    assert [m.column.name for m in mapped_of(bound(op("+", num(1), tree)))] == ["vpn"]
    assert divides(e) and divides(bound(op("+", num(1), op("/", num(1), num(2)))))
    assert divides(bound(op("+", op("/", num(1), num(2)), num(1))))
    assert not divides(bound(op("*", col("hops"), num(2)))) and not divides(bound(col("hops")))
    assert list(columns_of(bound(num(1)))) == [] and list(mapped_of(bound(col("hops")))) == []


def test_the_digits_a_number_needs():
    assert [scale_of(Decimal(v)) for v in ("0.50", "20", "1E+2", "-0.125")] == [1, 0, 0, 3]
    digits = [digits_of(Decimal(v)) for v in ("0.5", "12.25", "-120", "1", "0.999", "-1")]
    assert digits == [2, 4, 3, 1, 4, 1]


def test_a_column_s_kind_as_its_type_says():
    assert column_kind("decimal(10,2)") == ("decimal", 2)
    assert column_kind("DECIMAL(10, 3)") == ("decimal", 3)
    assert column_kind("decimal(10)") == ("decimal", 0)
    assert column_kind("decimal") == ("decimal", 0)
    assert column_kind("decimal (10,3)") == ("decimal", 3)
    assert [column_kind(t) for t in ("double", "float", "real")] == [("double", 0)] * 3
    assert [column_kind(t) for t in ("bigint", "integer", "tinyint")] == [("integer", 0)] * 3
    assert numbers_kind([Decimal(2), Decimal(-3)]) == ("integer", 0)
    assert numbers_kind([Decimal(2), Decimal("0.25")]) == ("decimal", 2)
    assert numbers_kind([]) == ("integer", 0)


def kind(e: dict):
    return kind_of(bound(e), "m")


def test_a_computation_s_type_as_trino_types_it():
    assert kind(op("+", col("hops"), col("browsers"))) == ("integer", 0)
    assert kind(op("-", col("pattern"), num(0.125))) == ("decimal", 3)
    assert kind(op("+", col("hops"), col("pattern"))) == ("decimal", 2)
    assert kind(op("*", col("pattern"), num(0.25))) == ("decimal", 4)
    assert kind(op("*", col("pattern"), col("hops"))) == ("decimal", 2)
    assert kind(op("+", col("risk", "net.devices"), col("pattern"))) == ("double", 0)
    assert kind(op("*", col("pattern"), col("risk", "net.devices"))) == ("double", 0)
    assert kind(op("/", col("hops"), col("browsers"))) == ("double", 0)
    assert kind(mapped("vpn", {"Yes": 1}, otherwise=0.5)) == ("decimal", 1)
    assert kind(mapped("vpn", {"Yes": 1}, otherwise=None)) == ("integer", 0)
    assert sql_type_of(bound(col("hops")), "m") == "BIGINT"
    assert sql_type_of(bound(col("pattern")), "m") == "DECIMAL(38,2)"
    assert sql_type_of(bound(col("risk", "net.devices")), "m") == "DOUBLE"


def test_a_computation_past_what_a_decimal_holds_is_refused():
    with pytest.raises(ResolveError) as error:
        kind(op("*", num(1e-20), num(1e-19)))
    assert error.value.code == "expression.too_precise"
    assert error.value.params == {"measure": "m", "scale": "39"}
    assert kind(op("*", num(1e-19), num(1e-19))) == ("decimal", 38)
    with pytest.raises(ResolveError) as error:
        kind(num(1.5e-38))
    assert error.value.params == {"measure": "m", "scale": "38"}
    with pytest.raises(ResolveError):
        kind(mapped("vpn", {"Yes": 1}, otherwise=1.5e-38))
    with pytest.raises(ResolveError):
        kind(mapped("vpn", {"Yes": 1.5e-38}))
    assert kind(num(1e-37)) == ("decimal", 37)
    # Said of the measure at any depth of the expression, on either side.
    deep = op("*", num(1e-20), num(1e-19))
    for tree in (op("+", num(1), deep), op("+", deep, num(1))):
        with pytest.raises(ResolveError) as error:
            kind(tree)
        assert error.value.params == {"measure": "m", "scale": "39"}
    with pytest.raises(ResolveError) as error:
        sql_type_of(bound(deep), "m")
    assert error.value.params == {"measure": "m", "scale": "39"}


def _no_condition(c: object) -> exp.Expr:
    raise AssertionError(f"a condition in an expression of none: {c}")


def sql_of(e: dict, known=KNOWN) -> str:
    written = expression_sql(lambda c: exp.column(c.name), bound(e, known), _no_condition)
    return written.sql(dialect="trino")


def test_each_part_is_written_as_trino_computes_it_exactly():
    narrow = table(
        "net.sessions",
        [
            column(n, t, "measure")
            for n, t in (("a", "tinyint"), ("b", "smallint"), ("r", "real"), ("f", "float"))
        ],
    )
    known = snapshot([narrow])
    assert sql_of(col("a"), known) == "CAST(a AS BIGINT)"
    assert sql_of(col("b"), known) == "CAST(b AS BIGINT)"
    assert sql_of(col("r"), known) == "CAST(r AS DOUBLE)"
    assert sql_of(col("f"), known) == "CAST(f AS DOUBLE)"
    # Every number of a mapped column at one scale, its otherwise's too.
    assert sql_of(mapped("vpn", {"Yes": 1}, 0.5)) == (
        "CASE vpn WHEN 'Yes' THEN CAST('1.0' AS DECIMAL(2, 1)) "
        "ELSE CAST('0.5' AS DECIMAL(2, 1)) END"
    )
    # A number written in an exponent is written out in digits.
    assert sql_of(num(1e-7)) == "CAST('0.0000001' AS DECIMAL(8, 7))"
    assert sql_of(col("browsers")) == "CAST(browsers AS BIGINT)"
    assert [sql_of(col(n)) for n in ("hops", "pattern")] == ["hops", "pattern"]
    assert sql_of(col("risk", "net.devices")) == "risk"
    assert [sql_of(num(v)) for v in (-2, 20, 0)] == ["-2", "20", "0"]
    assert [sql_of(num(v)) for v in (0.25, -0.5, 12.5)] == [
        "CAST('0.25' AS DECIMAL(3, 2))",
        "CAST('-0.5' AS DECIMAL(2, 1))",
        "CAST('12.5' AS DECIMAL(3, 1))",
    ]
    assert sql_of(mapped("vpn", {"Yes": 1}, None)) == "CASE vpn WHEN 'Yes' THEN 1 END"
    assert sql_of(mapped("vpn", {"Yes": 1, "No": -0.25}, 2)) == (
        "CASE vpn WHEN 'Yes' THEN CAST('1.00' AS DECIMAL(3, 2)) WHEN 'No' THEN "
        "CAST('-0.25' AS DECIMAL(3, 2)) ELSE CAST('2.00' AS DECIMAL(3, 2)) END"
    )
    assert sql_of(mapped("vpn", {"Yes": -3}, -1)) == "CASE vpn WHEN 'Yes' THEN -3 ELSE -1 END"
    assert sql_of(op("/", col("hops"), num(20))) == (
        "CAST(hops AS DOUBLE) / NULLIF(CAST(20 AS DOUBLE), 0)"
    )
    assert sql_of(op("-", num(1), op("*", col("hops"), num(2)))) == "(1 - (hops * 2))"
    assert sql_of(op("+", col("hops"), num(1))) == "(hops + 1)"
    _, levels = one_column("lvl", "bigint", ["1", "2"])
    assert sql_of(on("lvl", "2"), levels) == "CASE lvl WHEN 2 THEN 5 END"


def test_the_formula_and_each_mapped_column_s_numbers_are_said():
    vpn = mapped("vpn", {"Yes": 1, "Suspected": 0.5})
    tree = op("-", op("*", vpn, num(-30)), op("/", vpn, mapped("cipher", {"Custom": 3}, None)))
    planned = compile_plan(KNOWN, spec(figure(tree, "avg", "lvl")), today_is=T)
    assert [
        (n.code, n.params) for n in planned.notes if n.code.startswith(("measure.", "expr"))
    ] == [
        (
            "measure.expression",
            {
                "measure": "lvl",
                "formula": "(sessions.vpn * -30) - (sessions.vpn / sessions.cipher)",
            },
        ),
        (
            "expression.mapped",
            {
                "measure": "lvl",
                "column": "sessions.vpn",
                "numbers": "Yes = 1, Suspected = 0.5",
                "otherwise": "0",
            },
        ),
        (
            "expression.mapped_unlisted",
            {"measure": "lvl", "column": "sessions.cipher", "numbers": "Custom = 3"},
        ),
        ("expression.divided", {"measure": "lvl"}),
    ]
    assert "m0=avg((sessions.vpn * -30) - (sessions.vpn / sessions.cipher))" in planned.explain
    plain = compile_plan(KNOWN, spec(figure(op("*", col("hops"), num(0.5)), "sum")), today_is=T)
    said = [(n.code, n.params) for n in plain.notes if n.code.startswith(("measure.", "expr"))]
    assert said == [("measure.expression", {"measure": "level", "formula": "sessions.hops * 0.5"})]
    one = compile_plan(KNOWN, spec(figure(col("hops"), "sum")), today_is=T)
    assert "m0=sum(sessions.hops)" in one.explain


def test_each_figure_is_declared_and_cast_as_its_aggregation_types_it():
    decimal, whole = op("*", col("pattern"), num(0.2)), op("+", col("hops"), num(1))
    for agg, e, declared, aggregated in [
        (
            "avg",
            decimal,
            "DOUBLE",
            "AVG(CAST((t0.\"pattern\" * CAST('0.2' AS DECIMAL(2, 1))) AS DOUBLE))",
        ),
        ("sum", decimal, "DECIMAL(38,3)", "SUM((t0.\"pattern\" * CAST('0.2' AS DECIMAL(2, 1))))"),
        ("max", decimal, "DECIMAL(38,3)", "MAX((t0.\"pattern\" * CAST('0.2' AS DECIMAL(2, 1))))"),
        ("sum", whole, "BIGINT", 'SUM((t0."hops" + 1))'),
        ("min", whole, "BIGINT", 'MIN((t0."hops" + 1))'),
        ("avg", whole, "DOUBLE", 'AVG((t0."hops" + 1))'),
    ]:
        planned = compile_plan(KNOWN, spec(figure(e, agg, "x")), today_is=T)
        assert f"Project outputs: m0 {declared}" in planned.explain, agg
        assert aggregated in planned.sql, agg


def test_a_daily_snapshot_s_column_in_an_expression_is_its_state_on_the_row_s_own_day():
    from test_plan_join_snapshot_day import ALIGNED, CHARS, HOLD, UNALIGNED, WEEK
    from test_query_semantics import compiled

    tree = op("*", col("qty", HOLD.id), col("level", CHARS.id))
    figure_of_each_row = {"table": HOLD.id, "aggregation": "sum", "label": "x", "expression": tree}
    asked = QuerySpec.model_validate(
        {
            "answerable": True,
            "measures": [figure_of_each_row],
            "period": WEEK.model_dump(mode="json"),
        }
    )
    with pytest.raises(PlanRefusal) as refused:
        compiled(UNALIGNED, asked)
    assert refused.value.code == "join.day_unmatched"
    assert compiled(ALIGNED, asked).sql


def test_a_number_written_in_an_exponent_is_said_in_digits():
    tiny = mapped("vpn", {"Yes": 1e-7}, 2e-7)
    planned = compile_plan(KNOWN, spec(figure(op("*", tiny, num(1e-7)), "sum")), today_is=T)
    said = {n.code: n.params for n in planned.notes}
    assert said["measure.expression"]["formula"] == "sessions.vpn * 0.0000001"
    assert said["expression.mapped"]["numbers"] == "Yes = 0.0000001"
    assert said["expression.mapped"]["otherwise"] == "0.0000002"


def test_square_root_is_a_row_expression_with_guarded_domain_and_stable_size():
    from core.query.spec import Expression

    diff = op("-", col("hops"), num(10))
    planned, values = answered(spec(figure({"sqrt": diff}), dimensions=BY_SESSION))
    assert dict(values) == {
        "s1": 0.0,
        "s2": pytest.approx(15**0.5),
        "s3": pytest.approx(30**0.5),
        "s4": None,
    }
    assert "SQRT(" in planned.sql.upper()
    root = Expression.model_validate({"sqrt": {"sqrt": col("hops")}})
    assert root.columns() == [("net.sessions", "hops")] and root.size() == 3
    with pytest.raises(ValidationError):
        Expression.model_validate({"sqrt": col("hops"), "number": 1})
    expression = col("hops")
    for _ in range(8):
        expression = {"sqrt": expression}
    nested, _ = answered(spec(figure(expression), dimensions=BY_SESSION))
    assert nested.sql.upper().count("SQRT(") == 8
    assert len(nested.sql) < 3500


def test_square_root_of_null_and_decimal_keeps_the_missing_row():
    _, values = answered(spec(figure({"sqrt": col("pattern")}), dimensions=BY_SESSION))
    assert dict(values) == {
        "s1": pytest.approx(12.5**0.5),
        "s2": pytest.approx(3.25**0.5),
        "s3": None,
        "s4": pytest.approx(0.1**0.5),
    }


def test_square_root_keeps_the_inner_table_and_the_order_of_aggregation_in_the_oracle():
    from oracle.engine import differ

    inner = op("*", col("hops"), col("risk", "net.devices"))
    planned = spec(figure({"sqrt": inner}, aggregation="avg"))
    got = differ(KNOWN, planned, ROWS)
    assert got.kind == "match", got
    # Row s3 has no device, so it contributes no value to this mean.
    assert got.actual[0][0] == pytest.approx(
        ((10 * 0.5) ** 0.5 + (25 * 0.25) ** 0.5 + (1 * 0.5) ** 0.5) / 3
    )


def test_root_preserves_positive_float_bits_and_omits_values_outside_its_domain():
    import math
    import struct

    source = table(
        "net.sessions",
        [
            column("session_id", "string", "identifier"),
            column("reading", "double", "measure"),
        ],
    )
    values = {
        "ordinary": 0.12345678901234567,
        "large": 1.7976931348623157e308,
        "tiny": 5e-324,
        "zero": 0.0,
        "negative_zero": -0.0,
        "negative": -1.0,
        "nan": float("nan"),
        "infinity": float("inf"),
        "negative_infinity": float("-inf"),
        "missing": None,
    }
    known = snapshot([source])
    single = {"sqrt": col("reading")}
    nested = {"sqrt": {"sqrt": single}}
    written = spec(
        figure(single, label="once"),
        figure(nested, label="nested"),
        dimensions=BY_SESSION,
    )
    _, rows = answered(written, known, {"net.sessions": list(values.items())})
    assert {name for name, *_ in rows} == set(values)
    for name, once, three in rows:
        x = values[name]
        if x is None or math.isnan(x) or x < 0:
            assert once is None and three is None
        else:
            assert struct.pack(">d", once) == struct.pack(">d", math.sqrt(x))
            assert struct.pack(">d", three) == struct.pack(">d", math.sqrt(math.sqrt(math.sqrt(x))))
