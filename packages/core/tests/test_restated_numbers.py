"""A document's calculation whose number itself says which rows it counts ("the average of 1
where reworked, else 0"), read beside a question's conditions as one that says it of its rows
(core/query/restated_rows.py, core/query/row_numbers.py)."""

import pytest
from test_query_semantics import column
from test_restated_rows import (
    ALONE,
    CONSTANT,
    DONE,
    L1,
    OF_THEM,
    OIL,
    REPAIR_COLUMNS,
    REWORK,
    ROWS,
    TYRE,
    UNSETTLED,
    answered,
    cond,
    count,
    definition,
    figure,
    hours,
    noted,
    ref,
    spec,
    told,
    with_columns,
    world,
)

from core.query.held import HeldDefinition
from core.query.spec import Measure

T = "plant.repairs"
HOURS = {"column": {"table": T, "column": "hours"}}


def n(number):
    return {"number": number}


def where(when, then=None, otherwise=None):
    branch = {"when": when, "then": n(1) if then is None else then}
    return {
        "case": {"branches": [branch]} | ({} if otherwise is None else {"otherwise": otherwise})
    }


def mapped(name, otherwise=None, **values):
    of = [{"value": value, "number": number} for value, number in values.items()]
    given = {} if otherwise is None else {"otherwise": otherwise}
    return {"mapped": {"table": T, "column": name, "numbers": of} | given}


def times(e, by, op="*"):
    return {"op": op, "left": e, "right": n(by)}


def of(aggregation, e, label="n", *filters, **more):
    figure = {"aggregation": aggregation, "table": T, "label": label, "filters": list(filters)}
    return figure | {"expression": e} | more


def single(measure, name="재작업률", id_="91"):
    return HeldDefinition(
        id=f"doc:{id_:0>8}",
        term=name,
        kind="measures",
        table=T,
        measures=[Measure.model_validate(measure | {"label": name})],
        words=name,
        whole=True,
    )


def per(over, under=None, op="ratio"):
    return definition("92", "재작업률", over, under or count("repairs"), op=op)


ONE = where(REWORK, otherwise=n(0))
# The rework rate, 2 of 8, each way a document's calculation may write it.
RATES = {
    "average of 1 or 0": single(of("avg", ONE)),
    "average of 100 or 0": single(of("avg", where(REWORK, n(100), n(0)))),
    "average of 1 or 0, in hundredths": single(of("avg", times(times(ONE, 100), 100, "/"))),
    "average of numbers": single(of("avg", mapped("rework", Y=1, N=0))),
    "average of a number and any other": single(of("avg", mapped("rework", 0, Y=1))),
    "sum of 1 or 0": per(of("sum", ONE)),
    "sum of 1 or none": per(of("sum", where(REWORK))),
    "sum of 100 or 0": per(of("sum", where(REWORK, n(100), n(0)))),
    "sum of numbers": per(of("sum", mapped("rework", Y=1, N=0))),
    "two sums": per(of("sum", ONE), of("sum", n(1), "all")),
    "of the second branch": per(
        of(
            "sum",
            {
                "case": {
                    "branches": [
                        {"when": cond("rework", "=", "N"), "then": n(0)},
                        {"when": REWORK, "then": n(1)},
                    ],
                    "otherwise": n(0),
                }
            },
        )
    ),
}


@pytest.mark.parametrize("written", RATES)
def test_the_condition_a_rate_chooses_its_number_by_is_its_own(written):
    rate = RATES[written]
    view, k = world(rate), 100 if "of 100 " in written else 1
    one = 0.25 * k
    assert figure(view, spec(ref(rate)), ALONE) == one
    for question in (ALONE, OF_THEM):
        for said in ({"filters": [REWORK]}, {"used_terms": ["재작업"]}):
            assert figure(view, spec(ref(rate, **said)), question) == one
            assert figure(view, spec(ref(rate), **said), question) == one
    # With the reworks counted: 2, and 2 of 8.
    for said in ({"filters": [REWORK]}, {"used_terms": ["재작업"]}):
        asked = spec(count("건수"), ref(rate), **said)
        assert told(view, asked, "재작업 건수와 재작업률은?")[0][:2] == (2, one)
    # Any other condition narrows both sides of it, alone and with its own.
    for said in ({"filters": [L1]}, {"filters": [L1, REWORK]}, {"used_terms": ["일라인"]}):
        assert figure(view, spec(ref(rate, **said)), OF_THEM) == 0.4 * k
        assert figure(view, spec(ref(rate), **said), OF_THEM) == 0.4 * k
    assert figure(view, spec(ref(rate, filters=[DONE])), "?") == pytest.approx(k / 3, abs=5e-4)
    # Of no rework, or of both conditions at once, it is one number whatever the data hold.
    for said in ({"excluded_terms": ["재작업"]}, {"used_terms": ["완료재작업"]}):
        assert told(view, spec(ref(rate, **said)), OF_THEM) == CONSTANT


