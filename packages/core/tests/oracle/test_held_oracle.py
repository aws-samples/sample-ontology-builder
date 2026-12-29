"""Held definitions (core.query.held) through the oracle: a spec referring to definitions by
id, compiled as plan/held places them, answers as the interpreter counts it with its own
substitution of them (interpreter.substituted); and the relations that hold whatever the
data: tagging changes no rows, a definition's commuted operands none either, its weights
swapped or its comparison flipped other rows on data of distinct values, and a placed
spec collapsed refers to what was written. A document's calculation over many rows is counted
on the rows its reference says, each figure of it: alone in a question, what it is of a
question asking those conditions of everything; what of them is left out as the calculation's
own is so on the data, and moves no other figure.

    KNORIA_ORACLE=1 KNORIA_ORACLE_EXAMPLES=10000 mise exec -- uv run pytest \\
        packages/core/tests/oracle/test_held_oracle.py -m oracle -s
"""

import os
from collections import Counter

import pytest

from core.query.plan.errors import Unsupported
from core.query.plan.held import collapsed, placed, referenced
from core.query.restated_rows import BESIDE, CONSTANT, UNSETTLED, rows_read
from core.query.spec import (
    ColumnRef,
    Condition,
    ConditionTree,
    Dimension,
    Expression,
    Measure,
    QuerySpec,
    RowsIn,
)
from oracle.engine import Refused, Unplanned, as_placed, compare, differ, execute, same
from oracle.generator import (
    CALCULATION_ROWS,
    CALCULATIONS,
    HELD_KINDS,
    NAMED,
    PAY,
    THINGS,
    RandomChooser,
    calculation_example,
    expression_world,
    held_definition,
    held_example,
    in_its_numbers,
    named_example,
    things_example,
)
from oracle.interpreter import Answer, Undefined, interpret
from oracle.said_rows import asks_all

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
    n, deep = max(50, N // 20), 0
    for i in range(n):
        ex, held = held_example(RandomChooser(SEED * 1_000_003 + i), kind)
        put = placed(ex.spec, held).spec
        assert referenced(collapsed(put)) == referenced(ex.spec), i
        assert collapsed(put) == ex.spec, i
        asked = interpret(ex.world.snapshot, ex.spec, ex.world.rows, held=held)
        try:
            read = interpret(ex.world.snapshot, put, ex.world.rows)
        except Undefined as refused:
            # The rows of a class written out within the question's own groups are more than
            # a spec holds: the compiler refuses them too, and counts no others.
            assert kind in ("class_rows", "elapsed_classes"), i
            assert refused.code == "condition.too_deep", i
            with pytest.raises(Refused):
                execute(ex.world.snapshot, put, ex.world.rows)
            deep += 1
            continue
        # The expanded, tagged nodes read as their definitions: the same answer. The rows of
        # a breakdown by labels are in no order here (the SQL's are: `compare`).
        if read.order == asked.order == "labels":
            assert Counter(map(repr, _rows(asked))) == Counter(map(repr, _rows(read))), i
        else:
            assert compare(asked, _rows(read)) is None, i
    assert deep <= n // 10, deep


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


# A document's definition of the many rows of each thing (definition table held.things).

# What the interpreter does not answer, whatever a definition says: rows elsewhere of a row
# that names no player of its own or no date, one figure asked twice, days before the data.
APART = {"rows_in.subject", "rows_in.time", "measures.twice", "over.uncovered_period"}
# Another path's: the rows a definition leaves to the question's days, where the question says
# them by a condition on some other date and by no period (definition table days.said).
ELSEWHERE = "days.said_elsewhere"
# Sent back to the writer: a condition beside a calculation that leaves its figure one value,
# or that may be one its own rows already have (query/restated_rows.py).
SENT_BACK = {"held.rows_constant", "held.rows_unsettled"}


def _in_any_order(spec: QuerySpec) -> QuerySpec:
    """`spec` with the conditions that all have to hold listed in one order, none in a group of
    its own: a reference taken out again stands after the others, and asks the same."""

    def apart(items: list) -> list:
        return [
            y
            for x in items
            for y in (apart(x.all_of) if isinstance(x, ConditionTree) and x.all_of else [x])
        ]

    def ordered(holder):
        return holder.model_copy(update={"filters": sorted(apart(holder.filters), key=repr)})

    return ordered(spec.model_copy(update={"measures": [ordered(m) for m in spec.measures]}))


@pytest.mark.parametrize("kind", THINGS)
def test_a_definition_of_each_things_rows_answers_as_the_interpreter_reads_it(kind):
    """The players a document calls by a word, and a number made of each one's own, as the
    interpreter writes them in their place by itself (interpreter D51), whatever is asked
    beside them; and a spec placed is the one written, placed again the same."""
    kinds: Counter = Counter()
    codes: Counter = Counter()
    wrong = []
    n = max(100, N // 5)
    calculated = kind == "beside" or kind.startswith("each")
    for i in range(n):
        ex, held = things_example(RandomChooser(SEED * 1_000_003 + i), kind)
        snapshot = ex.world.snapshot
        out = differ(snapshot, ex.spec, ex.world.rows, held)
        kinds[out.kind] += 1
        code = out.undefined or out.refusal.split(":")[0]
        codes[code] += 1
        if (
            out.kind in ("mismatch", "compiled_undefined", "crash")
            or (out.kind == "uncovered" and code not in {*APART, ELSEWHERE})
            or (out.kind == "unsupported" and not (calculated and code in SENT_BACK))
        ):
            wrong.append((i, out.kind, code, out.detail[:200]))
        if code == ELSEWHERE:
            with pytest.raises(Unsupported):
                placed(ex.spec, held, snapshot=snapshot)
            continue
        found = placed(ex.spec, held, snapshot=snapshot)
        if found.undated:
            assert found.spec == ex.spec and out.undefined == "held.rows_undated", i
            continue
        put = found.spec
        assert referenced(put) == referenced(collapsed(put)), i
        assert _in_any_order(collapsed(put)) == _in_any_order(ex.spec), i
        assert placed(put, held, snapshot=snapshot).spec == put, i
    print(kind, dict(kinds), dict(codes))
    assert not wrong, wrong[:5]
    assert kinds["match"] >= n // 2, dict(kinds)
    # A figure of conditions of its own beside its players' rows, by the days of a calendar or
    # counted again, is a later path's (definition table over.inner_cut).
    assert kinds["unplanned"] <= n // 10, dict(kinds)
    if kind == "days":
        assert codes["held.rows_undated"] >= n // 50, dict(codes)


def test_the_things_a_definition_keeps_and_those_it_leaves_out_are_all_of_them():
    """Of the players, those with the rows a document says and those without: each player is one
    of the two, whatever the data hold. No interpreter: the count of all is the sum."""
    ran = 0
    n = max(100, N // 10)
    for i in range(n):
        ex, held = things_example(RandomChooser(SEED * 1_000_003 + i), "others")
        [d] = held.values()
        by = ConditionTree(definition=d.id)
        count = Measure(table=d.table, aggregation="count", label="n")
        counts = []
        for conditions in ([], [by], [ConditionTree(none_of=[by])]):
            spec = QuerySpec(answerable=True, measures=[count], filters=conditions)
            try:
                [[found]], *_ = execute(ex.world.snapshot, placed(spec, held).spec, ex.world.rows)
            except Refused:
                break  # what a snapshot's days repeat, added up (rows_in.having_days)
            counts.append(found)
        else:
            every, kept, others = counts
            assert every == kept + others, (i, counts)
            ran += 1
    assert ran >= n // 2, ran


# A document's calculation over many rows, on the rows its reference says.


@pytest.mark.parametrize("said", CALCULATION_ROWS)
def test_a_calculation_answers_on_the_rows_said_of_it_as_the_interpreter_reads_them(said):
    """What is said beside a calculation or of the whole question is the calculation's own said
    again, a narrowing, or sent back: as the interpreter reads it on every row there may be
    (oracle/said_rows.py), and then the same numbers."""
    kinds: Counter = Counter()
    features: Counter = Counter()
    readings: Counter = Counter()
    wrong = []
    n = max(100, N // 10)
    for i in range(n):
        ex, held = calculation_example(RandomChooser(SEED * 1_000_003 + i), None, said)
        snapshot = ex.world.snapshot
        out = differ(snapshot, ex.spec, ex.world.rows, held)
        kinds[out.kind] += 1
        features.update(ex.features if out.kind == "match" else ())
        if out.kind in ("mismatch", "compiled_undefined", "crash", "unsupported"):
            wrong.append((i, out.kind, out.detail[:200]))
        if said == "altered":
            continue
        read = rows_read(snapshot, ex.spec, held, "")
        readings.update({u.code for u in read.unsettled} or {"own" if read.notes else "narrowed"})
        if not read.unsettled:
            # Stored placed, it is what was read, and is so again.
            put = as_placed(snapshot, ex.spec, held)
            assert collapsed(put) == read.spec, i
            assert as_placed(snapshot, put, held) == put, i
    print(said, dict(kinds), dict(readings))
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
    assert said in ("none", "asked") or features["calculation.beside_all"]
    if said in ("again", "asked"):
        assert features["calculation.beside_another"] or said == "again"
        for reading in ("own", "narrowed", UNSETTLED, CONSTANT):
            assert readings[reading] >= n // 50, dict(readings)


def _examples(n: int, *said: str, kind: str | None = None):
    """Examples of a calculation, each with what is read of the rows said of it: those read."""
    for i in range(n):
        c = RandomChooser(SEED * 1_000_003 + i)
        ex, held = calculation_example(c, kind, said[i % len(said)])
        read = rows_read(ex.world.snapshot, ex.spec, held, "")
        if not read.unsettled:
            yield i, ex, held, read


def _numbers(ex, spec: QuerySpec, held) -> list[tuple] | None:
    """The compiled answer, or None where it is refused or not planned."""
    try:
        return execute(ex.world.snapshot, as_placed(ex.world.snapshot, spec, held), ex.world.rows)[
            0
        ]
    except Refused, Unplanned:
        return None


def test_a_calculation_of_some_rows_is_the_one_of_a_question_asking_only_those():
    """No row left out of its denominator, nor of a second table's figure: whatever the data."""
    ran, n = 0, max(300, N // 4)
    for i, ex, held, _ in _examples(n, "filters", "again"):
        asked = ex.spec.over or ex.spec
        reference = next(m for m in asked.measures if m.definition)
        if not reference.filters:
            continue
        beside = QuerySpec(
            answerable=True,
            measures=[reference.model_copy(update={"rows_in": []})],
            period=asked.period,
        )
        whole = beside.model_copy(
            update={
                "measures": [reference.model_copy(update={"filters": [], "rows_in": []})],
                "filters": reference.filters,
            }
        )
        one, other = (_numbers(ex, spec, held) for spec in (beside, whole))
        if one is None or other is None:
            continue
        ran += 1
        assert [r[0] for r in one] == pytest.approx([r[0] for r in other]), i
    assert ran >= n // 3


def _rows_of(ex, figure: Measure, said: list) -> int:
    """How many rows `figure` counts of those `said` keeps, on the data."""
    counted = Measure(
        table=PAY,
        aggregation="count",
        label="n",
        filters=[*figure.filters, *(x for x in said if not isinstance(x, RowsIn))],
        rows_in=[*figure.rows_in, *(x for x in said if isinstance(x, RowsIn))],
    )
    asks = QuerySpec(answerable=True, measures=[counted])
    return interpret(ex.world.snapshot, asks, ex.world.rows).rows[0].values[0]


def test_what_is_left_out_is_the_calculations_own_on_the_rows_there_are():
    """Held to all that is said, both figures of a share count the rows its narrower does on
    what of it is not left out: on data of no value and of values listed nowhere too."""
    ran, n = 0, max(600, N // 2)
    for i, ex, held, read in _examples(n, "again", "asked", kind="rate"):
        asked, left = ex.spec.over or ex.spec, read.spec.over or read.spec
        for m, after in zip(asked.measures, left.measures, strict=True):
            if m.definition is None:
                continue
            said, rest = (
                [*asks_all([*x.filters, *x.rows_in, *y.filters])]
                for x, y in ((m, asked), (after, left))
            )
            if len(said) == len(rest):
                continue  # moved beside it, or as it was
            ran += 1
            both = [_rows_of(ex, figure, said) for figure in held[m.definition].measures[:2]]
            narrower = [_rows_of(ex, figure, rest) for figure in held[m.definition].measures[:2]]
            assert both in ([rows, rows] for rows in narrower), i
    assert ran >= n // 20


def test_a_figure_beside_a_calculation_is_as_it_is_in_a_question_of_its_own():
    """A condition of the whole question that is the calculation's own is the figure's beside
    it: the same number, by the same groups, one of no row of it with none."""
    ran, n = 0, max(600, N // 2)
    for i, ex, held, read in _examples(n, "asked"):
        at = next((k for k, m in enumerate(ex.spec.measures) if m.definition is None), None)
        if ex.spec.over or at is None or not read.notes:
            continue
        got = _numbers(ex, ex.spec, held)
        if got is None:
            continue
        ran += 1
        alone = ex.spec.model_copy(update={"measures": [ex.spec.measures[at]], "sort": None})
        expected = interpret(ex.world.snapshot, alone, ex.world.rows)
        k = expected.keys
        found = {r[:k]: r[k + at] for r in got}
        for r in expected.rows:
            assert same(r.values[k], found.pop(r.values[:k])), i
        assert not any(found.values()), i
    assert ran >= n // 50


def _alike(a: list[tuple], b: list[tuple], groups: int, *, less: bool) -> bool:
    """The same rows of so many groups, a sum of nothing and one of zeros alike, and (`less`)
    what is taken from another: which of the two a group of no such row gives is how the number
    is written, not what it counts."""

    def alike(x: tuple, y: tuple) -> bool:
        return all(
            same(p, q) or (k >= groups and (not (p or q) or (less and None in (p, q))))
            for k, (p, q) in enumerate(zip(x, y, strict=True))
        )

    left = list(b)
    for x in a:
        if (hit := next((k for k, y in enumerate(left) if alike(x, y)), None)) is None:
            return False
        left.pop(hit)
    return not left


def test_a_condition_in_a_figures_number_is_read_as_one_beside_the_figure():
    """The count of the paid, the sum of 1 where paid, else 0, and, over the count of all, the
    average of that: what is said beside any of them is read alike, and they are one number."""
    readings: Counter = Counter()
    n = max(600, N // 2)
    for i in range(n):
        c = RandomChooser(SEED * 1_000_003 + i)
        ex, held = calculation_example(c, None, c.pick(["none", "filters", "again", "asked"]))
        w = ex.world
        other = {
            k: d.model_copy(update={"measures": in_its_numbers(c, w, d.measures) or d.measures})
            for k, d in held.items()
        }
        if other == held:
            continue
        one, two = (rows_read(w.snapshot, ex.spec, by, "") for by in (held, other))
        assert [(u.at, u.code, u.said) for u in one.unsettled] == [
            (u.at, u.code, u.said) for u in two.unsettled
        ], i
        assert (one.spec, one.notes) == (two.spec, two.notes), i
        readings.update({u.code for u in one.unsettled} or {"own" if one.notes else "narrowed"})
        if ex.spec.over is not None:
            continue  # over the groups' own numbers, a group of nothing is told from one of zeros
        a, b = (_numbers(ex, ex.spec, by) for by in (held, other))
        if a is None or b is None:
            continue
        readings["numbers"] += 1
        # Those asked: the figures the calculation is made of are shown beside a ratio alone.
        groups = len(ex.spec.dimensions)
        asked = groups + len(ex.spec.measures)
        a, b = ([row[:asked] for row in rows] for rows in (a, b))
        less = "calculation.difference" in ex.features
        assert _alike(a, b, groups, less=less), (i, a[:3], b[:3])
    print(dict(readings))
    for reading in ("own", "narrowed", UNSETTLED, CONSTANT, "numbers"):
        # What a share is of, said again, is one in 30 of them: 11 of the 600 of one seed.
        assert readings[reading] >= n // (100 if reading == "own" else 50), dict(readings)


def test_what_is_told_is_read_as_it_is_written_again():
    """What was sent back once: written so again, every figure on the rows of all that is said,
    or refused where it is one number so; and left out, as what is left says."""
    kinds: Counter = Counter()
    wrong = []
    n = max(300, N // 4)
    for i in range(n):
        c = RandomChooser(SEED * 1_000_003 + i)
        ex, held = calculation_example(c, None, c.pick(["again", "asked"]))
        snapshot = ex.world.snapshot
        first = rows_read(snapshot, ex.spec, held, "")
        if first.told is None:
            continue
        assert first.told.without != ex.spec, i
        for how, spec in (("again", ex.spec), ("left out", first.told.without)):
            told = first.told.definitions
            out = differ(snapshot, spec, ex.world.rows, held, told=told)
            kinds[how, out.undefined or out.kind] += 1
            if out.kind not in ("match", "refused_both", "uncovered", "unplanned"):
                wrong.append((i, how, out.kind, out.detail[:200]))
            for again in rows_read(snapshot, spec, held, "", told).unsettled:
                assert again.code == CONSTANT or again.definition.id not in told, (i, how)
    print(dict(kinds))
    assert not wrong, wrong[:5]
    assert kinds["again", "match"] >= n // 10 and kinds["left out", "match"] >= n // 10
    assert kinds["again", CONSTANT] >= n // 50


def test_a_concept_said_beside_a_calculation_is_answered_as_it_is_meant():
    """Never by the number the one who asks does not mean (generator.named_example): at once by
    the one meant, or once the writer is told both and writes the one meant, or not at all."""
    kinds: Counter = Counter()
    shapes: Counter = Counter()
    codes: Counter = Counter()
    wrong = []
    n = max(600, N // 2)
    for i in range(n):
        ex, held, named, question = named_example(RandomChooser(SEED * 1_000_003 + i))
        snapshot = ex.world.snapshot
        first = rows_read(snapshot, ex.spec, held, question)
        codes.update({u.code for u in first.unsettled})
        spec, told = (named.told, first.told.definitions) if first.told else (ex.spec, ())
        out = differ(snapshot, spec, ex.world.rows, held, question, named, told)
        if out.refusal.startswith("spec.contradiction"):
            continue  # a term and a condition no row is of both of: no number, however it is read
        when = "told" if first.told else "at once"
        answered = {"match": when, "unsupported": "asked"}.get(out.kind, out.kind)
        kinds[answered] += 1
        shapes.update((shape, answered) for shape in NAMED if shape in ex.features)
        if answered not in ("at once", "told", "asked", "refused_both", "uncovered", "unplanned"):
            wrong.append((i, when, out.kind, out.detail[:200]))
    print(dict(kinds), dict(codes), dict(shapes))
    assert not wrong, wrong[:5]
    assert kinds["at once"] >= n // 4 and kinds["told"] >= n // 4, dict(kinds)
    assert kinds["asked"] <= n // 20, dict(kinds)
    for code in (BESIDE, UNSETTLED):
        assert codes[code] >= n // 200, dict(codes)
    for shape in NAMED:  # each answered at once of some, and of others told
        for when in ("at once", "told"):
            assert shapes[shape, when] >= n // 200, dict(shapes)
