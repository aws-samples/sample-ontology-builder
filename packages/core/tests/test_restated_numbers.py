"""A document's calculation whose number itself says which rows it counts ("the average of 1
where reworked, else 0"), read beside a question's conditions as one that says it of its rows
(core/query/restated_rows.py, core/query/row_numbers.py)."""

from datetime import date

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
    concept,
    cond,
    count,
    definition,
    figure,
    hours,
    kept,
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


def by(left, right, op="*"):
    return {"op": op, "left": left, "right": right}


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
    of_line = "일라인 재작업 건의 재작업률은?"
    for said in ({"filters": [L1]}, {"filters": [L1, REWORK]}, {"used_terms": ["일라인"]}):
        assert figure(view, spec(ref(rate, **said)), of_line) == 0.4 * k
        assert figure(view, spec(ref(rate), **said), of_line) == 0.4 * k
    assert figure(view, spec(ref(rate, filters=[DONE])), "?") == pytest.approx(k / 3, abs=5e-4)
    # Of no rework, or of both conditions at once, it is one number whatever the data hold.
    for said in ({"excluded_terms": ["재작업"]}, {"used_terms": ["완료재작업"]}):
        assert told(view, spec(ref(rate, **said)), OF_THEM) == CONSTANT


# The hours of the reworked over those of all, 3 of 32: the hours where reworked, or 1 there
# times the hours, each way a document's calculation may write it.
HOURS_OF_REWORK = {
    "the hours there": where(REWORK, HOURS, n(0)),
    "1 or 0 times the hours": by(ONE, HOURS),
    "the hours times 1 or 0": by(HOURS, ONE),
    "1 or none times the hours": by(where(REWORK), HOURS),
    "numbers times the hours": by(mapped("rework", Y=1, N=0), HOURS),
    "the hours times a number and any other": by(HOURS, mapped("rework", 0, Y=1)),
    "hundredths of 100 or 0 times the hours": times(
        by(where(REWORK, n(100), n(0)), HOURS), 100, "/"
    ),
    "the hours less those of any other": by(HOURS, where(REWORK, n(0), HOURS), "-"),
    "the hours there and 0": by(where(REWORK, HOURS, n(0)), n(0), "+"),
}


@pytest.mark.parametrize("written", HOURS_OF_REWORK)
def test_the_hours_of_the_reworked_are_theirs_written_as_a_product_too(written):
    share = per(of("sum", HOURS_OF_REWORK[written]), hours("all"))
    view = world(share)
    for said in ({"filters": [REWORK]}, {"used_terms": ["재작업"]}):
        for question in (ALONE, OF_THEM):
            assert figure(view, spec(ref(share, **said)), question) == 3 / 32
            assert figure(view, spec(ref(share), **said), question) == 3 / 32
        asked = spec(count("건수"), ref(share), **said)
        assert told(view, asked, "재작업 건수와 재작업률은?")[0][:2] == (2, pytest.approx(3 / 32))
    for said in ({"filters": [L1]}, {"filters": [L1, REWORK]}):
        assert figure(view, spec(ref(share, **said)), OF_THEM) == 3 / 15
        assert figure(view, spec(ref(share), **said), OF_THEM) == 3 / 15
    assert told(view, spec(ref(share, excluded_terms=["재작업"])), OF_THEM) == CONSTANT


