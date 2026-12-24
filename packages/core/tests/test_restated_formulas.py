"""What a question says beside a document's calculation that a formula of its figures computes
(derive.formula: a rate times 100, two rates and their weights): read by the rows of every
figure the formula reads, as a rate is by its two (core/query/restated_rows.py).
"""

import pytest
from test_restated_rows import (
    ALONE,
    BY_LINE,
    CONSTANT,
    DONE,
    L1,
    LONG_ENOUGH,
    NO_REPAIR,
    OF_REWORKS,
    OF_THEM,
    OIL,
    RATE,
    REWORK,
    TYRE,
    UNSETTLED,
    answered,
    concept,
    cond,
    count,
    figure,
    hours,
    ref,
    spec,
    told,
    world,
)

from core.query.held import HeldDefinition

NAME = "held.name_unsettled"


def by(op, left, right):
    """Two figures by their places, numbers, or formulas of them."""

    def node(x):
        return x if isinstance(x, dict) else {"number": x}

    return {"op": op, "left": node(left), "right": node(right)}


A, B, C, D = ({"measure": i} for i in range(4))
SHARE = by("/", A, B)


def first_read(formula):
    if "measure" in formula:
        return formula["measure"]
    places = (first_read(formula[x]) for x in ("left", "right") if x in formula)
    return next((x for x in places if x is not None), None)


def computed(name, word, formula, *figures):
    """A document's calculation: a formula of its figures."""
    derive = {"op": "formula", "of": first_read(formula), "formula": formula}
    own = {"derive": derive, "label": word}
    return HeldDefinition(
        id=f"doc:{name:0>8}",
        term=word,
        kind="measures",
        table="plant.repairs",
        measures=[*figures, own],
        words=word,
        whole=True,
    )


def percent(formula, word="재작업률"):
    return computed("a", word, formula, count("rework", REWORK), count("repairs"))


TIMES_100 = [
    by("*", SHARE, 100),
    by("/", by("*", A, 100), B),
    by("/", A, by("/", B, 100)),
    by("*", by("/", 1, 0.01), SHARE),
    by("+", by("*", 100, SHARE), 0),
    by("+", 0, by("*", 100, SHARE)),
    by("-", by("*", 100, SHARE), by("-", 2, 2)),
    by("-", 0, by("*", SHARE, -100)),
    by("*", SHARE, by("+", 60, 40)),
]
SAID = [
    {},
    {"filters": [REWORK]},
    {"filters": [cond("rework", "in", ["Y"])]},
    {"used_terms": ["재작업"]},
    {"filters": [TYRE]},
    {"filters": [REWORK, TYRE]},
    {"used_terms": ["타이어"]},
    {"filters": [L1]},
    {"filters": [DONE]},
    {"filters": [cond("rework", "!=", "N")]},
    {"filters": [cond("rework", "=", "N")]},
    {"used_terms": ["완료재작업"]},
    {"excluded_terms": ["재작업"]},
]


@pytest.mark.parametrize("formula", TIMES_100)
def test_a_rate_times_100_is_read_as_the_rate_is(formula):
    """ "The rework rate" of a document that writes it times 100: with its own word beside it,
    the rate of every repair (25), never of the reworks alone (100)."""
    held = percent(formula)
    for said in SAID:
        for question in (ALONE, OF_THEM, "그건?"):
            rate = told(world(RATE), spec(ref(RATE, **said)), question)
            found = told(world(held), spec(ref(held, **said)), question)
            if not isinstance(rate, str):
                [(value, *counted)] = rate
                rate = [(pytest.approx(100 * value, abs=1e-3), *counted)]
            assert found == rate, (said, question)


# Of the 8 repairs 2 are reworks, 3 take 5 hours or more; 18 hours are of tyres, 14 of oil.
@pytest.mark.parametrize(
    ("formula", "answer"),
    [
        # What a number is counted over is what it is divided by, times 100 or not, of 1 less it
        # and of what is added to it: all the repairs, of which the person's 6 are done.
        (SHARE, 2 / 6),
        (by("*", SHARE, 100), 200 / 6),
        (by("-", 1, SHARE), 4 / 6),
        (by("/", A, by("+", 1, B)), 2 / 7),
        (by("/", A, by("/", B, A)), 4 / 6),
        (by("+", SHARE, by("/", 1, B)), 3 / 6),
        # The repairs per rework, and one figure less the other, are over the reworks too.
        (by("/", B, A), NAME),
        (by("/", 1, SHARE), NAME),
        (by("-", B, A), NAME),
        (by("+", SHARE, A), NAME),
        (by("/", A, by("/", 1, B)), NAME),
    ],
)
def test_a_term_the_calculation_does_not_say_is_read_by_what_it_is_counted_over(formula, answer):
    held = computed("e", "수리 지표", formula, count("재작업", REWORK), count("전체 수리 건수"))
    view = world(held, terms=[concept("수리", DONE)])
    for asked in (spec(ref(held), used_terms=["수리"]), spec(ref(held, used_terms=["수리"]))):
        found = figure(view, asked, "수리 지표는?")
        assert found == (answer if answer == NAME else pytest.approx(answer, abs=1e-3))


