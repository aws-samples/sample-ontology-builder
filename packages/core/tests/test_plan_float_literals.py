"""The compiler's existing REAL literal promotions, checked apart from the oracle."""

import pytest
from test_query_semantics import TODAY, column, loaded, snapshot, table
from trino_duckdb import to_duckdb

from core.query.plan import compile_plan
from core.query.spec import Condition, Measure, QuerySpec

# Signed literals may render in another form. These are hand-computed counts over
# the stored binary32 rows below, not an oracle rule or an Athena recording.
CASES = [
    ("0.1", (1, 6, 7)),
    ("1e-1", (0, 6, 6)),
    ("+1E-1", (0, 6, 6)),
    ("-0.1", (1, 2, 3)),
    ("-1e-1", (1, 2, 3)),
    ("0.0000001", (1, 5, 6)),
    ("1e-7", (0, 5, 5)),
    ("-0.0000001", (0, 4, 4)),
    ("-1e-7", (0, 4, 4)),
    ("0.5", (1, 8, 9)),
    ("5e-1", (1, 8, 9)),
    ("-5E-1", (1, 0, 1)),
]


@pytest.mark.parametrize("kind", ["real", "float"])
@pytest.mark.parametrize(("op", "index"), [("=", 0), ("<", 1), ("<=", 2), ("in", 0)])
@pytest.mark.parametrize(("literal", "counts"), CASES)
def test_real_literal_coercion_keeps_the_existing_compiled_answer(kind, op, index, literal, counts):
    amounts = table("dw.amounts", [column("amount", kind, "measure")])
    knowledge = snapshot([amounts])
    spec = QuerySpec(
        answerable=True,
        measures=[Measure(table=amounts.id, aggregation="count", label="count")],
        filters=[
            Condition(
                table=amounts.id,
                column="amount",
                op=op,
                value=[literal] if op == "in" else literal,
            )
        ],
    )
    values = [-0.5, -0.2, -0.1, -0.0000001, 0.0, 0.0000001, 0.1, 0.2, 0.5, None]
    plan = compile_plan(knowledge, spec, today_is=TODAY)
    with loaded(knowledge, {amounts.id: [(value,) for value in values]}) as db:
        assert db.sql(to_duckdb(plan.sql)).fetchall() == [(counts[index],)]