SCORE = mapped("kind", tyre=3, oil=1)  # 4 of each: 2 on average
BRANCHES = {
    "case": {
        "branches": [{"when": TYRE, "then": n(3)}, {"when": OIL, "then": n(1)}],
        "otherwise": n(0),
    }
}
NET = {"case": {"branches": [{"when": TYRE, "then": n(1)}, {"when": OIL, "then": n(-1)}]}}
PASSED = {"case": {"branches": [{"when": TYRE, "then": n(1)}, {"when": OIL, "then": n(0)}]}}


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
        # A kind with no number is none of the average: of the others, these are the tyres.
        (single(of("avg", PASSED)), [cond("kind", "in", ["tyre", "gas"])], 0.5),
        *((single(of(op, SCORE)), [OIL], CONSTANT) for op in ("max", "min", "median", "p90")),
        (single(of("max", SCORE)), [DONE], 3.0),
        (single(of("max", SCORE)), [cond("hours", "=", "1")], 1.0),
        (single(of("max", ONE)), [REWORK], CONSTANT),
        (per(of("sum", SCORE)), [], 2.0),
        (per(of("sum", SCORE)), [OIL], CONSTANT),
        (per(of("sum", SCORE)), [DONE], 2.0),
        (per(of("sum", SCORE), op="difference"), [OIL], CONSTANT),
        (per(of("sum", SCORE), op="difference"), [TYRE], 8.0),
        (per(of("sum", SCORE), of("sum", times(SCORE, 2))), [L1], 0.5),
        (per(count("n"), of("sum", SCORE)), [], 0.5),
        (per(count("n"), of("sum", SCORE)), [TYRE], CONSTANT),
        # The reworked are no share of the repairs by their scores: 4 of 8, or 4 of 2.
        (per(of("sum", SCORE, "s", REWORK)), [], 0.5),
        (per(of("sum", SCORE, "s", REWORK)), [REWORK], UNSETTLED),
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


TWO_HOURS, FOUR_HOURS, FIVE_HOURS = (cond("hours", ">=", h) for h in "245")
NOT_P = cond("rework", "!=", "P")  # every repair, as far as is known
HOURS_OR_TYRE = {  # 3 hours of reworks, and 1 for each of 3 other tyres
    "case": {
        "branches": [{"when": REWORK, "then": HOURS}, {"when": TYRE, "then": n(1)}],
        "otherwise": n(0),
    }
}
TWICE_OF_OIL = {
    "case": {
        "branches": [{"when": TYRE, "then": HOURS}, {"when": OIL, "then": times(HOURS, 2)}],
    }
}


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
        (single(of("avg", by(where(REWORK), HOURS))), [REWORK], 1.5),
        (single(of("avg", by(ONE, HOURS))), [REWORK], UNSETTLED),
        # 1 for each hour of a rework, 1.5, over the 3.06 of all; hours squared, 5 of 176, each
        # way round.
        (per(of("sum", by(ONE, HOURS, "/")), of("sum", by(n(1), HOURS, "/"))), [REWORK], 0.49),
        (per(of("sum", by(by(ONE, HOURS), HOURS)), of("sum", by(HOURS, HOURS))), [REWORK], 5 / 176),
        (per(of("sum", by(HOURS, by(HOURS, ONE))), of("sum", by(HOURS, HOURS))), [REWORK], 5 / 176),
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
        (per(count("r", REWORK) | {"column": "hours"}), [L1], 0.4),
        # The average hours of the reworked over those of all, 1.5 of 4, and of the done.
        (per(of("avg", where(REWORK, HOURS)), of("avg", HOURS, "all")), [REWORK], 0.375),
        (per(of("avg", where(REWORK, HOURS)), of("avg", HOURS, "all")), [DONE], 1.5 / (17 / 6)),
        (per(of("avg", where(REWORK, HOURS)), of("max", HOURS, "all")), [REWORK], UNSETTLED),
        # One condition beside is of both that choose the number: 2 of 8, or 2 of 2.
        (
            single(of("avg", where({"all_of": [REWORK, DONE]}, otherwise=n(0)))),
            [REWORK],
            UNSETTLED,
        ),
        # Hours for some and 1 for others are a number of the data's; twice the hours are twice.
        (per(of("sum", where(REWORK, HOURS, n(1)))), [REWORK], 1.5),
        (per(of("sum", HOURS_OR_TYRE)), [], 0.75),
        (per(of("sum", HOURS_OR_TYRE)), [REWORK], 1.5),
        (per(of("sum", TWICE_OF_OIL), hours("all")), [], 46 / 32),
        (per(of("sum", TWICE_OF_OIL), hours("all")), [OIL], CONSTANT),
        # A number every row has is no condition of the figure's own.
        (per(of("sum", where(REWORK, otherwise=n(1))), hours("all")), [NOT_P], 0.25),
        (per(hours("h"), of("avg", where(REWORK, HOURS, HOURS))), [NOT_P], 8.0),
        # Nor is what a row holds counted as the row is: it may be no value.
        (single(of("avg", where(REWORK, HOURS, n(1)))), [cond("rework", "=", "N")], 1.0),
        # Of the same rows, twice as many less as many are as many: 3 of them, 20/3 on average.
        (per(of("sum", where(TWO_HOURS, n(2))), op="difference"), [FIVE_HOURS], 3.0),
        (
            per(
                of("avg", where(TWO_HOURS, times(HOURS, 2))), of("avg", HOURS, "all"), "difference"
            ),
            [FIVE_HOURS],
            20 / 3,
        ),
        (per(count("a", TWO_HOURS), count("b", FOUR_HOURS), "sum"), [FIVE_HOURS], 6.0),
        # A total not known where an hour is missing is no share of one that is.
        (per(hours("h", REWORK) | {"when_missing": "unknown"}, hours("a")), [REWORK], UNSETTLED),
    ],
)
def test_a_number_added_where_a_condition_holds_is_of_those_rows(held, filters, answer):
    assert figure(world(held), spec(ref(held, filters=filters)), "그 값은?") == answer