SCORE = mapped("kind", tyre=3, oil=1)  # 4 of each: 2 on average
BRANCHES = {
    "case": {
        "branches": [{"when": TYRE, "then": n(3)}, {"when": OIL, "then": n(1)}],
        "otherwise": n(0),
    }
}
NET = {"case": {"branches": [{"when": TYRE, "then": n(1)}, {"when": OIL, "then": n(-1)}]}}


@pytest.mark.parametrize(
    ("held", "filters", "answer"),
    [
        (single(of("avg", SCORE)), [], 2.0),
        (single(of("avg", SCORE)), [DONE], 2.0),
        (single(of("avg", SCORE)), [REWORK], 2.0),
        (single(of("avg", SCORE)), [cond("hours", ">=", "5")], 5 / 3),
        # One score is left, whatever the data hold; of two, how many of each still tells.
        (single(of("avg", SCORE)), [TYRE], CONSTANT),
        (single(of("avg", SCORE)), [cond("kind", "in", ["tyre", "oil"])], 2.0),
        (single(of("avg", BRANCHES)), [TYRE], CONSTANT),
        (single(of("avg", BRANCHES)), [TYRE, L1], CONSTANT),
        (single(of("avg", NET)), [OIL], CONSTANT),
        (single(of("avg", NET)), [DONE], 0.0),
        *((single(of(op, SCORE)), [OIL], CONSTANT) for op in ("max", "min", "median", "p90")),
        (single(of("max", SCORE)), [DONE], 3.0),
        (single(of("max", SCORE)), [cond("hours", "=", "1")], 1.0),
        (single(of("max", ONE)), [REWORK], UNSETTLED),
        (per(of("sum", SCORE)), [], 2.0),
        (per(of("sum", SCORE)), [OIL], CONSTANT),
        (per(of("sum", SCORE)), [DONE], 2.0),
        (per(of("sum", SCORE), op="difference"), [OIL], CONSTANT),
        (per(of("sum", SCORE), op="difference"), [TYRE], 8.0),
        (per(of("sum", SCORE), of("sum", times(SCORE, 2))), [L1], 0.5),
        # A total of a score left alone is so many of it: a number of the data's.
        (single(of("sum", SCORE)), [TYRE], 12.0),
        (single(of("sum", SCORE)), [cond("kind", "=", "gas")], None),
        (single(of("avg", {"op": "+", "left": HOURS, "right": SCORE})), [TYRE], 7.5),
        (single(of("avg", {"op": "+", "left": HOURS, "right": SCORE})), [], 6.0),
    ],
)
def test_a_score_is_one_number_only_where_one_is_left(held, filters, answer):
    found = (
        figure(world(held), spec(ref(held, filters=filters)), "그 값은?")
        if (answer is not None)
        else told(world(held), spec(ref(held, filters=filters)), "그 값은?")
    )
    assert found == answer if answer is not None else found in (CONSTANT, [(None,)])


