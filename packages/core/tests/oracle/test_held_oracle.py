"""Held definitions (core.query.held) through the oracle: a spec referring to definitions by
id, compiled as plan/held places them, answers as the interpreter counts it with its own
substitution of them (interpreter.substituted); and the relations that hold whatever the
data: tagging changes no rows, a definition's commuted operands none either, its weights
swapped or its comparison flipped other rows on data of distinct values, and a placed
spec collapsed refers to what was written. A document's calculation over many rows is counted
on the rows its reference says, each figure of it: alone in a question, what it is of a
question asking those conditions of everything.

    KNORIA_ORACLE=1 KNORIA_ORACLE_EXAMPLES=10000 mise exec -- uv run pytest \\
        packages/core/tests/oracle/test_held_oracle.py -m oracle -s
"""

import os
from collections import Counter

import pytest

from core.query.plan.held import collapsed, placed, referenced
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    Measure,
    QuerySpec,
)
from oracle.engine import Refused, Unplanned, compare, differ, execute
from oracle.generator import (
    CALCULATION_ROWS,
    CALCULATIONS,
    HELD_KINDS,
    PAY,
    RandomChooser,
    calculation_example,
    expression_world,
    held_definition,
    held_example,
)
from oracle.interpreter import Answer, _same_rows, interpret

ON = os.environ.get("KNORIA_ORACLE") == "1"
N = int(os.environ.get("KNORIA_ORACLE_EXAMPLES", "1000"))
SEED = int(os.environ.get("KNORIA_ORACLE_SEED", "0"))

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not ON, reason="the oracle runs with KNORIA_ORACLE=1"),
]


def _rows(answer: Answer) -> list[tuple]:
    return [r.values for r in answer.rows]