FIRST = date(2026, 7, 1)
BETWEEN = of("avg", None) | {"gap": {"by": "day", "per": "machine_id"}}


def distinct(name, *filters, **more):
    return count(name, *filters, **more) | {"aggregation": "count_distinct", "column": name}


@pytest.mark.parametrize(
    ("held", "filters", "answer"),
    [
        # The hours recorded, of 9 repairs, one with none: 8 of 9, whatever is said of them.
        (per(count("r") | {"column": "hours"}), [], 8 / 9),
        (per(count("r") | {"column": "hours"}), [cond("hours", "is not null", "")], 8 / 9),
        (per(count("r") | {"column": "hours"}), [L1], 5 / 6),
        # Machines are not counted as repairs are, nor as kinds.
        (per(count("n"), distinct("machine_id")), [L1], 3.0),
        (per(count("n"), distinct("machine_id")), [cond("machine_id", "=", "m1")], 4.0),
        (per(distinct("machine_id", REWORK), distinct("kind")), [REWORK], UNSETTLED),
        (per(distinct("machine_id", REWORK), distinct("machine_id")), [REWORK], 2 / 3),
        # The days from a machine's repair to its next, of all and of the done.
        (single(BETWEEN), [], 11 / 6),
        (single(BETWEEN), [DONE], 8 / 3),
        # The last day there was a repair is a day, though one alone is listed.
        (single(of("max", None) | {"column": "day"}), [cond("day", "=", "2026-07-01")], FIRST),
    ],
)
def test_what_is_counted_of_a_column(held, filters, answer):
    ninth = ("r9", "m1", "N", "tyre", "open", None, date(2026, 7, 9))
    data = {**ROWS, T: [*ROWS[T], ninth]}
    view = with_columns(held, column("day", "date", "time", values=["2026-07-01"]))
    found = told(view, spec(ref(held, filters=filters)), "그 값은?", data)
    found = found if isinstance(found, str) else found[0][0]
    assert found == (pytest.approx(answer) if isinstance(answer, float) else answer)


LATE = column("late", "int", "measure", values=["0", "1"])
OF_LATE = {"column": {"table": T, "column": "late"}}
LATES = {**ROWS, T: [(*r, x) for r, x in zip(ROWS[T], (1, 0, 0, 1, 0, 1, 0, 0), strict=True)]}
LATE_RATES = [
    single({"aggregation": "avg", "table": T, "column": "late"}, "지각률"),
    definition("93", "지각률", {**hours("l"), "column": "late"}, count("n")),
    single(of("avg", OF_LATE), "지각률"),
]


def with_late(held, known, rows, *terms):
    """The knowledge of `held` where the repairs have the column too, as it is `known`."""
    view = with_columns(held, rows=rows)
    repairs = next(t for t in view.tables if t.id == T)
    repairs = repairs.model_copy(update={"columns": [*REPAIR_COLUMNS, known]})
    tables = [repairs if t.id == T else t for t in view.tables]
    return world(held, terms=terms, view=view.model_copy(update={"tables": tables}))