@pytest.mark.parametrize(
    ("held", "filters", "answer"),
    [
        # Hours added where reworked are the hours of the reworked: 3 of 32, and 3 over 2.
        (per(of("sum", where(REWORK, HOURS, n(0))), hours("all")), [], 3 / 32),
        (per(of("sum", where(REWORK, HOURS, n(0))), hours("all")), [REWORK], 3 / 32),
        (per(of("sum", where(REWORK, HOURS)), hours("all")), [REWORK, L1], 3 / 15),
        (per(of("sum", where(REWORK, times(HOURS, 2))), hours("all")), [REWORK], 6 / 32),
        (single(of("avg", where(REWORK, HOURS))), [REWORK], 1.5),
        (single(of("avg", where(REWORK, HOURS))), [TYRE], 2.0),
        (single(of("max", where(REWORK, HOURS))), [REWORK], 2.0),
        (single(of("min", where(REWORK, HOURS))), [OIL], 1.0),
        # Over every row, of which the condition is one figure's alone: either is asked.
        (single(of("avg", where(REWORK, HOURS, n(0)))), [], 3 / 8),
        (single(of("avg", where(REWORK, HOURS, n(0)))), [REWORK], UNSETTLED),
        (single(of("avg", where(REWORK, HOURS, n(0)))), [TYRE], 0.5),
        (
            single(of("avg", where(REWORK, HOURS), denominator_scope="all_rows")),
            [REWORK],
            UNSETTLED,
        ),
        (single(of("avg", HOURS, denominator_scope="all_rows")), [REWORK], 1.5),
        # 1 where reworked over every row is the rework rate by another writing.
        (single(of("avg", where(REWORK), denominator_scope="all_rows")), [], 0.25),
        (single(of("avg", where(REWORK), denominator_scope="all_rows")), [REWORK], 0.25),
        (single(of("avg", where(REWORK), denominator_scope="all_rows")), [DONE], 1 / 3),
        (single(of("avg", where(REWORK))), [REWORK], 1.0),  # and 1 without it
        # Each of its two is the reworked's, or neither.
        (per(of("sum", where(REWORK, HOURS)), count("r", REWORK)), [REWORK], 1.5),
        (per(of("sum", where(REWORK, HOURS)), count("r", REWORK)), [L1], 1.5),
        # Whether the hours were recorded: a count of a column is of the rows that have it.
        (per(count("r") | {"column": "hours"}), [cond("hours", "is not null", "")], 1.0),
        (per(count("r", REWORK) | {"column": "hours"}), [L1], 0.4),
    ],
)
def test_a_number_added_where_a_condition_holds_is_of_those_rows(held, filters, answer):
    assert figure(world(held), spec(ref(held, filters=filters)), "그 값은?") == answer


LATE = column("late", "int", "measure", values=["0", "1"])


@pytest.mark.parametrize("rows", [None, 8, 90000])
@pytest.mark.parametrize(
    "held",
    [
        single({"aggregation": "avg", "table": T, "column": "late"}, "지각률"),
        definition("93", "지각률", {**hours("l"), "column": "late"}, count("n")),
        single(of("avg", {"column": {"table": T, "column": "late"}}), "지각률"),
    ],
)
def test_a_column_of_0_and_1_is_counted_by_its_1(held, rows):
    """3 late of 8, of L1 2 of 5."""
    late = dict(zip(range(1, 9), (1, 0, 0, 1, 0, 1, 0, 0), strict=True))
    data = {T: [(*r, late[i]) for i, r in enumerate(ROWS[T], 1)]}
    view = with_columns(held, LATE, rows=rows)
    repairs = next(t for t in view.tables if t.id == T)
    repairs = repairs.model_copy(update={"columns": [*REPAIR_COLUMNS, LATE]})
    view = view.model_copy(update={"tables": [repairs if t.id == T else t for t in view.tables]})

    def asked(*filters):
        return figure(view, spec(ref(held, filters=filters)), "지각률은?", {**ROWS, **data})

    assert asked() == asked(cond("late", "=", "1")) == 3 / 8
    # Where the values seen may not be all of them, 2 would be past 0 and none of the 1s.
    assert asked(cond("late", ">", "0")) == (3 / 8 if rows == 8 else UNSETTLED)
    assert asked(L1) == asked(L1, cond("late", "=", "1")) == 2 / 5
    assert asked(cond("late", "=", "0")) == CONSTANT


def test_the_writer_is_not_asked_again_and_the_answer_says_what_was_left_out():
    rate = RATES["average of 1 or 0"]
    found, readings = answered(world(rate), OF_THEM, spec(ref(rate, "재작업률", filters=[REWORK])))
    assert (found.rows, readings) == ([["0.25"]], 1)
    assert "held.restated" in [note.code for note in found.notes]
    said = noted(world(rate), spec(ref(rate, filters=[REWORK])), ALONE)
    assert said == [("held.restated", {"term": "재작업률", "said": "rework = Y"})]