KEPT = percent(by("-", 1, SHARE), "정상률")
OVER = percent(by("/", 1, SHARE), "건당재작업의역수")
MEAN = computed(
    "b",
    "평균비율",
    by("+", by("*", 0.5, SHARE), by("*", 0.5, by("/", C, B))),
    count("rework", REWORK),
    count("repairs"),
    count("long", LONG_ENOUGH),
)
SQUARE = computed("c", "제곱", by("*", A, A), count("repairs"))
HALF_DONE = computed(  # the hours of tyres, and those of oil done with, by repair
    "d",
    "건당합",
    by("/", by("+", A, C), B),
    hours("tyre", TYRE),
    count("repairs"),
    hours("oil", OIL, DONE),
)


@pytest.mark.parametrize(
    ("held", "said", "answer"),
    [
        (KEPT, {}, 0.75),
        (KEPT, {"filters": [L1]}, 0.6),
        (KEPT, {"filters": [REWORK]}, UNSETTLED),
        (KEPT, {"filters": [cond("rework", "=", "N")]}, CONSTANT),
        (OVER, {}, 4.0),
        (OVER, {"filters": [L1]}, 2.5),
        (OVER, {"filters": [REWORK]}, UNSETTLED),
        (MEAN, {}, 0.5 * 2 / 8 + 0.5 * 3 / 8),
        (MEAN, {"filters": [L1]}, 0.5 * 2 / 5 + 0.5 * 1 / 5),
        # The rows of the first rate, or of the second: not the document's number, nor told.
        (MEAN, {"filters": [REWORK]}, UNSETTLED),
        (MEAN, {"filters": [LONG_ENOUGH]}, UNSETTLED),
        # Twice one count is no ratio of the two.
        (SQUARE, {}, 64.0),
        (SQUARE, {"filters": [TYRE]}, 16.0),
        (HALF_DONE, {}, (18 + 8) / 8),
        (HALF_DONE, {"filters": [L1]}, (6 + 3) / 5),
        # No oil done with is left: the hours of tyres alone, inside of the ratio.
        (HALF_DONE, {"filters": [cond("status", "=", "open")]}, UNSETTLED),
    ],
)
def test_a_formula_of_several_figures_is_read_by_every_one_of_them(held, said, answer):
    assert figure(world(held), spec(ref(held, **said)), "그 값은?") == answer


@pytest.mark.parametrize("formula", TIMES_100[:3])
def test_a_rate_times_100_of_the_same_rows_on_both_sides_is_said(formula):
    held = percent(formula, "비율")
    view = world(held, terms=[])
    for asked, shown, same in (
        (spec(ref(held, filters=[OF_REWORKS])), [["100.0", "2", "2"]], ["x"]),
        (
            spec(ref(held, filters=[OF_REWORKS]), dimensions=BY_LINE),
            [["L1", "100.0", "2", "2"], ["L2", None, "0", "0"]],
            ["x"],
        ),
        (spec(ref(held, filters=[NO_REPAIR])), [[None, "0", "0"]], []),
        (spec(ref(held)), [["25.0", "2", "8"]], []),
    ):
        found, _ = answered(view, "그 수리들의 그 값은?", asked)
        assert sorted(found.rows) == shown
        assert [n.params["measure"] for n in found.notes if n.code == "held.same_rows"] == same


@pytest.mark.parametrize(
    ("formula", "shown", "same"),
    [
        (by("*", A, 100), "100.0", ["x"]),  # an average of 1 and 0, times 100
        (by("/", A, 0.01), "100.0", ["x"]),
        (by("*", A, 50), "50.0", []),  # half of each is no whole
        (by("+", A, 99), "100.0", []),  # no share of rows
    ],
)
def test_an_average_times_100_of_reworks_alone_is_said(formula, shown, same):
    case = {"branches": [{"when": REWORK, "then": {"number": 1}}], "otherwise": {"number": 0}}
    average = {
        "aggregation": "avg",
        "table": "plant.repairs",
        "label": "rework",
        "expression": {"case": case},
    }
    held = computed("e", "비율", formula, average)
    asked = spec(ref(held, filters=[OF_REWORKS]))
    found, _ = answered(world(held, terms=[]), "그 수리들의 그 값은?", asked)
    assert [row[0] for row in found.rows] == [shown]
    assert [n.params["measure"] for n in found.notes if n.code == "held.same_rows"] == same