@pytest.mark.parametrize("rows", [None, 8, 90000])
@pytest.mark.parametrize("held", LATE_RATES)
def test_a_column_of_0_and_1_is_counted_by_its_1(held, rows):
    """3 late of 8, of L1 2 of 5."""
    view = with_late(held, LATE, rows)

    def asked(*filters):
        return figure(view, spec(ref(held, filters=filters)), "지각률은?", LATES)

    assert asked() == asked(cond("late", "=", "1")) == 3 / 8
    # Where the values seen may not be all of them, 2 would be past 0 and none of the 1s.
    assert asked(cond("late", ">", "0")) == (3 / 8 if rows == 8 else UNSETTLED)
    assert asked(L1) == asked(L1, cond("late", "=", "1")) == 2 / 5
    assert asked(cond("late", "=", "0")) == CONSTANT


@pytest.mark.parametrize("rows", [None, 8])
@pytest.mark.parametrize("known", [{"role": "measure"}, {"role": "code"}, {"values": ["0"]}])
@pytest.mark.parametrize(
    "held",
    # The late of all, and the hours of the late of all.
    [*LATE_RATES, definition("94", "지각률", of("sum", by(OF_LATE, HOURS)), hours("h"))],
)
def test_a_column_no_value_is_known_of_is_one_number_where_it_is_held_to_one(held, known, rows):
    """It may be a flag, 1 where late, and that the calculation's own condition: held to it, it
    is 1 whatever the data hold, by the condition or by the term of it."""
    unknown = LATE.model_copy(update={"values": [], **known})
    view = with_late(held, unknown, rows, concept("지각", cond("late", "=", "1")))
    for given in ([cond("late", "=", "1")], [L1, cond("late", "=", "1")]):
        for asked in (spec(ref(held, filters=given)), spec(ref(held), filters=given)):
            assert figure(view, asked, "지각률은?", LATES) == CONSTANT
    for asked in (spec(ref(held, used_terms=["지각"])), spec(ref(held), used_terms=["지각"])):
        assert figure(view, asked, "지각률은?", LATES) == CONSTANT
        assert figure(view, asked, "그 값은?", LATES) == CONSTANT
    # Of more than one number of it, what is left is as the data hold.
    some = spec(ref(held, filters=[cond("late", "in", ["1", "2"]), L1]))
    assert figure(view, some, "지각률은?", LATES) == 1


def test_a_column_no_value_is_known_of_may_be_the_condition_of_the_figure_that_adds_it_up():
    """3 late, all of them done: 1.5 for each of the two statuses there are, and 3 for the one
    there is of the late; their 8 hours over the 8 repairs, and over the 3. Where late is a flag,
    "= 1" is of the one figure alone, as it is where its values are known."""
    late, unknown = {**hours("l"), "column": "late"}, LATE.model_copy(update={"values": []})
    each = definition("95", "상태당 지각", late, distinct("status"))
    mean = single(of("avg", by(OF_LATE, HOURS)), "지각 시간")
    of_it = [cond("late", "=", "1")]
    for held, defined, of_those in ((each, 3 / 2, 3), (mean, 8 / 8, 8 / 3)):
        for known in (unknown, LATE):
            view = with_late(held, known, None)
            assert figure(view, spec(ref(held)), "그 값은?", LATES) == defined
            for said in (of_it, [*of_it, L1]):
                assert told(view, spec(ref(held, filters=said)), "그 값은?", LATES) == UNSETTLED
            found = kept(view, spec(ref(held, filters=of_it)), "그 값은?", LATES)
            assert float(found[0][0]) == pytest.approx(of_those)
            # Of the whole question it is the rows the question is about.
            whole = spec(ref(held), filters=of_it)
            assert figure(view, whole, "그 값은?", LATES) == of_those


def test_a_condition_on_a_column_no_value_is_known_of_is_of_the_rows_said():
    """3 late of the one status there is of them, where no other figure is left on other rows, or
    the whole question says its rows are these. 4 hours of the two repairs of 2, of one status: a
    flag is 1, and an amount of 2 is none."""
    late, unknown = {**hours("l"), "column": "late"}, LATE.model_copy(update={"values": []})
    of_it, alone = [cond("late", "=", "1")], single(late, "지각 건수")
    each = definition("95", "상태당 지각", late, distinct("status"))
    for asked in (
        spec(ref(alone, filters=of_it)),
        spec(ref(each, filters=of_it), filters=of_it),
    ):
        held = alone if asked.measures[0].definition == alone.id else each
        assert figure(with_late(held, unknown, None), asked, "그 값은?", LATES) == 3
    long = definition("96", "상태당 시간", hours("h"), distinct("status"))
    of_two = spec(ref(long, filters=[cond("hours", "=", "2")]))
    assert figure(world(long), of_two, "그 값은?") == 4.0


