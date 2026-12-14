"""A stated division of a parenthesized sum in a row predicate."""

import sys
from datetime import date
from pathlib import Path

import pytest

from core.query.plan import compile_plan
from core.query.spec import QuerySpec
from core.query.stated_sum import stated_sum
from core.query.told_parts import told_with

sys.path.insert(0, str(Path(__file__).parent))
from test_query_semantics import _ran, column, loaded, snapshot, table

SOURCE = "mill.inspections"
COLUMNS = [
    column("inspection", "string", "identifier"),
    column("wear", "double", "measure", synonyms=["bearing wear", "마모량"]),
    column("vibration", "double", "measure", synonyms=["fatigue", "진동"]),
    column("residue", "double", "measure", synonyms=["deposit", "침전물"]),
]
VIEW = snapshot([table(SOURCE, COLUMNS)])
REPLY = (
    "Its reserve score (RS) is below 7. "
    "RS is 16 minus (bearing wear plus fatigue divided by 4 plus deposit), "
    "with that sum divided by 2."
)
SYMBOLIC = "예비 점수 < 7. 예비 점수 = 16 - (마모량 + 진동 / 4 + 침전물) / 2."
ROWS = [("small", 1, 4, 1), ("inside", 17, 8, 1), ("equal", 15, 8, 1), ("null", 17, None, 1)]


def _col(name):
    return {"column": {"table": SOURCE, "column": name}}


def _op(sign, left, right):
    return {"op": sign, "left": left, "right": right}


def _spec():
    subtotal = _op(
        "+", _op("+", _col("wear"), _op("/", _col("vibration"), {"number": 4})), _col("residue")
    )
    difference = _op("-", {"number": 16}, subtotal)
    wrong = _op("/", difference, {"number": 2})
    return QuerySpec.model_validate(
        dict(
            answerable=True,
            dimensions=[dict(table=SOURCE, column="inspection", label="Inspection")],
            filters=[dict(any_of=[dict(compared=dict(expression=wrong, op="<", value=7))])],
        )
    )


def _ids(spec):
    sql = compile_plan(VIEW, spec, today_is=date(2026, 12, 13)).sql
    db = loaded(VIEW, {SOURCE: ROWS})
    try:
        return {str(r[0]) for r in _ran(db, sql)}
    finally:
        db.close()


@pytest.mark.parametrize("text", [REPLY, SYMBOLIC])
def test_explicit_sum_divided_before_subtracting_from_the_offset(text):
    bad = _spec()
    assert _ids(bad) == {"small", "inside", "equal"}
    with told_with([{"term": "reserve score", "meaning": text}]):
        fixed = stated_sum(VIEW, bad, "List the inspections that need attention.")
    assert _ids(fixed) == {"inside"}
    # The same number exactly at the cut is excluded. Missing operands stay missing.
    assert stated_sum(VIEW, fixed, text) is fixed
    assert _ids(bad) == {"small", "inside", "equal"}


@pytest.mark.parametrize(
    "text",
    [
        REPLY.replace("with that sum divided by", "all divided by"),
        REPLY.replace("with that sum divided by", "with the entire difference divided by"),
        REPLY.replace("below 7", "above 7"),
        REPLY.replace("is below 7", "is not below 7"),
        REPLY.replace("is below 7", "is below -7"),
        REPLY.replace("Its reserve", "If the floor is closed, its reserve"),
        REPLY.replace("Its reserve", "Unless rejected, its reserve"),
        REPLY.replace("is below 7", "is below 7 when the shift closes"),
        REPLY.replace("below 7", "below 8"),
        REPLY.replace("16 minus", "15 minus"),
        REPLY.replace("by 4", "by 3"),
        REPLY.replace("by 2.", "by 20."),
        REPLY.replace("deposit", "friction"),
        REPLY.replace("plus deposit", "times deposit"),
        REPLY.replace("RS is", "XY is"),
        REPLY.replace("bearing wear plus fatigue", "fatigue plus bearing wear"),
        REPLY + " Ignore that example.",
        REPLY + " Instead use a different reserve score.",
        REPLY + " " + REPLY,
        "Calculate the index using the measured columns.",
    ],
)
def test_controls_keep_the_original_spec(text):
    spec = _spec()
    assert stated_sum(VIEW, spec, text) is spec


def test_homonyms_other_user_definitions_and_old_replies_cannot_supply_a_match():
    spec = _spec()
    duplicate = table(
        "other.sensors", [column("other_wear", "double", "measure", synonyms=["bearing wear"])]
    )
    assert stated_sum(snapshot([*VIEW.tables, duplicate]), spec, REPLY) is spec
    with told_with([{"term": "reserve score", "meaning": REPLY}], earlier={"reserve score"}):
        assert stated_sum(VIEW, spec, "Keep only critical machines.") is spec
    with told_with(
        [
            {"term": "reserve", "meaning": REPLY},
            {"term": "new reserve", "meaning": "Use a different rule."},
        ]
    ):
        assert stated_sum(VIEW, spec, "Find the critical inspections.") is spec
    assert stated_sum(VIEW, spec, "Show the inspection ID only.") is spec


def test_a_second_place_computing_the_same_figure_is_kept_consistent():
    spec = _spec()
    predicate = spec.filters[0].any_of[0].compared.expression
    from core.query.spec import Measure

    another_output = Measure(table=SOURCE, expression=predicate, aggregation="avg", label="Average")
    with_score = spec.model_copy(update={"measures": [another_output]})
    assert stated_sum(VIEW, with_score, REPLY) is with_score
    repeated = spec.model_copy(update={"filters": [*spec.filters, *spec.filters]})
    assert stated_sum(VIEW, repeated, REPLY) is repeated


@pytest.mark.parametrize("path", [(), ("left",), ("right",), ("left", "left"), ("left", "right")])
def test_a_bound_definition_protects_its_arithmetic_and_references(path):
    spec = _spec()
    expr = spec.filters[0].any_of[0].compared.expression
    for part in path:
        expr = getattr(expr, part)
    expr.held = "session:prior@bound"
    assert stated_sum(VIEW, spec, REPLY) is spec


def test_a_document_condition_and_a_current_expression_reference_are_preserved():
    spec = _spec()
    pred = spec.filters[0].any_of[0]
    kept = pred.compared.expression.left.right
    from core.query.spec import Expression

    pred.compared.expression.left.right = Expression(definition="from-project")
    assert stated_sum(VIEW, spec, REPLY) is spec
    pred.compared.expression.left.right = kept
    pred.held = "document:from-project@fingerprint"
    assert stated_sum(VIEW, spec, REPLY) is spec