@pytest.mark.parametrize("kind", HELD_KINDS)
def test_a_spec_referring_to_held_definitions_answers_as_the_interpreter_substitutes_them(kind):
    """Compiling placed(spec, H) equals interpreting (spec, H), the interpreter reading the
    references by its own substitution, not plan/held's."""
    kinds: Counter = Counter()
    wrong = []
    n = max(100, N // 10)
    for i in range(n):
        ex, held = held_example(RandomChooser(SEED * 1_000_003 + i), kind)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows, held)
        kinds[out.kind] += 1
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unplanned"):
            wrong.append((i, out.kind, out.detail[:200]))
    print(kind, dict(kinds))
    assert kinds["match"] >= n * 3 // 4, dict(kinds)
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("kind", HELD_KINDS)
def test_tagging_changes_no_rows_and_a_placed_spec_collapsed_is_the_one_written(kind):
    for i in range(max(50, N // 20)):
        ex, held = held_example(RandomChooser(SEED * 1_000_003 + i), kind)
        put = placed(ex.spec, held).spec
        # The expanded, tagged nodes read as their definitions: the same answer.
        assert compare(
            interpret(ex.world.snapshot, ex.spec, ex.world.rows, held=held),
            _rows(interpret(ex.world.snapshot, put, ex.world.rows)),
        ) in (None,), i
        assert referenced(collapsed(put)) == referenced(ex.spec), i
        assert collapsed(put) == ex.spec, i


# Data of distinct values: each purchase's amount below 50, its count from 100, so two
# weightings of them differ on every row, and its amounts each once, one compared exactly.


def _distinct(seed: int):
    c = RandomChooser(seed)
    w = expression_world(c)
    names = [col.name for col in w.snapshot.table(PAY).columns]
    amt, qty = names.index("amt"), names.index("qty")
    amounts = c.r.sample(range(1, 50), len(w.rows[PAY]))
    rows = []
    for k, r in enumerate(w.rows[PAY]):
        row = list(r)
        row[amt], row[qty] = float(amounts[k]), 100 + k
        rows.append(tuple(row))
    w.rows[PAY] = rows
    return w, amounts


def _own(name: str) -> Expression:
    return Expression(column=ColumnRef(table=PAY, column=name))


def _weighted(a: float, b: float, *, commuted: bool = False) -> Expression:
    first = Expression(op="*", left=Expression(number=a), right=_own("amt"))
    second = Expression(op="*", left=Expression(number=b), right=_own("qty"))
    if commuted:
        first = Expression(op="*", left=_own("amt"), right=Expression(number=a))
        return Expression(op="+", left=second, right=first)
    return Expression(op="+", left=first, right=second)


def _by_player(figure_id: str | None = None, condition_id: str | None = None) -> QuerySpec:
    measure = (
        Measure(
            table=PAY,
            aggregation="sum",
            label="score",
            expression=Expression(definition=figure_id),
        )
        if figure_id
        else Measure(table=PAY, aggregation="count", label="n")
    )
    return QuerySpec(
        answerable=True,
        measures=[measure],
        filters=[ConditionTree(definition=condition_id)] if condition_id else [],
        dimensions=[Dimension(table=PAY, column="player_id", label="player")],
    )


def _both(w, spec: QuerySpec, d) -> tuple[list[tuple], list[tuple]]:
    """The interpreter's rows and the compiled rows of `spec` with `d` held."""
    held = {d.id: d}
    expected = interpret(w.snapshot, spec, w.rows, held=held)
    actual, _, _ = execute(w.snapshot, placed(spec, held).spec, w.rows)
    assert compare(expected, actual) is None
    return sorted(_rows(expected), key=repr), sorted(actual, key=repr)


def test_commuted_operands_change_no_rows_swapped_weights_change_them():
    ran = 0
    for i in range(max(30, N // 30)):
        w, _ = _distinct(SEED * 1_000_003 + i)
        spec = _by_player(held_definition("score", figure=_weighted(0.6, 0.4)).id)
        told = _both(w, spec, held_definition("score", figure=_weighted(0.6, 0.4)))
        if not told[0]:
            continue  # no purchase its rules keep: nothing to tell apart
        ran += 1
        commuted = held_definition("score", figure=_weighted(0.6, 0.4, commuted=True))
        assert _both(w, spec, commuted) == told, i
        swapped = held_definition("score", figure=_weighted(0.4, 0.6))
        other = _both(w, spec, swapped)
        assert other[0] != told[0] and other[1] != told[1], i
    assert ran >= max(30, N // 30) // 2


def _held_on_amount(op: str, value: str):
    return held_definition("high", condition=Condition(table=PAY, column="amt", op=op, value=value))


@pytest.mark.parametrize(("one", "flipped"), [(">", ">="), ("<", "<="), ("<=", "<"), (">=", ">")])
def test_a_flipped_comparison_keeps_other_rows(one, flipped):
    ran = 0
    for i in range(max(30, N // 30)):
        w, amounts = _distinct(SEED * 1_000_003 + i)
        spec = _by_player(condition_id=_held_on_amount(one, "0").id)
        # An amount of a purchase its rules keep: the one row each flip tells apart.
        kept = [str(a) for a in amounts if _both(w, spec, _held_on_amount("=", str(a)))[0]]
        if not kept:
            continue
        ran += 1
        value = RandomChooser(i).pick(kept)
        told = _both(w, spec, _held_on_amount(one, value))
        other = _both(w, spec, _held_on_amount(flipped, value))
        assert told[0] != other[0] and told[1] != other[1], i
    assert ran >= max(30, N // 30) // 2


# A document's calculation over many rows, on the rows its reference says.


@pytest.mark.parametrize("said", CALCULATION_ROWS)
def test_a_calculation_answers_on_the_rows_said_beside_it_as_the_interpreter_writes_it(said):
    kinds: Counter = Counter()
    features: Counter = Counter()
    wrong = []
    n = max(100, N // 10)
    for i in range(n):
        ex, held = calculation_example(RandomChooser(SEED * 1_000_003 + i), None, said)
        out = differ(ex.world.snapshot, ex.spec, ex.world.rows, held)
        kinds[out.kind] += 1
        features.update(ex.features if out.kind == "match" else ())
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unsupported"):
            wrong.append((i, out.kind, out.detail[:200]))
        if said != "altered":
            put = placed(ex.spec, held).spec
            again = said != "again" and _own_conditions_said(ex.spec, held)
            assert said == "again" or again or collapsed(put) == ex.spec, i
            assert placed(put, held).spec == put, i
    print(said, dict(kinds))
    assert not wrong, wrong[:5]
    if said == "altered":
        # A number the definition does not say: neither answers it, nor the definition's own.
        assert kinds == {"refused_both": n}
        return
    assert kinds["match"] >= n // 3, dict(kinds)
    for kind in CALCULATIONS:
        # No player's window reaches a login's rows: the two tables' figures take none.
        assert bool(features[f"calculation.{kind}"]) == ((said, kind) != ("window", "apart")), kind
    assert features["calculation.beside_a_figure"] and features["calculation.over"]
    assert said in ("none", "again") or features["calculation.beside_all"]


def _own_conditions_said(spec: QuerySpec, held) -> bool:
    """Whether a reference says a condition its definition has already, by any writing of its
    values: written back without."""

    def kept(measures) -> list:
        found = [c for m in measures for c in m.filters]
        return [_same_rows(c.model_dump(mode="json", exclude_defaults=True)) for c in found]

    own = kept(m for d in held.values() for m in d.measures)
    asked = (spec.over or spec).measures
    return any(c in own for c in kept(m for m in asked if m.definition))


def test_a_calculation_of_some_rows_is_the_one_of_a_question_asking_only_those():
    """No row left out of its denominator, nor of a second table's figure: whatever the data."""
    ran = 0
    for i in range(max(200, N // 5)):
        ex, held = calculation_example(RandomChooser(SEED * 1_000_003 + i), None, "filters")
        asked = ex.spec.over or ex.spec
        reference = next(m for m in asked.measures if m.definition and m.filters)
        if _own_conditions_said(ex.spec, held):
            continue
        beside = QuerySpec(answerable=True, measures=[reference], period=asked.period)
        whole = beside.model_copy(
            update={
                "measures": [reference.model_copy(update={"filters": []})],
                "filters": reference.filters,
            }
        )
        try:
            one, other = (
                execute(ex.world.snapshot, placed(s, held).spec, ex.world.rows)[0]
                for s in (beside, whole)
            )
        except Refused, Unplanned:
            continue
        ran += 1
        assert [r[0] for r in one] == pytest.approx([r[0] for r in other]), i
    assert ran >= max(200, N // 5) // 2