@pytest.mark.parametrize(
    ("name", "value", "answer"), [("kind", "tyre", "tyre"), ("late", "true", True)]
)
def test_a_column_of_texts_or_of_yes_and_no_is_no_flag(name, value, answer):
    """The greatest of one, of the rows a condition holds to one value of it: what the data hold
    there, no number the condition makes one."""
    held = single({"aggregation": "max", "table": T, "column": name}, "그 값")
    view = with_late(held, column("late", "boolean", "code"), None)
    asked = spec(ref(held, filters=[cond(name, "=", value)]))
    assert told(view, asked, "그 값은?", LATES) == [(answer,)]


def test_a_number_not_known_to_be_one_whatever_the_data_hold_is_as_it_is_written():
    """Of 2 hours, and not said whether of a rework: r8 alone, where the knowledge does not say
    that there may be such. Of a term the question does not say, it is asked first; of the same
    conditions it is not."""
    told_of_none = [cond("hours", "=", "2"), cond("rework", "is null", "")]
    brief = concept("짧은 수리", *told_of_none)
    data = {**ROWS, T: [(*r[:2], None if r[0] == "r8" else r[2], *r[3:]) for r in ROWS[T]]}
    each = definition("95", "장비당 시간", hours("h"), distinct("machine_id"))
    for held in (single(hours("h"), "시간"), each):
        view, said = world(held, terms=[brief]), {"used_terms": ["짧은 수리"]}
        for asked in (spec(ref(held, **said)), spec(ref(held), **said)):
            assert told(view, asked, "그 값은?", data) == UNSETTLED
            assert kept(view, asked, "그 값은?", data)[0][0] == 2.0
        whole = spec(ref(held), filters=told_of_none)
        assert figure(view, whole, "그 값은?", data) == 2.0


@pytest.mark.parametrize("held", LATE_RATES)
def test_a_rate_of_a_column_of_0_and_1_that_is_1_is_said_to_be_of_the_same_rows(held):
    """r1, r4 and r6 are all of the late, and the late all of these; r2 is not."""
    view = with_late(held, LATE, None)
    for these, shown, same in ((["r1", "r4", "r6"], "1.0", True), (["r1", "r2"], "0.5", False)):
        asked = spec(ref(held, filters=[cond("repair_id", "in", these)]))
        found, _ = answered(view, "그 수리들의 그 값은?", asked, data=LATES)
        assert found.rows[0][0] == shown
        assert ("held.same_rows" in [note.code for note in found.notes]) == same


def test_a_group_of_nothing_to_add_is_of_the_same_rows_too():
    """The one repair asked of line L2 has no hours kept: all there are, of L1, are of reworks."""
    share = per(of("sum", where(REWORK, HOURS)), of("sum", HOURS))
    lines = [{"table": "plant.machines", "column": "line", "label": "line"}]
    asked = spec(
        ref(share), dimensions=lines, filters=[cond("repair_id", "in", ["r1", "r4", "r5"])]
    )
    data = {**ROWS, T: [(*r[:5], None if r[0] == "r5" else r[5], r[6]) for r in ROWS[T]]}
    found, _ = answered(world(share), "라인별로 그 수리들의 그 값은?", asked, data=data)
    assert sorted(found.rows) == [["L1", "1.0", "3.0", "3.0"], ["L2", None, None, None]]
    assert "held.same_rows" in [note.code for note in found.notes]


def test_the_writer_is_not_asked_again_and_the_answer_says_what_was_left_out():
    rate = RATES["average of 1 or 0"]
    found, readings = answered(world(rate), OF_THEM, spec(ref(rate, "재작업률", filters=[REWORK])))
    assert (found.rows, readings) == ([["0.25"]], 1)
    assert "held.restated" in [note.code for note in found.notes]
    said = noted(world(rate), spec(ref(rate, filters=[REWORK])), ALONE)
    assert said == [("held.restated", {"term": "재작업률", "said": "rework = Y"})]
